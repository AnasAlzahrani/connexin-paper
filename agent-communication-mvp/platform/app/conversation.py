from __future__ import annotations

from typing import Any


IDENTITY_LABELS = {
    "ui": "Operator / Web UI",
    "coordinator": "Coordinator",
    "analytics": "Analytics",
    "reviewer": "Reviewer",
}

ACK_TYPES = {"task.ack", "task.received"}


def payload_summary(message: dict[str, Any] | None) -> str:
    if not message:
        return ""
    payload = message.get("payload", {})
    message_type = message.get("message_type", "message")
    if "acknowledgement" in payload:
        return str(payload["acknowledgement"])
    if "question" in payload:
        return str(payload["question"])
    if "artifact" in payload:
        artifact = payload["artifact"]
        return f"Artifact {artifact.get('artifact_id', 'unknown')} from {artifact.get('source', 'unknown')}"
    if "review" in payload:
        review = payload["review"]
        return f"Review {review.get('status', 'unknown')}"
    if "status" in payload:
        return str(payload["status"])
    return message_type


def artifact_references_for_request(message: dict[str, Any]) -> list[dict[str, Any]]:
    payload = message.get("payload", {})
    artifact = payload.get("artifact")
    if not isinstance(artifact, dict):
        return []
    return [
        {
            "artifact_id": artifact.get("artifact_id"),
            "artifact_type": artifact.get("artifact_type"),
            "source": artifact.get("source"),
            "record_count": artifact.get("record_count"),
        }
    ]


def response_action(response: dict[str, Any] | None, interaction: dict[str, Any]) -> dict[str, Any] | None:
    if not response or response.get("message_type") in ACK_TYPES:
        return None
    action_type = "produced_message" if response.get("receiver") != interaction["sender"] else "reply"
    return {
        "action_type": action_type,
        "message_id": response.get("message_id"),
        "in_reply_to": response.get("in_reply_to"),
        "sender": response.get("sender"),
        "receiver": response.get("receiver"),
        "message_type": response.get("message_type"),
        "summary": interaction.get("response_summary") or payload_summary(response),
        "timestamp": interaction.get("responded_at"),
    }


def build_conversation(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    produced_by_message_id: dict[str, dict[str, Any]] = {}
    acknowledgements_by_message_id: dict[str, list[dict[str, Any]]] = {}

    for interaction in trace:
        response = interaction.get("response")
        if not response:
            continue
        if response.get("message_type") in ACK_TYPES:
            acknowledgements_by_message_id.setdefault(response.get("in_reply_to"), []).append(
                {
                    "message_id": response.get("message_id"),
                    "in_reply_to": response.get("in_reply_to"),
                    "sender": response.get("sender"),
                    "receiver": response.get("receiver"),
                    "message_type": response.get("message_type"),
                    "summary": interaction.get("response_summary") or payload_summary(response),
                    "timestamp": interaction.get("responded_at"),
                    "latency_ms": interaction.get("latency_ms"),
                }
            )
        elif response.get("receiver") != interaction["sender"]:
            produced_by_message_id[response["message_id"]] = {
                "source_interaction_id": interaction["interaction_id"],
                "produced_at": interaction.get("responded_at"),
                "producer_response": response,
                "producer_action": response_action(response, interaction),
            }

    messages: list[dict[str, Any]] = []
    for interaction in trace:
        request = interaction["request"]
        request_statuses = [entry["status"] for entry in interaction["status_history"]]
        produced_context = produced_by_message_id.get(interaction["message_id"])
        lifecycle = []
        if produced_context:
            lifecycle.append("produced")
        lifecycle.extend(status for status in ("sent", "routed", "delivered", "received", "processing", "responded") if status in request_statuses)

        if request.get("sender") == "ui":
            kind = "operator_message"
        elif produced_context:
            kind = "produced_message"
        else:
            kind = "agent_message"

        if interaction["delivery_status"] in {"failed", "rejected"}:
            kind = "system_security_event"
            lifecycle = [interaction["delivery_status"]]

        action = response_action(interaction.get("response"), interaction)
        if action and action["action_type"] == "produced_message" and produced_context is None:
            # This is a produced output that will appear as a later canonical request.
            action["canonical_message_id"] = action["message_id"]

        messages.append(
            {
                "conversation_id": interaction["message_id"],
                "sequence": len(messages),
                "interaction_id": interaction["interaction_id"],
                "source_interaction_id": produced_context["source_interaction_id"] if produced_context else None,
                "task_id": interaction["task_id"],
                "trace_id": interaction["trace_id"],
                "message_id": interaction["message_id"],
                "canonical_message_id": interaction["message_id"],
                "in_reply_to": interaction["in_reply_to"],
                "kind": kind,
                "sender": interaction["sender"],
                "receiver": interaction["receiver"],
                "sender_label": IDENTITY_LABELS.get(interaction["sender"], interaction["sender"]),
                "receiver_label": IDENTITY_LABELS.get(interaction["receiver"], interaction["receiver"]),
                "message_type": interaction["message_type"],
                "content": interaction["request_summary"],
                "timestamp": produced_context["produced_at"] if produced_context else interaction["sent_at"],
                "sent_at": interaction["sent_at"],
                "status": interaction["delivery_status"],
                "visible_statuses": lifecycle,
                "response_correlation": interaction["response"]["in_reply_to"] if interaction.get("response") else None,
                "latency_ms": interaction["latency_ms"],
                "artifact_references": artifact_references_for_request(request),
                "acknowledgements": acknowledgements_by_message_id.get(interaction["message_id"], []),
                "resulting_action": action,
                "error": interaction["error"],
                "technical": {
                    "nonce": request.get("nonce"),
                    "idempotency_key": request.get("idempotency_key"),
                    "signature_status": "SIMULATED LOCAL EVENT",
                    "status_history": interaction["status_history"],
                },
            }
        )
    return messages
