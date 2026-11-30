import json
import statistics
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.a2a-external-edge.yml"
ENV_FILE = ROOT / ".env.a2a.external"
SECRETS = [
    ROOT / "secrets" / "a2a_edge_allowed_token",
    ROOT / "secrets" / "a2a_edge_forbidden_token",
    ROOT / "secrets" / "connexin_gateway_token",
]
EDGE = "a2a_external_edge"
PEER = "a2a_conformance_peer"
CARD_URL = "http://a2a_external_edge:8080/.well-known/agent-card.json"
EXPECTED_EVENTS = {
    ("gateway", "worker", "ticket_triage_request"),
    ("worker", "reviewer", "ticket_triage_draft"),
    ("reviewer", "gateway", "ticket_triage_result"),
}


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], *, input_text: str | None = None, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=ROOT,
        input=input_text,
        capture_output=True,
        text=True,
        shell=False,
        timeout=timeout,
        check=False,
    )


def compose(args: list[str], *, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return run(
        [
            "docker",
            "compose",
            "--env-file",
            str(ENV_FILE),
            "-f",
            str(COMPOSE_FILE),
        ]
        + args,
        timeout=timeout,
    )


def exec_service(service: str, args: list[str], *, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return compose(["exec", "-T", service] + args, timeout=timeout)


def secret_values() -> list[str]:
    values: list[str] = []
    for path in SECRETS:
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                values.append(value)
    return values


def assert_no_secret_values(text: str, context: str) -> None:
    for value in secret_values():
        if value in text:
            fail(f"secret value appeared in {context}")
    print_result("PASS", f"no secret values appeared in {context}")


def load_json_output(result: subprocess.CompletedProcess[str], context: str) -> dict:
    if result.returncode != 0:
        fail(f"{context} failed: {(result.stderr or result.stdout).strip()}")
    assert_no_secret_values(result.stdout + result.stderr, context)
    return json.loads(result.stdout)


def post_case(name: str, python_script: str) -> dict:
    result = exec_service(PEER, ["python3", "-c", python_script], timeout=30)
    return load_json_output(result, name)


def gateway_ledger(trace_id: str, task_id: str) -> list[dict]:
    script = (
        "import json, urllib.request; "
        "ledger=json.loads(urllib.request.urlopen('http://127.0.0.1:8080/ledger', timeout=5).read().decode()); "
        f"trace_id={trace_id!r}; task_id={task_id!r}; "
        "print(json.dumps([e for e in ledger if e.get('trace_id')==trace_id and e.get('task_id')==task_id]))"
    )
    result = run(["docker", "compose", "exec", "-T", "message_bus", "python3", "-c", script])
    if result.returncode != 0:
        fail("could not read baseline message_bus ledger for correlation")
    return json.loads(result.stdout)


def latency_summary(values: list[float]) -> dict:
    return {
        "count": len(values),
        "min": round(min(values), 3),
        "avg": round(statistics.mean(values), 3),
        "max": round(max(values), 3),
    }


def main() -> int:
    require(COMPOSE_FILE.exists(), "external edge Compose file exists")
    require(ENV_FILE.exists(), "private external edge env file exists")
    require(oct(ENV_FILE.stat().st_mode & 0o777) == "0o600", ".env.a2a.external is mode 600")
    for path in SECRETS:
        require(path.exists(), f"secret file exists: {path.relative_to(ROOT)}")
        require(oct(path.stat().st_mode & 0o777) == "0o600", f"secret file is mode 600: {path.relative_to(ROOT)}")

    config_result = compose(["config"])
    require(config_result.returncode == 0, "external edge Compose config is valid")
    assert_no_secret_values(config_result.stdout + config_result.stderr, "compose config output")
    config = config_result.stdout
    require("gateway_net" not in config and "alpha_net" not in config and "beta_net" not in config, "edge project does not attach to baseline Docker networks")
    require("0.0.0.0:" not in config, "edge project publishes no 0.0.0.0 host ports")
    require("host_ip: 127.0.0.1" in config and 'published: "19090"' in config, "edge project publishes only the official edge on loopback port 19090")
    require("no-new-privileges:true" in config, "no-new-privileges is configured")
    require("cap_drop" in config and "ALL" in config, "cap_drop ALL is configured")
    require("read_only: true" in config, "read_only true is configured")

    ps_result = compose(["ps", "--format", "json"])
    require(ps_result.returncode == 0, "external edge project status can be read")
    assert_no_secret_values(ps_result.stdout + ps_result.stderr, "compose ps output")

    for target in ("message_bus", "worker", "reviewer"):
        script = f"import socket; socket.getaddrinfo({target!r}, 8080); print('reachable')"
        result = exec_service(PEER, ["python3", "-c", script], timeout=10)
        require(result.returncode != 0, f"conformance peer cannot resolve baseline service name: {target}")

    card_result = exec_service(PEER, ["python3", "client.py", "card", "--card-url", CARD_URL], timeout=30)
    card = load_json_output(card_result, "official SDK Agent Card fetch")
    require(card.get("name") == "Connexin External A2A Edge", "Agent Card declares external edge identity")
    advertised_urls = [item.get("url") for item in card.get("supportedInterfaces", [])]
    require("https://connexin.tail0a1917.ts.net/a2a" in advertised_urls, "Agent Card advertises HTTPS Tailscale A2A URL")
    require(card.get("defaultInputModes") == ["application/json"], "Agent Card advertises application/json input only")
    require(card.get("defaultOutputModes") == ["application/json"], "Agent Card advertises application/json output only")
    require(any(skill.get("id") == "ticket_triage" for skill in card.get("skills", [])), "Agent Card declares ticket_triage only")
    interfaces = card.get("supportedInterfaces", [])
    require(any(i.get("protocolBinding") == "JSONRPC" and i.get("protocolVersion") == "1.0" for i in interfaces), "Agent Card advertises JSONRPC protocol 1.0")
    require(card.get("capabilities", {}).get("streaming") is False, "Agent Card does not advertise streaming")
    require(card.get("capabilities", {}).get("pushNotifications") is False, "Agent Card does not advertise push notifications")
    require("BearerAuth" in card.get("securitySchemes", {}), "Agent Card advertises BearerAuth")

    base_post = (
        "import json, urllib.request, urllib.error; "
        "url='http://a2a_external_edge:8080/a2a'; "
        "base_headers={'Content-Type':'application/json','A2A-Version':'1.0'}; "
        "payload={'jsonrpc':'2.0','id':'case','method':'SendMessage','params':{'message':{'role':'ROLE_USER','messageId':'case-msg','parts':[{'data':{'title':'Login locked','description':'User cannot log in','category':'account_access'},'mediaType':'application/json'}],'metadata':{'skill':'ticket_triage'}},'metadata':{'skill':'ticket_triage'}}}; "
    )
    no_token = post_case("missing token", base_post + "req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers=base_headers, method='POST');\ntry:\n urllib.request.urlopen(req, timeout=10); print('{}')\nexcept urllib.error.HTTPError as e:\n print(json.dumps({'status':e.code,'body':json.loads(e.read().decode())}))")
    require(no_token.get("status") == 401, "missing token returns 401")

    wrong_token = post_case("wrong token", base_post + "headers=dict(base_headers); headers['Authorization']='Bearer wrong-local-validation-token'; req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST');\ntry:\n urllib.request.urlopen(req, timeout=10); print('{}')\nexcept urllib.error.HTTPError as e:\n print(json.dumps({'status':e.code,'body':json.loads(e.read().decode())}))")
    require(wrong_token.get("status") == 401, "wrong token returns 401")

    forbidden = post_case("forbidden skill permission", base_post + "token=open('/run/secrets/a2a_edge_forbidden_token').read().strip(); headers=dict(base_headers); headers['Authorization']='Bearer '+token; req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST');\ntry:\n urllib.request.urlopen(req, timeout=10); print('{}')\nexcept urllib.error.HTTPError as e:\n print(json.dumps({'status':e.code,'body':json.loads(e.read().decode())}))")
    require(forbidden.get("status") == 403, "valid identity without skill permission returns 403")

    bad_content_type = post_case("bad content type", base_post + "token=open('/run/secrets/a2a_edge_allowed_token').read().strip(); headers={'Content-Type':'text/plain','A2A-Version':'1.0','Authorization':'Bearer '+token}; req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST');\ntry:\n urllib.request.urlopen(req, timeout=10); print('{}')\nexcept urllib.error.HTTPError as e:\n print(json.dumps({'status':e.code,'body':json.loads(e.read().decode())}))")
    require(bad_content_type.get("status") == 415, "unsupported content type returns 415")

    unsupported_skill = post_case("unsupported skill", base_post + "token=open('/run/secrets/a2a_edge_allowed_token').read().strip(); headers=dict(base_headers); headers['Authorization']='Bearer '+token; payload['params']['metadata']['skill']='not_allowed'; payload['params']['message']['metadata']['skill']='not_allowed'; req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST');\ntry:\n urllib.request.urlopen(req, timeout=10); print('{}')\nexcept urllib.error.HTTPError as e:\n print(json.dumps({'status':e.code,'body':json.loads(e.read().decode())}))")
    require(unsupported_skill.get("status") == 400, "unsupported skill returns 400")

    unsupported_method = post_case("unsupported method", base_post + "token=open('/run/secrets/a2a_edge_allowed_token').read().strip(); headers=dict(base_headers); headers['Authorization']='Bearer '+token; payload['method']='GetTask'; payload['params']={'id':'missing'}; req=urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method='POST');\nwith urllib.request.urlopen(req, timeout=10) as r:\n print(json.dumps({'status':r.status,'body':json.loads(r.read().decode())}))")
    require(unsupported_method.get("status") == 200 and "error" in unsupported_method.get("body", {}), "unsupported method returns JSON-RPC error")

    malformed = post_case("malformed request", "import json, urllib.request, urllib.error; token=open('/run/secrets/a2a_edge_allowed_token').read().strip(); req=urllib.request.Request('http://a2a_external_edge:8080/a2a', data=b'{bad json', headers={'Content-Type':'application/json','A2A-Version':'1.0','Authorization':'Bearer '+token}, method='POST');\ntry:\n urllib.request.urlopen(req, timeout=10); print('{}')\nexcept urllib.error.HTTPError as e:\n print(json.dumps({'status':e.code,'body':json.loads(e.read().decode())}))")
    require(malformed.get("status") == 400, "malformed request returns 400")

    outbound_rejections = exec_service(
        PEER,
        [
            "python3",
            "-c",
            (
                "import json; from config import validate_url; from client import fetch_card; import asyncio; "
                "cases={}; "
                "\nasync def main():\n"
                " tests={"
                "'external':'http://example.invalid/.well-known/agent-card.json',"
                "'localhost':'http://localhost:8080/.well-known/agent-card.json',"
                "'docker_service':'http://message_bus:8080/.well-known/agent-card.json',"
                "'scheme':'ftp://a2a_external_edge:8080/.well-known/agent-card.json',"
                "'userinfo':'http://user:pass@a2a_external_edge:8080/.well-known/agent-card.json'"
                "};\n"
                " for name,url in tests.items():\n"
                "  try:\n"
                "   await fetch_card(url)\n"
                "   cases[name]='ACCEPTED'\n"
                "  except Exception:\n"
                "   cases[name]='REJECTED'\n"
                " print(json.dumps(cases, sort_keys=True))\n"
                "asyncio.run(main())"
            ),
        ],
        timeout=30,
    )
    outbound = load_json_output(outbound_rejections, "outbound destination rejection checks")
    for case_name in ("external", "localhost", "docker_service", "scheme", "userinfo"):
        require(outbound.get(case_name) == "REJECTED", f"outbound client rejects {case_name} destination")

    sdk_http: list[float] = []
    workflow: list[float] = []
    total: list[float] = []
    last_result: dict | None = None
    for index in range(10):
        result = exec_service(
            PEER,
            [
                "python3",
                "client.py",
                "send-ticket",
                "--card-url",
                CARD_URL,
                "--title",
                f"Login locked {index}",
                "--description",
                "User cannot log in after password reset and account is locked.",
                "--category",
                "account_access",
            ],
            timeout=45,
        )
        body = load_json_output(result, f"official SDK SendMessage request {index + 1}")
        require(body.get("status") == "completed", f"official SDK SendMessage request {index + 1} completed")
        latencies = body.get("latency_ms", {})
        sdk_http.append(float(latencies["sdk_client_http"]))
        if latencies.get("connexin_workflow") is not None:
            workflow.append(float(latencies["connexin_workflow"]))
        total.append(float(latencies["total_edge_to_edge"]))
        last_result = body

    assert last_result is not None
    mapping = last_result.get("identifier_mapping") or {}
    connexin = last_result.get("connexin") or {}
    require(bool(mapping.get("a2aTaskId") or mapping.get("a2a_task_id")), "response records A2A task ID")
    require(bool(mapping.get("a2aContextId") or mapping.get("a2a_context_id")), "response records A2A context ID")
    trace_id = connexin.get("traceId") or connexin.get("trace_id") or mapping.get("connexinTraceId") or mapping.get("connexin_trace_id")
    task_id = connexin.get("taskId") or connexin.get("task_id") or mapping.get("connexinTaskId") or mapping.get("connexin_task_id")
    require(bool(trace_id), "response records Connexin trace_id")
    require(bool(task_id), "response records Connexin task_id")
    ledger = gateway_ledger(str(trace_id), str(task_id))
    actual_events = {
        (event.get("sender"), event.get("receiver"), event.get("message_type"))
        for event in ledger
        if event.get("status") == "delivered"
    }
    require(EXPECTED_EVENTS.issubset(actual_events), "baseline ledger contains worker/reviewer workflow for SDK request")

    summary = {
        "sdk_client_http_latency_ms": latency_summary(sdk_http),
        "connexin_workflow_latency_ms": latency_summary(workflow),
        "total_edge_to_edge_latency_ms": latency_summary(total),
    }
    print(json.dumps({"latency_summary": summary}, indent=2, sort_keys=True))

    logs = compose(["logs", "--no-color"], timeout=30)
    require(logs.returncode == 0, "experimental edge logs can be read")
    assert_no_secret_values(logs.stdout + logs.stderr, "experimental edge logs")

    print_result("PASS", "A2A external edge validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
