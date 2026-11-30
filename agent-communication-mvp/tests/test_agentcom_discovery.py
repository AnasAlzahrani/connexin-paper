from __future__ import annotations

import argparse
import io
import json
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import agentcom_client
from agentcom_client import agent_card_urls, fetch_agent_card
from agentcom_product import AgentRegistry, ProductError, card_to_known_agent, command_discover, render_agent_list, write_private_json


def http_error(url: str, code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, "Not Found" if code == 404 else "Forbidden", hdrs=None, fp=None)


def card(
    *,
    name: str = "Research Agent",
    agent_id: str = "agent-alpha",
    skill_id: str = "skill.alpha",
    endpoint: str = "http://alpha.example:18443",
    description: str = "Searches and summarizes evidence.",
) -> dict:
    return {
        "name": name,
        "description": description,
        "supportedInterfaces": [
            {
                "url": endpoint,
                "protocolBinding": "HTTP+JSON",
                "protocolVersion": "1.0",
            }
        ],
        "capabilities": {
            "extensions": [
                {
                    "uri": "https://agentcom.dev/extensions/pairing/v1",
                    "params": {"agentId": agent_id, "nodeId": "node-alpha"},
                }
            ]
        },
        "skills": [{"id": skill_id, "name": "Research", "description": description}],
        "securityRequirements": [{"schemes": {"agentcomBearer": {"list": []}}}],
    }


class AgentCardDiscoveryTests(unittest.TestCase):
    def test_agent_card_url_resolution_supports_base_and_explicit_paths(self) -> None:
        self.assertEqual(
            agent_card_urls("http://alpha.example:18443"),
            [
                "http://alpha.example:18443/.well-known/agent-card.json",
                "http://alpha.example:18443/agent-card.json",
            ],
        )
        self.assertEqual(agent_card_urls("http://alpha.example:18443/.well-known/agent-card.json"), ["http://alpha.example:18443/.well-known/agent-card.json"])
        self.assertEqual(agent_card_urls("http://alpha.example:18443/agent-card.json"), ["http://alpha.example:18443/agent-card.json"])
        self.assertEqual(
            agent_card_urls("http://alpha.example:18443/base?ignored=true#fragment"),
            [
                "http://alpha.example:18443/base/.well-known/agent-card.json",
                "http://alpha.example:18443/base/agent-card.json",
            ],
        )

    def test_fetch_base_url_uses_canonical_card_path(self) -> None:
        calls: list[str] = []

        def fake_request(method: str, url: str, **kwargs):
            calls.append(url)
            return card()

        with patch("agentcom_client.request_json", side_effect=fake_request):
            self.assertEqual(fetch_agent_card("http://alpha.example:18443")["name"], "Research Agent")

        self.assertEqual(calls, ["http://alpha.example:18443/.well-known/agent-card.json"])

    def test_fetch_base_url_falls_back_to_legacy_only_on_canonical_404(self) -> None:
        calls: list[str] = []

        def fake_request(method: str, url: str, **kwargs):
            calls.append(url)
            if url.endswith("/.well-known/agent-card.json"):
                raise http_error(url, 404)
            return card(name="Beta", agent_id="agent-beta", skill_id="skill.beta", endpoint="http://beta.example:18443")

        with patch("agentcom_client.request_json", side_effect=fake_request):
            discovered = fetch_agent_card("http://beta.example:18443")

        self.assertEqual(discovered["name"], "Beta")
        self.assertEqual(
            calls,
            [
                "http://beta.example:18443/.well-known/agent-card.json",
                "http://beta.example:18443/agent-card.json",
            ],
        )

    def test_fetch_explicit_card_urls_do_not_double_append(self) -> None:
        for url in [
            "http://alpha.example:18443/.well-known/agent-card.json",
            "http://alpha.example:18443/agent-card.json",
        ]:
            with self.subTest(url=url):
                calls: list[str] = []

                def fake_request(method: str, request_url: str, **kwargs):
                    calls.append(request_url)
                    return card()

                with patch("agentcom_client.request_json", side_effect=fake_request):
                    fetch_agent_card(url)
                self.assertEqual(calls, [url])

    def test_fetch_does_not_hide_auth_or_connection_failures(self) -> None:
        for code in (401, 403):
            with self.subTest(code=code):
                calls: list[str] = []

                def fake_request(method: str, url: str, **kwargs):
                    calls.append(url)
                    raise http_error(url, code)

                with patch("agentcom_client.request_json", side_effect=fake_request), self.assertRaises(urllib.error.HTTPError) as caught:
                    fetch_agent_card("http://alpha.example:18443")
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(calls, ["http://alpha.example:18443/.well-known/agent-card.json"])

        with patch("agentcom_client.request_json", side_effect=urllib.error.URLError("connection refused")):
            with self.assertRaises(urllib.error.URLError):
                fetch_agent_card("http://alpha.example:18443")

    def test_fetch_rejects_unsafe_url_schemes(self) -> None:
        with self.assertRaisesRegex(ValueError, "http or https"):
            fetch_agent_card("file:///tmp/agent-card.json")

    def test_malformed_agent_card_is_rejected(self) -> None:
        with self.assertRaises(ProductError):
            card_to_known_agent({"name": "Broken"})

    def test_card_to_known_agent_and_discover_registry_use_card_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = Path(tmp) / "agents.json"
            args = argparse.Namespace(registry=registry_path, add_card="http://alpha.example:18443/agent-card.json", timeout=1.0)
            with patch("agentcom_product.fetch_agent_card", return_value=card()):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(command_discover(args), 0)

            registry = AgentRegistry(registry_path)
            agents = registry.load()
            self.assertEqual(len(agents), 1)
            self.assertEqual(agents[0].agent_id, "agent-alpha")
            self.assertEqual(agents[0].display_name, "Research Agent")
            self.assertEqual(agents[0].capability, "Searches and summarizes evidence.")
            self.assertEqual(agents[0].endpoint, "http://alpha.example:18443")
            self.assertEqual(agents[0].skill_id, "skill.alpha")
            self.assertIn("Added Agent: Research Agent", output.getvalue())

    def test_legacy_malformed_surrogate_metadata_is_sanitized_without_losing_unicode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = AgentRegistry(Path(tmp) / "agents.json")
            malformed = card(name="مساعد الأبحاث", description="\udcd8\udcd9researcher\nwith\tmetadata")
            agent = card_to_known_agent(malformed)
            registry.upsert(agent)
            saved = json.loads((Path(tmp) / "agents.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["agents"][0]["display_name"], "مساعد الأبحاث")
            self.assertEqual(saved["agents"][0]["capability"], "researcher with metadata")

    def test_private_json_write_is_atomic_on_serialisation_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agents.json"
            write_private_json(path, {"agents": [{"agent_id": "agent-existing"}]})
            before = path.read_text(encoding="utf-8")
            with self.assertRaises(TypeError):
                write_private_json(path, {"agents": [{"bad": object()}]})
            self.assertEqual(path.read_text(encoding="utf-8"), before)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(Path(tmp).glob(".agents.json.tmp-*")), [])

    def test_discover_list_shows_human_name_and_online_from_stored_base_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = AgentRegistry(Path(tmp) / "agents.json")
            registry.upsert(card_to_known_agent(card()))
            calls: list[str] = []

            def fake_request(method: str, url: str, **kwargs):
                calls.append(url)
                if url.endswith("/.well-known/agent-card.json"):
                    raise http_error(url, 404)
                return card()

            with patch("agentcom_client.request_json", side_effect=fake_request):
                rendered = render_agent_list(registry.load(), check_online=True)

            self.assertIn("Research Agent", rendered)
            self.assertIn("Online", rendered)
            self.assertEqual(
                calls,
                [
                    "http://alpha.example:18443/.well-known/agent-card.json",
                    "http://alpha.example:18443/agent-card.json",
                ],
            )


if __name__ == "__main__":
    unittest.main()
