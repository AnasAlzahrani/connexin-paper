from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from agentcom_room import Room, RoomStore, RoomTask, TASK_TERMINAL_STATES, utc_timestamp


MAX_WORKFLOW_DEPTH = 3
MAX_WORKFLOW_CHILDREN = 12
CHILD_TERMINAL_OK = {"COMPLETED"}
CHILD_TERMINAL_BAD = {"FAILED", "REJECTED", "CANCELED", "BLOCKED"}


@dataclass(frozen=True)
class WorkflowAdvanceResult:
    changed: bool
    parent_task_ids: list[str]
    child_task_ids: list[str]
    completed_parent_ids: list[str]
    failed_parent_ids: list[str]


def _event(task: RoomTask, event_type: str, summary: str, *, category: str = "WORKFLOW", status: str = "COMPLETED", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "event_id": f"exec-{uuid4().hex[:12]}",
        "task_id": task.task_id,
        "parent_task_id": task.parent_task_id,
        "agent_id": task.assignee_agent_id,
        "timestamp": utc_timestamp(),
        "category": category,
        "type": event_type,
        "status": status,
        "summary": summary,
    }
    if metadata:
        data["metadata"] = dict(metadata)
    return data


def _safe_key(value: object) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.:-]+", "-", str(value or "").strip()).strip("-._:")
    return (cleaned or "child")[:40]


def _child_id(parent: RoomTask, key: str) -> str:
    root = (parent.root_task_id or parent.task_id).removeprefix("task-")[:12]
    return f"task-{root}-{_safe_key(key)}"[:120]


def _workflow_spec(parent: RoomTask) -> dict[str, Any]:
    inputs = parent.inputs if isinstance(parent.inputs, dict) else {}
    workflow = inputs.get("workflow")
    return workflow if isinstance(workflow, dict) else {}


def _children(spec: dict[str, Any]) -> list[dict[str, Any]]:
    raw = spec.get("children")
    return [dict(item) for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _validate_workflow(parent: RoomTask, spec: dict[str, Any]) -> tuple[bool, str]:
    children = _children(spec)
    if not children:
        return False, "workflow has no child tasks"
    if len(children) > MAX_WORKFLOW_CHILDREN:
        return False, f"workflow has too many child tasks; maximum is {MAX_WORKFLOW_CHILDREN}"
    depth = int(spec.get("depth") or 1)
    if depth > MAX_WORKFLOW_DEPTH:
        return False, f"workflow depth exceeds maximum {MAX_WORKFLOW_DEPTH}"
    keys = [_safe_key(item.get("key") or item.get("goal")) for item in children]
    if len(set(keys)) != len(keys):
        return False, "workflow child keys must be unique"
    known = set(keys)
    for item, key in zip(children, keys):
        deps = item.get("depends_on") or []
        if not isinstance(deps, list):
            return False, f"workflow child {key} has malformed dependencies"
        for dep in deps:
            if _safe_key(dep) not in known:
                return False, f"workflow child {key} depends on unknown child {_safe_key(dep)}"
    graph = {key: [_safe_key(dep) for dep in (item.get("depends_on") or [])] for item, key in zip(children, keys)}
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(key: str) -> bool:
        if key in visiting:
            return False
        if key in visited:
            return True
        visiting.add(key)
        for dep in graph[key]:
            if not visit(dep):
                return False
        visiting.remove(key)
        visited.add(key)
        return True

    if not all(visit(key) for key in keys):
        return False, "workflow dependency cycle detected"
    return True, ""


def _workflow_state(parent: RoomTask) -> dict[str, Any]:
    state = parent.result_metadata.get("workflow") if isinstance(parent.result_metadata, dict) else None
    return dict(state) if isinstance(state, dict) else {"status": "RUNNING", "children": {}}


def _child_by_key(room: Room, parent: RoomTask, key: str) -> RoomTask | None:
    expected = _child_id(parent, key)
    if expected in room.tasks:
        return room.tasks[expected]
    for task in room.tasks.values():
        if task.parent_task_id == parent.task_id and task.inputs.get("workflow_child_key") == key:
            return task
    return None


def _collect_artifacts(room: Room, parent: RoomTask, keys: list[str]) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for key in keys:
        child = _child_by_key(room, parent, _safe_key(key))
        if child is None:
            continue
        for artifact in child.artifacts:
            if not isinstance(artifact, dict):
                continue
            artifact_id = str(artifact.get("artifact_id") or "")
            if artifact_id and artifact_id not in seen:
                item = dict(artifact)
                item.setdefault("metadata", {})
                if isinstance(item["metadata"], dict):
                    item["metadata"] = {**item["metadata"], "consumed_from_task_id": child.task_id, "workflow_child_key": key}
                artifacts.append(item)
                seen.add(artifact_id)
    return artifacts


def _child_inputs(room: Room, parent: RoomTask, child_spec: dict[str, Any], key: str) -> dict[str, Any]:
    inputs = dict(child_spec.get("inputs") if isinstance(child_spec.get("inputs"), dict) else {})
    parent_inputs = parent.inputs if isinstance(parent.inputs, dict) else {}
    for name in child_spec.get("copy_parent_inputs") or []:
        if isinstance(name, str) and name in parent_inputs:
            inputs[name] = parent_inputs[name]
    consume = [_safe_key(item) for item in (child_spec.get("consume_artifacts_from") or [])]
    if consume:
        artifacts = _collect_artifacts(room, parent, consume)
        inputs["artifact_refs"] = artifacts
        inputs["consumes_from"] = consume
        summaries = []
        for dep_key in consume:
            child = _child_by_key(room, parent, dep_key)
            if child is not None:
                summaries.append({"child_key": dep_key, "task_id": child.task_id, "status": child.status, "result": child.result, "artifacts": child.artifacts})
        inputs["upstream_results"] = summaries
    inputs["workflow_child_key"] = key
    inputs["root_task_id"] = parent.root_task_id or parent.task_id
    return inputs


def advance_workflows(store: RoomStore, room_id: str, *, actor_agent_id: str = "") -> WorkflowAdvanceResult:
    changed = False
    parent_ids: list[str] = []
    child_ids: list[str] = []
    completed: list[str] = []
    failed: list[str] = []
    while True:
        progressed = False
        room = store.load(room_id)
        parents = [task for task in room.tasks.values() if not task.parent_task_id and _workflow_spec(task) and task.status not in TASK_TERMINAL_STATES]
        for parent in sorted(parents, key=lambda item: item.created_at):
            parent_ids.append(parent.task_id)
            spec = _workflow_spec(parent)
            valid, error = _validate_workflow(parent, spec)
            if not valid:
                store.update_task(room.room_id, parent.task_id, status="FAILED", error=error, progress="Workflow validation failed.", actor_agent_id=actor_agent_id or parent.assignee_agent_id)
                failed.append(parent.task_id)
                changed = progressed = True
                continue
            state = _workflow_state(parent)
            children = _children(spec)
            by_key = {_safe_key(item.get("key") or item.get("goal")): item for item in children}
            child_tasks = {key: _child_by_key(room, parent, key) for key in by_key}
            bad_required = [key for key, spec_item in by_key.items() if spec_item.get("required", True) and child_tasks[key] is not None and child_tasks[key].status in CHILD_TERMINAL_BAD]
            if bad_required:
                detail = f"Required child failed or blocked: {', '.join(bad_required)}"
                store.update_task(room.room_id, parent.task_id, status="FAILED", error=detail, progress="Workflow failed.", result_metadata={"workflow": {**state, "status": "FAILED", "failed_children": bad_required}}, execution_events=[_event(parent, "WORKFLOW_FAILED", detail, status="FAILED", metadata={"failed_children": bad_required})], actor_agent_id=actor_agent_id or parent.assignee_agent_id)
                failed.append(parent.task_id)
                changed = progressed = True
                continue
            required_keys = [key for key, spec_item in by_key.items() if spec_item.get("required", True)]
            if required_keys and all(child_tasks[key] is not None and child_tasks[key].status in CHILD_TERMINAL_OK for key in required_keys):
                artifacts = _collect_artifacts(room, parent, list(by_key))
                summaries = []
                for key in by_key:
                    child = child_tasks[key]
                    if child is not None:
                        summaries.append(f"- {key}: {child.status} ({child.task_id})")
                result = "# Workflow Completed\n\n" + "\n".join(summaries)
                if artifacts:
                    result += "\n\n## Artifacts\n" + "\n".join(f"- {item.get('name')} ({item.get('artifact_id')}) from {item.get('task_id')}" for item in artifacts)
                store.update_task(room.room_id, parent.task_id, status="COMPLETED", result=result, progress="Workflow completed successfully.", artifacts=artifacts, result_metadata={"workflow": {**state, "status": "COMPLETED", "required_children": required_keys, "child_count": len(by_key)}}, execution_events=[_event(parent, "WORKFLOW_COMPLETED", "All required child Tasks completed.", metadata={"required_children": required_keys})], actor_agent_id=actor_agent_id or parent.assignee_agent_id)
                completed.append(parent.task_id)
                changed = progressed = True
                continue
            for key, child_spec in by_key.items():
                if child_tasks[key] is not None:
                    continue
                deps = [_safe_key(item) for item in (child_spec.get("depends_on") or [])]
                if any(child_tasks.get(dep) is None or child_tasks[dep].status not in CHILD_TERMINAL_OK for dep in deps):
                    continue
                assignee = str(child_spec.get("assigned_to") or "").strip()
                if not assignee or assignee not in room.members:
                    store.update_task(room.room_id, parent.task_id, status="FAILED", error=f"Workflow child {key} has no valid assignee.", progress="Workflow child assignment failed.", actor_agent_id=actor_agent_id or parent.assignee_agent_id)
                    failed.append(parent.task_id)
                    changed = progressed = True
                    break
                child = store.assign_task(
                    room.room_id,
                    parent.sender_agent_id,
                    assignee,
                    str(child_spec.get("goal") or key),
                    task_id=_child_id(parent, key),
                    root_task_id=parent.root_task_id or parent.task_id,
                    parent_task_id=parent.task_id,
                    expected_output=str(child_spec.get("expected_output") or ""),
                    priority=str(child_spec.get("priority") or parent.priority),
                    inputs=_child_inputs(room, parent, child_spec, key),
                    routing=dict(child_spec.get("routing") if isinstance(child_spec.get("routing"), dict) else {}),
                )
                child_ids.append(child.task_id)
                child_map = dict(state.get("children") if isinstance(state.get("children"), dict) else {})
                child_map[key] = child.task_id
                state = {**state, "status": "RUNNING", "children": child_map}
                store.update_task(room.room_id, parent.task_id, status=parent.status, progress=f"Workflow child created: {key}", result_metadata={"workflow": state}, execution_events=[_event(parent, "SUBTASK_CREATED", f"Child Task created: {key}", category="SUBTASK", metadata={"child_task_id": child.task_id, "child_key": key, "depends_on": deps})], actor_agent_id=actor_agent_id or parent.assignee_agent_id)
                changed = progressed = True
                break
        if not progressed:
            break
    return WorkflowAdvanceResult(changed=changed, parent_task_ids=parent_ids, child_task_ids=child_ids, completed_parent_ids=completed, failed_parent_ids=failed)
