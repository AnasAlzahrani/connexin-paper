import json
import sys
from pathlib import Path
from typing import Any


REGISTRY_PATH = Path("policies/agent_capabilities.json")
REQUIRED_AGENTS = {"gateway", "message_bus", "worker", "reviewer"}
REQUIRED_FIELDS = {
    "name",
    "role",
    "description",
    "allowed_receivers",
    "allowed_message_types",
    "allowed_tools",
    "data_labels",
    "trust_level",
    "network_scope",
    "notes",
}
BASELINE_ROUTES = {
    "gateway": "worker",
    "worker": "reviewer",
    "reviewer": "gateway",
}


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    sys.exit(1)


def load_registry() -> dict[str, Any]:
    if not REGISTRY_PATH.exists():
        fail(f"registry file not found: {REGISTRY_PATH}")

    try:
        return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"registry JSON is invalid: {exc}")


def validate_agent_fields(agent: dict[str, Any]) -> None:
    name = agent.get("name", "<unknown>")
    missing_fields = sorted(REQUIRED_FIELDS - set(agent))
    if missing_fields:
        fail(f"{name} is missing required fields: {missing_fields}")

    for field in ("allowed_receivers", "allowed_message_types", "allowed_tools", "data_labels"):
        if not isinstance(agent[field], list):
            fail(f"{name}.{field} must be a list")

    if not agent["trust_level"]:
        fail(f"{name}.trust_level must not be empty")

    if not agent["network_scope"]:
        fail(f"{name}.network_scope must not be empty")


def main() -> int:
    registry = load_registry()
    agents = registry.get("agents")
    if not isinstance(agents, list):
        fail("registry must contain an agents list")

    agents_by_name = {}
    for agent in agents:
        if not isinstance(agent, dict):
            fail("each agent entry must be an object")
        name = agent.get("name")
        if not isinstance(name, str) or not name:
            fail("each agent entry must have a non-empty string name")
        if name in agents_by_name:
            fail(f"duplicate agent entry: {name}")
        agents_by_name[name] = agent

    missing_agents = sorted(REQUIRED_AGENTS - set(agents_by_name))
    if missing_agents:
        fail(f"missing required agents: {missing_agents}")
    print_result("PASS", "all required agents exist")

    for agent in agents_by_name.values():
        validate_agent_fields(agent)
    print_result("PASS", "all required fields and list fields are valid")

    for agent in agents_by_name.values():
        name = agent["name"]
        for receiver in agent["allowed_receivers"]:
            if receiver not in agents_by_name:
                fail(f"{name} has unknown allowed receiver: {receiver}")
    print_result("PASS", "all allowed receivers are known agents")

    for sender, receiver in BASELINE_ROUTES.items():
        if receiver not in agents_by_name[sender]["allowed_receivers"]:
            fail(f"baseline route missing from registry: {sender} -> {receiver}")
    print_result("PASS", "baseline route intent is preserved")

    print_result("PASS", "agent capability registry validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
