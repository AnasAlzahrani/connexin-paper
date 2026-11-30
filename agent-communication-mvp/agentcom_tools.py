from __future__ import annotations

import base64
import csv
import io
import json
import math
import struct
import time
import zlib
from dataclasses import dataclass
from statistics import mean
from typing import Any, Callable
from uuid import uuid4

from agentcom_room import RoomTask, utc_timestamp


@dataclass(frozen=True)
class ToolExecutionResult:
    result: str
    result_metadata: dict[str, Any]
    artifact_payloads: list[dict[str, Any]]
    execution_events: list[dict[str, Any]]


def _event(task: RoomTask, agent_id: str, event_type: str, summary: str, *, category: str = "STEP", status: str = "COMPLETED", tool_name: str = "", artifact_id: str = "", duration_ms: int | None = None, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "event_id": f"exec-{uuid4().hex[:12]}",
        "task_id": task.task_id,
        "parent_task_id": task.parent_task_id,
        "agent_id": agent_id,
        "timestamp": utc_timestamp(),
        "category": category,
        "type": event_type,
        "status": status,
        "summary": summary,
    }
    if tool_name:
        data["tool_name"] = tool_name
    if artifact_id:
        data["artifact_id"] = artifact_id
    if duration_ms is not None:
        data["duration_ms"] = duration_ms
    if metadata:
        data["metadata"] = dict(metadata)
    return data


def task_csv_input(task: RoomTask) -> str:
    inputs = task.inputs if isinstance(task.inputs, dict) else {}
    csv_text = inputs.get("csv")
    if isinstance(csv_text, str) and csv_text.strip():
        return csv_text.strip()
    text = task.description
    marker = "```csv"
    lower = text.casefold()
    start = lower.find(marker)
    if start >= 0:
        body_start = text.find("\n", start)
        end = text.find("```", body_start + 1)
        if body_start >= 0 and end > body_start:
            return text[body_start + 1 : end].strip()
    return ""


ArtifactReader = Callable[[str], tuple[dict[str, Any], bytes]]


def task_tool_name(task: RoomTask) -> str:
    inputs = task.inputs if isinstance(task.inputs, dict) else {}
    return str(inputs.get("tool") or "").strip().casefold()


def can_execute_csv_analysis(task: RoomTask) -> bool:
    tool = task_tool_name(task)
    if tool in {"csv_summary", "chart_from_analysis", "workflow_report"}:
        return True
    csv_text = task_csv_input(task)
    if not csv_text:
        return False
    text = f"{task.description} {task.expected_output}".casefold()
    return any(token in text for token in ("csv", "dataset", "data", "analy", "trend", "chart", "visual", "summary", "report"))


def execute_csv_analysis(task: RoomTask, *, agent_id: str, artifact_reader: ArtifactReader | None = None) -> ToolExecutionResult:
    tool = task_tool_name(task)
    if tool == "chart_from_analysis":
        return execute_chart_from_analysis(task, agent_id=agent_id, artifact_reader=artifact_reader)
    if tool == "workflow_report":
        return execute_workflow_report(task, agent_id=agent_id)
    events: list[dict[str, Any]] = [_event(task, agent_id, "EXECUTION_STARTED", "Execution started.", category="EXECUTION", status="STARTED")]
    csv_text = task_csv_input(task)
    parse_start = time.perf_counter()
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    if not rows:
        raise ValueError("CSV input did not contain data rows")
    columns = list(rows[0].keys())
    numeric: dict[str, list[float]] = {}
    for column in columns:
        values: list[float] = []
        for row in rows:
            value = str(row.get(column) or "").strip()
            if not value:
                continue
            try:
                parsed = float(value)
            except ValueError:
                continue
            if math.isfinite(parsed):
                values.append(parsed)
        if values:
            numeric[column] = values
    parse_ms = round((time.perf_counter() - parse_start) * 1000)
    events.append(_event(task, agent_id, "TOOL_COMPLETED", f"Loaded {len(rows)} records and {len(columns)} columns.", category="TOOL", tool_name="CSV Analyzer", duration_ms=parse_ms, metadata={"rows": len(rows), "columns": len(columns), "numeric_columns": sorted(numeric)}))
    if not numeric:
        raise ValueError("CSV input did not contain numeric columns to analyze")

    analysis_start = time.perf_counter()
    summary_rows: list[dict[str, Any]] = []
    trends: list[str] = []
    for column, values in numeric.items():
        first, last = values[0], values[-1]
        delta = last - first
        summary_rows.append(
            {
                "column": column,
                "count": len(values),
                "min": min(values),
                "max": max(values),
                "mean": mean(values),
                "first": first,
                "last": last,
                "delta": delta,
            }
        )
        direction = "increased" if delta > 0 else ("decreased" if delta < 0 else "was stable")
        trends.append(f"{column} {direction} from {first:g} to {last:g} (delta {delta:g}).")
    analysis_ms = round((time.perf_counter() - analysis_start) * 1000)
    events.append(_event(task, agent_id, "STEP_COMPLETED", "Computed descriptive statistics and first-to-last trends.", duration_ms=analysis_ms, metadata={"summary_rows": len(summary_rows)}))

    artifacts: list[dict[str, Any]] = []
    summary_csv = _summary_csv(summary_rows)
    analysis_json = json.dumps({"rows": len(rows), "columns": columns, "numeric_columns": sorted(numeric), "summary": summary_rows, "trends": trends}, indent=2, sort_keys=True)
    chart_png = _bar_chart_png(summary_rows)
    report = _markdown_report(task, rows=len(rows), columns=columns, trends=trends)
    outputs = [
        ("analysis_summary.csv", "text/csv", summary_csv.encode("utf-8"), "Summary CSV created."),
        ("analysis.json", "application/json", analysis_json.encode("utf-8"), "Structured analysis JSON created."),
    ]
    if tool != "csv_summary":
        outputs.extend(
            [
                ("trend_chart.png", "image/png", chart_png, "PNG chart created."),
                ("analysis_report.md", "text/markdown", report.encode("utf-8"), "Markdown report created."),
            ]
        )
    for name, content_type, data, label in outputs:
        artifacts.append(
            {
                "name": name,
                "content_type": content_type,
                "data_base64": base64.b64encode(data).decode("ascii"),
                "metadata": {"producer": "csv_analysis_tool"},
            }
        )
        events.append(_event(task, agent_id, "ARTIFACT_CREATED", label, category="ARTIFACT", status="AVAILABLE", tool_name="CSV Analyzer", metadata={"name": name, "content_type": content_type, "size": len(data)}))
    events.append(_event(task, agent_id, "EXECUTION_COMPLETED", "Execution completed successfully.", category="EXECUTION"))
    return ToolExecutionResult(
        result=report,
        result_metadata={"executor": "csv_analysis_tool", "rows": len(rows), "columns": len(columns), "numeric_columns": sorted(numeric), "artifact_count": len(artifacts)},
        artifact_payloads=artifacts,
        execution_events=events,
    )


def execute_chart_from_analysis(task: RoomTask, *, agent_id: str, artifact_reader: ArtifactReader | None = None) -> ToolExecutionResult:
    events: list[dict[str, Any]] = [_event(task, agent_id, "EXECUTION_STARTED", "Execution started.", category="EXECUTION", status="STARTED")]
    inputs = task.inputs if isinstance(task.inputs, dict) else {}
    refs = [dict(item) for item in list(inputs.get("artifact_refs") or []) if isinstance(item, dict)]
    analysis_ref = next((item for item in refs if item.get("content_type") == "application/json"), None)
    summary_rows: list[dict[str, Any]] = []
    consumed: list[dict[str, Any]] = []
    if analysis_ref and artifact_reader is not None:
        metadata, payload = artifact_reader(str(analysis_ref.get("artifact_id") or ""))
        analysis = json.loads(payload.decode("utf-8"))
        summary_rows = [dict(item) for item in list(analysis.get("summary") or []) if isinstance(item, dict)]
        consumed.append({"artifact_id": metadata.get("artifact_id"), "name": metadata.get("name"), "task_id": metadata.get("task_id")})
        events.append(_event(task, agent_id, "ARTIFACT_AVAILABLE", f"Artifact input attached: {metadata.get('name')}", category="ARTIFACT", status="AVAILABLE", artifact_id=str(metadata.get("artifact_id") or ""), metadata={"source_task_id": metadata.get("task_id")}))
    if not summary_rows:
        csv_text = task_csv_input(task)
        if not csv_text:
            raise ValueError("chart task requires an analysis artifact or CSV input")
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        numeric: dict[str, list[float]] = {}
        for column in (list(rows[0].keys()) if rows else []):
            values: list[float] = []
            for row in rows:
                try:
                    parsed = float(str(row.get(column) or "").strip())
                except ValueError:
                    continue
                if math.isfinite(parsed):
                    values.append(parsed)
            if values:
                numeric[column] = values
        summary_rows = [{"column": column, "delta": values[-1] - values[0], "count": len(values), "min": min(values), "max": max(values), "mean": mean(values), "first": values[0], "last": values[-1]} for column, values in numeric.items()]
    if not summary_rows:
        raise ValueError("chart task could not derive numeric summary rows")
    chart_png = _bar_chart_png(summary_rows)
    artifact_payloads = [
        {
            "name": "trend_chart.png",
            "content_type": "image/png",
            "data_base64": base64.b64encode(chart_png).decode("ascii"),
            "metadata": {"producer": "chart_renderer", "consumed_artifacts": consumed},
        }
    ]
    events.append(_event(task, agent_id, "TOOL_COMPLETED", "Rendered trend chart from upstream analysis.", category="TOOL", tool_name="Chart Renderer", duration_ms=0, metadata={"consumed_artifacts": consumed, "summary_rows": len(summary_rows)}))
    events.append(_event(task, agent_id, "ARTIFACT_CREATED", "PNG chart created.", category="ARTIFACT", status="AVAILABLE", tool_name="Chart Renderer", metadata={"name": "trend_chart.png", "content_type": "image/png", "size": len(chart_png), "consumed_artifacts": consumed}))
    events.append(_event(task, agent_id, "EXECUTION_COMPLETED", "Execution completed successfully.", category="EXECUTION"))
    return ToolExecutionResult(
        result="# Chart Generated\n\nRendered `trend_chart.png` from upstream analysis artifact." if consumed else "# Chart Generated\n\nRendered `trend_chart.png` from CSV input.",
        result_metadata={"executor": "chart_renderer", "artifact_count": 1, "consumed_artifacts": consumed, "summary_rows": len(summary_rows)},
        artifact_payloads=artifact_payloads,
        execution_events=events,
    )


def execute_workflow_report(task: RoomTask, *, agent_id: str) -> ToolExecutionResult:
    events: list[dict[str, Any]] = [_event(task, agent_id, "EXECUTION_STARTED", "Execution started.", category="EXECUTION", status="STARTED")]
    inputs = task.inputs if isinstance(task.inputs, dict) else {}
    upstream = [dict(item) for item in list(inputs.get("upstream_results") or []) if isinstance(item, dict)]
    refs = [dict(item) for item in list(inputs.get("artifact_refs") or []) if isinstance(item, dict)]
    lines = ["# Final Workflow Report", "", "## Upstream Tasks", ""]
    for item in upstream:
        lines.append(f"- {item.get('child_key')}: {item.get('status')} ({item.get('task_id')})")
    lines.extend(["", "## Artifact Handoff", ""])
    for ref in refs:
        lines.append(f"- {ref.get('name')} ({ref.get('artifact_id')}) from {ref.get('task_id')}")
    lines.extend(["", "## Conclusion", "", "The required analysis, visualization, and review artifacts completed and are available on the workflow parent Task."])
    report = "\n".join(lines)
    payload = report.encode("utf-8")
    artifact_payloads = [
        {
            "name": "final_report.md",
            "content_type": "text/markdown",
            "data_base64": base64.b64encode(payload).decode("ascii"),
            "metadata": {"producer": "workflow_reporter", "consumed_artifacts": [{"artifact_id": ref.get("artifact_id"), "task_id": ref.get("task_id"), "name": ref.get("name")} for ref in refs]},
        }
    ]
    events.append(_event(task, agent_id, "STEP_COMPLETED", "Reviewed upstream child results and artifact metadata.", metadata={"upstream_tasks": len(upstream), "artifact_refs": len(refs)}))
    events.append(_event(task, agent_id, "ARTIFACT_CREATED", "Markdown final report created.", category="ARTIFACT", status="AVAILABLE", tool_name="Workflow Reporter", metadata={"name": "final_report.md", "content_type": "text/markdown", "size": len(payload)}))
    events.append(_event(task, agent_id, "EXECUTION_COMPLETED", "Execution completed successfully.", category="EXECUTION"))
    return ToolExecutionResult(
        result=report,
        result_metadata={"executor": "workflow_reporter", "artifact_count": 1, "upstream_tasks": len(upstream), "consumed_artifacts": len(refs)},
        artifact_payloads=artifact_payloads,
        execution_events=events,
    )


def _summary_csv(rows: list[dict[str, Any]]) -> str:
    output = io.StringIO()
    fieldnames = ["column", "count", "min", "max", "mean", "first", "last", "delta"]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in fieldnames})
    return output.getvalue()


def _markdown_report(task: RoomTask, *, rows: int, columns: list[str], trends: list[str]) -> str:
    lines = [
        "# Dataset Analysis Report",
        "",
        f"Task: {task.description.splitlines()[0][:180]}",
        "",
        "## Dataset",
        "",
        f"- Rows analyzed: **{rows}**",
        f"- Columns: {', '.join(columns)}",
        "",
        "## Key Trends",
        "",
    ]
    lines.extend(f"- {trend}" for trend in trends)
    lines.extend(["", "## Recommendation", "", "Review the largest absolute deltas first, then validate whether those movements match the expected data collection period and operational context."])
    return "\n".join(lines)


def _bar_chart_png(rows: list[dict[str, Any]], *, width: int = 720, height: int = 420) -> bytes:
    bg = (32, 24, 17)
    fg = (238, 216, 181)
    bar = (214, 183, 131)
    accent = (246, 231, 200)
    image = bytearray(bg * width * height)

    def pixel(x: int, y: int, color: tuple[int, int, int]) -> None:
        if 0 <= x < width and 0 <= y < height:
            offset = (y * width + x) * 3
            image[offset : offset + 3] = bytes(color)

    chart_left, chart_top, chart_right, chart_bottom = 70, 50, width - 30, height - 70
    for x in range(chart_left, chart_right):
        pixel(x, chart_bottom, fg)
    for y in range(chart_top, chart_bottom):
        pixel(chart_left, y, fg)
    values = [abs(float(row.get("delta") or 0.0)) for row in rows]
    max_value = max(values) if values else 1.0
    max_value = max(max_value, 1.0)
    count = max(1, len(rows))
    slot = max(24, (chart_right - chart_left - 20) // count)
    bar_width = max(14, min(52, slot - 10))
    for index, value in enumerate(values):
        bar_height = int((chart_bottom - chart_top - 20) * (value / max_value))
        x0 = chart_left + 14 + index * slot
        x1 = min(chart_right - 2, x0 + bar_width)
        y0 = chart_bottom - bar_height
        for x in range(x0, x1):
            for y in range(y0, chart_bottom):
                pixel(x, y, bar)
        for x in range(x0, x1):
            pixel(x, y0, accent)
    return _png_bytes(width, height, bytes(image))


def _png_bytes(width: int, height: int, rgb: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = bytearray()
    row_len = width * 3
    for y in range(height):
        raw.append(0)
        start = y * row_len
        raw.extend(rgb[start : start + row_len])
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
