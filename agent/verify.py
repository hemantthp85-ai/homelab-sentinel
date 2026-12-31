"""Deterministic verifier for structured DiagnosisReport outputs."""
import json
import re

from agent.schema import DiagnosisReport


def _normalize_ref(ref: str) -> str:
    return ref.strip().strip("[]").lower()


def sanitize_json_text(text: str) -> str:
    text = re.sub(r'"([A-Za-z]):\\"', r'"\1:/"', text)
    text = re.sub(r'(?<!\\)\\(?!["\\/bfnrtu])', r'\\\\', text)
    text = re.sub(r'(?<!\\)\\u(?![0-9a-fA-F]{4})', r'\\\\u', text)
    return text


def extract_json_block(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        block = text
    else:
        block = text[start : end + 1]
    return sanitize_json_text(block)


def verify_report(
    report: DiagnosisReport,
    tool_calls_made: list[dict],
    rag_hits: list[dict],
    incident_hits: list[dict] | None = None,
) -> tuple[bool, list[str]]:
    errors: list[str] = []
    incident_hits = incident_hits or []

    called_tools = {tc["name"].lower() for tc in tool_calls_made}
    rag_titles = set()
    for h in rag_hits:
        title = str(h.get("title", "")).lower()
        heading = str(h.get("heading", "")).lower()
        rag_titles.add(title)
        rag_titles.add(f"{title}#{heading}")

    incident_ids = {str(inc.get("id")) for inc in incident_hits}

    if not report.evidence:
        errors.append("evidence list is empty")

    for ev in report.evidence:
        norm = _normalize_ref(ev.ref)
        if ev.kind == "tool":
            tool_name = norm.replace("tool:", "").split("(")[0].strip()
            if tool_name not in called_tools:
                errors.append(f"tool evidence not called in this run: {ev.ref!r}")
        elif ev.kind == "runbook":
            rb = norm.replace("runbook:", "")
            if not any(rb == t or rb.startswith(t + "#") or t in rb for t in rag_titles):
                errors.append(f"runbook evidence not retrieved: {ev.ref!r}")
        elif ev.kind == "incident":
            inc_id = norm.replace("incident:", "").strip()
            if inc_id not in incident_ids:
                errors.append(f"incident evidence not retrieved: {ev.ref!r}")

    # Threshold direction check
    if report.threshold_exceeded is not None and report.metrics:
        numeric_vals = []
        threshold_vals = []
        for k, v in report.metrics.items():
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            kl = k.lower()
            if "threshold" in kl or "limit" in kl:
                threshold_vals.append(fv)
            elif "percent" in kl or "usage" in kl or "cpu" in kl or "mem" in kl or "disk" in kl:
                numeric_vals.append(fv)

        if numeric_vals and threshold_vals:
            actual = numeric_vals[0]
            threshold = threshold_vals[0]
            if actual < threshold and report.threshold_exceeded is True:
                errors.append(
                    f"threshold inverted: actual {actual} < threshold {threshold} but threshold_exceeded=true"
                )
            if actual >= threshold and report.threshold_exceeded is False:
                errors.append(
                    f"threshold inverted: actual {actual} >= threshold {threshold} but threshold_exceeded=false"
                )

            diag_lower = report.diagnosis.lower()
            if actual < threshold and report.threshold_exceeded is False:
                positive_claim = re.search(
                    r"\b(above the threshold|exceeds? the threshold|above limit|over the threshold)\b",
                    diag_lower,
                )
                negation = re.search(
                    r"\b(not|below|under|less than)\b.{0,25}(above|exceed|over|threshold)",
                    diag_lower,
                )
                if positive_claim and not negation:
                    errors.append(
                        "diagnosis text says above/exceeded threshold but threshold_exceeded=false"
                    )
                if report.severity in ("warning", "critical"):
                    errors.append(
                        f"severity {report.severity!r} contradicts threshold_exceeded=false"
                    )

    if not (0.0 <= report.confidence <= 1.0):
        errors.append(f"confidence out of range: {report.confidence}")

    return (len(errors) == 0, errors)
