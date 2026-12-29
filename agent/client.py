"""Sentinel agent: connects to the MCP server in-process, runs tool-calling
against any OpenAI-compatible local or cloud endpoint, then adds RAG context."""
import asyncio
import json
import os
import sys

from fastmcp import Client
from openai import OpenAI

from agent import prompts, rag
from mcp_server.server import mcp as sentinel_server

BASE_URL = os.getenv("LLM_BASE_URL", "http://localhost:1235/v1")
MODEL = os.getenv("LLM_MODEL", "llama-3.2-3b-instruct")
API_KEY = os.getenv("LLM_API_KEY", "lm-studio")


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


async def diagnose(question: str, model: str = MODEL) -> dict:
    llm = OpenAI(base_url=BASE_URL, api_key=API_KEY)

    async with Client(sentinel_server) as mcp_client:
        mcp_tools = await mcp_client.list_tools()
        openai_tools = [_mcp_tool_to_openai(t) for t in mcp_tools]

        messages = [
            {"role": "system", "content": prompts.SYSTEM},
            {"role": "user", "content": question},
        ]
        tool_calls_made = []
        total_calls = 0
        MAX_TOTAL_CALLS = 3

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

            # Cap how many tool calls we execute in a single turn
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

                try:
                    result = await mcp_client.call_tool(name, args)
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

        final = llm.chat.completions.create(
            model=model,
            messages=messages + [
                {"role": "user", "content": prompts.FINAL.format(rag=rag_block)}
            ],
        )

        return {
            "answer": final.choices[0].message.content,
            "tool_calls": tool_calls_made,
            "rag_hits": [f"{h['title']}#{h['heading']}" for h in hits],
        }


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "What is the health of my machine?"
    result = asyncio.run(diagnose(question))

    print("\n=== TOOL CALLS ===")
    for tc in result["tool_calls"]:
        print(f"  {tc['name']}({tc['args']})")
    print("\n=== RAG HITS ===")
    for h in result["rag_hits"]:
        print(f"  {h}")
    print("\n=== ANSWER ===")
    print(result["answer"])
