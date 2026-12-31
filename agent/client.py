"""Sentinel agent v2: multi-MCP routing, structured DiagnosisReport,
deterministic verifier, hybrid RAG + incident memory, and --approve mode."""
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack

from fastmcp import Client
from openai import OpenAI
from pydantic import ValidationError

from agent import prompts, rag
from agent.schema import DiagnosisReport
from agent.verify import extract_json_block, verify_report
from mcp_server import safety
from mcp_servers.control.server import control_mcp
from mcp_servers.telemetry.server import telemetry_mcp

BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:1235/v1")
MODEL = os.getenv("LLM_MODEL", "qwen2.5-7b-instruct-1m")
API_KEY = os.getenv("LLM_API_KEY", "lm-studio")

LLM_HIDDEN_TOOLS = {"execute_restart"}


def _mcp_tool_to_openai(mcp_tool) -> dict:
    schema = (
        getattr(mcp_tool, "input_schema", None)
        or getattr(mcp_tool, "inputSchema", None)
        or {"type": "object", "properties": {}}
    )
    return {
        "type": "function",
        "function": {
            "name": mcp_tool.name,
            "description": mcp_tool.description or "",
            "parameters": schema,
        },
    }


def _extract_result_text(result) -> str:
    data = getattr(result, "data", None)
    if data is not None:
        try:
            return json.dumps(data, default=str)
        except TypeError:
            pass
    content = getattr(result, "content", None)
    if content:
        return "\n".join(getattr(c, "text", str(c)) for c in content)
    return str(result)


def _parse_report(raw_text: str) -> DiagnosisReport:
    json_str = extract_json_block(raw_text)
    data = json.loads(json_str)
    return DiagnosisReport.model_validate(data)


def _build_repair_hint(candidate: DiagnosisReport | None, errs: list[str]) -> str:
    joined = " ; ".join(errs)
    hint = f"Fix these verification errors and return valid JSON only: {joined}."
    if candidate and candidate.metrics:
        actual = None
        threshold = None
        for k, v in candidate.metrics.items():
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            kl = k.lower()
            if "threshold" in kl or "limit" in kl:
                threshold = fv
            elif any(x in kl for x in ("percent", "usage", "cpu", "mem", "disk")):
                actual = fv
        if actual is not None and threshold is not None and actual < threshold:
            hint += (
                f" MATH CHECK: {actual} is LESS THAN {threshold}. "
                "You MUST set threshold_exceeded to false, severity to 'ok' or 'info', "
                "and write in diagnosis that usage is BELOW the threshold."
            )
    return hint


async def diagnose(question: str, model: str = MODEL) -> dict:
    llm = OpenAI(base_url=BASE_URL, api_key=API_KEY)

    async with AsyncExitStack() as stack:
        tel_client = await stack.enter_async_context(Client(telemetry_mcp))
        ctrl_client = await stack.enter_async_context(Client(control_mcp))

        tel_tools = await tel_client.list_tools()
        ctrl_tools = await ctrl_client.list_tools()

        tool_routes = {}
        all_tools = []
        for t in tel_tools:
            tool_routes[t.name] = tel_client
            all_tools.append(t)
        for t in ctrl_tools:
            tool_routes[t.name] = ctrl_client
            all_tools.append(t)

        openai_tools = [
            _mcp_tool_to_openai(t)
            for t in all_tools
            if t.name not in LLM_HIDDEN_TOOLS
        ]

        messages = [
            {"role": "system", "content": prompts.SYSTEM},
            {"role": "user", "content": question},
        ]
        tool_calls_made = []
        total_calls = 0
        MAX_TOTAL_CALLS = 3
        seen_calls = set()

        for _ in range(4):
            if total_calls >= MAX_TOTAL_CALLS:
                break

            response = llm.chat.completions.create(
                model=model,
                messages=messages,
                tools=openai_tools,
                tool_choice="auto",
            )
            msg = response.choices[0].message

            if not msg.tool_calls:
                messages.append({"role": "assistant", "content": msg.content or ""})
                break

            calls_to_run = msg.tool_calls[: MAX_TOTAL_CALLS - total_calls]

            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in calls_to_run
                ],
            })

            for tc in calls_to_run:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}

                key = (name, json.dumps(args, sort_keys=True))
                if key in seen_calls:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps({"note": "duplicate call skipped"}),
                    })
                    continue
                seen_calls.add(key)

                target_client = tool_routes.get(name, tel_client)
                try:
                    result = await target_client.call_tool(name, args)
                    text = _extract_result_text(result)
                except Exception as e:
                    text = json.dumps({"error": str(e)})

                total_calls += 1
                tool_calls_made.append({"name": name, "args": args})
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": text,
                })

        hits = rag.retrieve(question, k=4)
        rag_block = "\n\n".join(
            f"[runbook:{h['title']}#{h['heading']}]\n{h['text']}" for h in hits
        ) or "(no matching runbooks)"

        inc_hits = rag.retrieve_incidents(question, k=2)
        inc_block = "\n\n".join(
            f"[past-incident:{inc['id']}] (score={inc['score']:.2f}) "
            f"Q: {inc['trigger_question']} | Diagnosis: {inc['diagnosis_json']}"
            for inc in inc_hits
        ) or "(no similar past incidents)"

        report: DiagnosisReport | None = None
        verification_errors: list[str] = []
        synth_messages = messages + [
            {
                "role": "user",
                "content": prompts.STRUCTURED_FINAL.format(
                    rag=rag_block, incidents=inc_block
                ),
            }
        ]

        for attempt in range(4):
            try:
                final = llm.chat.completions.create(
                    model=model,
                    messages=synth_messages,
                    response_format={"type": "json_object"},
                )
            except Exception:
                final = llm.chat.completions.create(
                    model=model,
                    messages=synth_messages,
                )

            raw = final.choices[0].message.content or ""
            try:
                candidate = _parse_report(raw)
            except (json.JSONDecodeError, ValidationError) as e:
                verification_errors = [f"schema error: {e}"]
                synth_messages.append({"role": "assistant", "content": raw})
                synth_messages.append({
                    "role": "user",
                    "content": "Return ONLY valid JSON matching the schema. Errors: " + "; ".join(verification_errors),
                })
                continue

            ok, errs = verify_report(candidate, tool_calls_made, hits, inc_hits)
            if ok:
                report = candidate
                verification_errors = []
                break

            verification_errors = errs
            synth_messages.append({"role": "assistant", "content": raw})
            synth_messages.append({
                "role": "user",
                "content": _build_repair_hint(candidate, errs),
            })

        if report is None:
            report = DiagnosisReport(
                diagnosis="insufficient evidence: structured report failed verification",
                severity="unknown",
                metrics={},
                threshold_exceeded=None,
                evidence=[],
                recommended_action=None,
                proposed_tool_call=None,
                confidence=0.0,
            )

        verified = report.severity != "unknown" and not verification_errors

        saved_incident_id = None
        if verified:
            try:
                saved_incident_id = rag.save_incident(
                    trigger_question=question,
                    symptoms=question,
                    diagnosis_json=json.dumps(report.model_dump()),
                    resolution=report.recommended_action or "",
                    resolved=report.severity in ("ok", "info"),
                )
            except Exception:
                saved_incident_id = None

        return {
            "report": report.model_dump(),
            "verified": verified,
            "verification_errors": verification_errors,
            "tool_calls": tool_calls_made,
            "rag_hits": [f"{h['title']}#{h['heading']}" for h in hits],
            "incident_hits": [f"incident:{inc['id']} ({inc['score']:.2f})" for inc in inc_hits],
            "saved_incident_id": saved_incident_id,
        }


async def approve_and_restart(action_id: str, target_id: str) -> dict:
    """Operator approval path: signs HMAC token locally and calls execute_restart."""
    token = safety.sign_approval_token(action_id, target_id, ttl_seconds=120)
    async with Client(control_mcp) as ctrl_client:
        result = await ctrl_client.call_tool(
            "execute_restart",
            {
                "target_id": target_id,
                "action_id": action_id,
                "approval_token": token,
            },
        )
        return json.loads(_extract_result_text(result))


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--approve":
        action_id = args[1]
        target_id = "demo-worker"
        if "--target" in args:
            target_id = args[args.index("--target") + 1]
        out = asyncio.run(approve_and_restart(action_id, target_id))
        print(json.dumps(out, indent=2))
        sys.exit(0)

    question = " ".join(args) or "What is the health of my machine?"
    result = asyncio.run(diagnose(question))

    print("\n=== TOOL CALLS ===")
    for tc in result["tool_calls"]:
        print(f"  {tc['name']}({tc['args']})")
    print("\n=== RAG HITS ===")
    for h in result["rag_hits"]:
        print(f"  {h}")
    print("\n=== PAST INCIDENT HITS ===")
    for inc in result["incident_hits"]:
        print(f"  {inc}")
    print("\n=== VERIFIED ===", result["verified"])
    if result["verification_errors"]:
        print("Errors:", result["verification_errors"])
    print("\n=== STRUCTURED REPORT ===")
    print(json.dumps(result["report"], indent=2))
    if result["saved_incident_id"]:
        print(f"\nSaved as incident #{result['saved_incident_id']}")
