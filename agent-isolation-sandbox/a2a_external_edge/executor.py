import json
import time
from typing import Any

import httpx
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types import Artifact, Message, Part, Role, Task, TaskState, TaskStatus
from google.protobuf import json_format
from google.protobuf.struct_pb2 import Struct, Value
from google.protobuf.timestamp_pb2 import Timestamp

from config import gateway_a2a_url, read_secret_file


def value_from_dict(data: dict[str, Any]) -> Value:
    return json_format.ParseDict(data, Value())


def struct_from_dict(data: dict[str, Any]) -> Struct:
    return json_format.ParseDict(data, Struct())


def value_to_python(value: Value) -> Any:
    return json_format.MessageToDict(value)


def message_metadata(message: Message | None) -> dict[str, Any]:
    if message is None:
        return {}
    return json_format.MessageToDict(message.metadata)


def extract_ticket(message: Message | None) -> dict[str, Any]:
    if message is None:
        raise ValueError("missing message")
    for part in message.parts:
        if part.WhichOneof("content") == "data":
            data = value_to_python(part.data)
            if isinstance(data, dict):
                title = str(data.get("title") or "").strip()
                description = str(data.get("description") or data.get("content") or "").strip()
                category_value = data.get("category")
                category = str(category_value).strip() if category_value is not None else None
                if title and description:
                    return {"title": title, "description": description, "category": category}
        if part.WhichOneof("content") == "text":
            text = part.text.strip()
            if text:
                return {"title": text.splitlines()[0][:120], "description": text, "category": None}
    raise ValueError("ticket_triage requires title and description")


class ConnexinEdgeExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        a2a_task_id = context.task_id or ""
        a2a_context_id = context.context_id or ""
        metadata = message_metadata(context.message)
        skill = metadata.get("skill")
        if skill != "ticket_triage":
            raise ValueError("unsupported skill")

        ticket = extract_ticket(context.message)
        gateway_payload = {
            "id": a2a_task_id,
            "method": "message/send",
            "params": {
                "metadata": {"skill": "ticket_triage"},
                "message": {
                    "parts": [
                        {
                            "kind": "data",
                            "data": ticket,
                        }
                    ]
                },
            },
        }

        gateway_token = read_secret_file("CONNEXIN_GATEWAY_TOKEN_FILE")
        started = time.monotonic()
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                gateway_a2a_url(),
                json=gateway_payload,
                headers={"Authorization": f"Bearer {gateway_token}"},
            )
        workflow_latency_ms = round((time.monotonic() - started) * 1000, 3)
        try:
            gateway_body = response.json()
        except json.JSONDecodeError as exc:
            raise RuntimeError("gateway returned non-JSON response") from exc
        if response.status_code != 200 or gateway_body.get("status") != "completed":
            raise RuntimeError("gateway workflow request failed")

        connexin_trace_id = gateway_body.get("trace_id")
        connexin_task_id = gateway_body.get("task_id")
        result_payload = {
            "status": "completed",
            "skill": "ticket_triage",
            "connexin": {
                "trace_id": connexin_trace_id,
                "task_id": connexin_task_id,
                "message_bus_path": gateway_body.get("message_bus_path"),
            },
            "a2a": {
                "task_id": a2a_task_id,
                "context_id": a2a_context_id,
            },
            "identifier_mapping": {
                "a2a_task_id": a2a_task_id,
                "a2a_context_id": a2a_context_id,
                "connexin_trace_id": connexin_trace_id,
                "connexin_task_id": connexin_task_id,
                "identifiers_equal": a2a_task_id == connexin_task_id,
            },
            "latency_ms": {
                "connexin_workflow": workflow_latency_ms,
            },
            "result": gateway_body.get("result", {}),
        }

        timestamp = Timestamp()
        timestamp.GetCurrentTime()
        task = Task(
            id=a2a_task_id,
            context_id=a2a_context_id,
            status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED, timestamp=timestamp),
            artifacts=[
                Artifact(
                    artifact_id="ticket_triage_result",
                    name="ticket_triage_result",
                    parts=[
                        Part(
                            data=value_from_dict(result_payload),
                            media_type="application/json",
                        )
                    ],
                    metadata=struct_from_dict({"result_type": "ticket_triage"}),
                )
            ],
            history=[
                context.message,
                Message(
                    role=Role.ROLE_AGENT,
                    task_id=a2a_task_id,
                    context_id=a2a_context_id,
                    message_id=f"{a2a_task_id}-completed",
                    parts=[
                        Part(
                            data=value_from_dict(result_payload),
                            media_type="application/json",
                        )
                    ],
                    metadata=struct_from_dict({"skill": "ticket_triage"}),
                ),
            ],
            metadata=struct_from_dict(result_payload),
        )
        await event_queue.enqueue_event(task)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        timestamp = Timestamp()
        timestamp.GetCurrentTime()
        await event_queue.enqueue_event(
            Task(
                id=context.task_id or "",
                context_id=context.context_id or "",
                status=TaskStatus(state=TaskState.TASK_STATE_CANCELED, timestamp=timestamp),
            )
        )
