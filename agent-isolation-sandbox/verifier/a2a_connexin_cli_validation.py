import importlib.machinery
import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
WRAPPER = ROOT / "connexin-a2a"
CLIENT = ROOT / "a2a_connexin_peer" / "manual_client.py"
ENV_FILE = ROOT / ".env.a2a.connexin"
DOC = ROOT / "A2A_CONNEXIN_CLI.md"
BASELINE_FILES = [
    ROOT / "docker-compose.yml",
    ROOT / "gateway" / "main.py",
    ROOT / "message_bus" / "main.py",
    ROOT / "agent_alpha" / "main.py",
    ROOT / "agent_beta" / "main.py",
    ROOT / "policies" / "agent_capabilities.json",
]


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=ROOT,
        input=input_text,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )


def load_private_env_values() -> list[str]:
    values: list[str] = []
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        _key, value = stripped.split("=", 1)
        value = value.strip().strip("'\"")
        if value:
            values.append(value)
    return values


def require_no_secret_values(text: str, secret_values: list[str], context: str) -> None:
    for value in secret_values:
        if value and value in text:
            fail(f"secret value appeared in {context}")
    print_result("PASS", f"no secret values appeared in {context}")


def load_wrapper_module():
    loader = importlib.machinery.SourceFileLoader("connexin_a2a_wrapper", str(WRAPPER))
    return loader.load_module()


def main() -> int:
    require(WRAPPER.exists(), "connexin-a2a exists")
    require(DOC.exists(), "A2A_CONNEXIN_CLI.md exists")
    require(CLIENT.exists(), "manual_client.py exists")
    require(ENV_FILE.exists(), ".env.a2a.connexin exists")
    require(oct(ENV_FILE.stat().st_mode & 0o777) == "0o600", ".env.a2a.connexin remains mode 600")
    require(WRAPPER.stat().st_mode & 0o111 != 0, "connexin-a2a is executable")

    wrapper_text = WRAPPER.read_text(encoding="utf-8")
    client_text = CLIENT.read_text(encoding="utf-8")
    doc_text = DOC.read_text(encoding="utf-8")
    secret_values = load_private_env_values()

    require("shell=True" not in wrapper_text, "wrapper does not use shell=True")
    require("os.system" not in wrapper_text, "wrapper does not use os.system")
    require("eval(" not in wrapper_text, "wrapper does not use eval")
    require("Authorization" not in wrapper_text, "wrapper does not contain Authorization header handling")
    require("time.sleep(" not in wrapper_text, "demo does not use simulated delays")
    for banned in (
        "connection established",
        "Worker is thinking",
        "Reviewer is reviewing",
        "pairing code",
        "approval code",
    ):
        require(banned not in wrapper_text, f"demo does not contain fake message: {banned}")
    for context, text in (
        ("wrapper source", wrapper_text),
        ("manual client source", client_text),
        ("CLI documentation", doc_text),
    ):
        require_no_secret_values(text, secret_values, context)

    for path in BASELINE_FILES:
        require(path.exists(), f"baseline file exists unchanged target: {path.relative_to(ROOT)}")

    wrapper = load_wrapper_module()
    for field_name, value, max_length in (
        ("title", "", wrapper.MAX_TITLE_LENGTH),
        ("description", "", wrapper.MAX_DESCRIPTION_LENGTH),
    ):
        try:
            wrapper.validate_text(value, field_name, max_length)
            fail(f"{field_name} empty input was accepted")
        except ValueError:
            print_result("PASS", f"{field_name} empty input is rejected")

    try:
        wrapper.validate_text("x" * (wrapper.MAX_TITLE_LENGTH + 1), "title", wrapper.MAX_TITLE_LENGTH)
        fail("oversized title was accepted")
    except ValueError:
        print_result("PASS", "oversized title is rejected locally")

    try:
        wrapper.validate_text("bad\nvalue", "title", wrapper.MAX_TITLE_LENGTH)
        fail("control characters were accepted")
    except ValueError:
        print_result("PASS", "control characters are rejected locally")

    help_result = run([str(WRAPPER), "help"])
    require(help_result.returncode == 0 and "Usage:" in help_result.stdout, "help command works")
    require("demo" in help_result.stdout, "help documents demo command")

    status_result = run([str(WRAPPER), "status"])
    require(status_result.returncode == 0 and "external_peer" in status_result.stdout, "status command works")

    card_result = run([str(WRAPPER), "card"])
    require(card_result.returncode == 0 and "Connexin" in card_result.stdout, "card command works")

    demo_cancel_before_discovery = run([str(WRAPPER), "demo"], input_text="n\n")
    require(demo_cancel_before_discovery.returncode == 0, "demo cancel before discovery exits successfully")
    require("Demo cancelled before Agent Card discovery" in demo_cancel_before_discovery.stdout, "demo can cancel before Agent Card request")
    require("Agent Card discovery result" not in demo_cancel_before_discovery.stdout, "demo cancel before discovery does not fetch Agent Card")
    require("A2A request sent" not in demo_cancel_before_discovery.stdout, "demo cancel before discovery does not send A2A request")
    require_no_secret_values(
        demo_cancel_before_discovery.stdout + demo_cancel_before_discovery.stderr,
        secret_values,
        "demo cancel-before-discovery output",
    )

    demo_discovery_only = run([str(WRAPPER), "demo"], input_text="y\n5\n")
    require(demo_discovery_only.returncode == 0, "demo discovery-only path exits successfully")
    require("Agent Card discovery result" in demo_discovery_only.stdout, "demo discovery-only path fetches Agent Card")
    require("Demo cancelled before sending an A2A task" in demo_discovery_only.stdout, "demo can cancel before A2A task")
    require("A2A request sent" not in demo_discovery_only.stdout, "demo discovery-only path does not send valid A2A request")
    require_no_secret_values(
        demo_discovery_only.stdout + demo_discovery_only.stderr,
        secret_values,
        "demo discovery-only output",
    )

    invalid_result = run(
        [str(WRAPPER), "triage"],
        input_text="\nDescription should not be accepted\naccount_access\n",
    )
    require(invalid_result.returncode != 0, "invalid interactive triage input is rejected")

    stdin_invalid = run(
        [
            "docker",
            "compose",
            "--env-file",
            ".env.a2a.connexin",
            "-f",
            "docker-compose.a2a-connexin-integration.yml",
            "exec",
            "-T",
            "external_peer",
            "python3",
            "manual_client.py",
            "triage-stdin",
        ],
        input_text=json.dumps({"title": "x", "description": "y", "extra": "denied"}),
    )
    require(stdin_invalid.returncode != 0, "stdin triage mode rejects unsupported fields")

    print_result("PASS", "Connexin A2A CLI validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
