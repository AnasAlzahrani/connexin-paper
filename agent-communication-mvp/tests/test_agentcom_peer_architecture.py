from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentcom_peer.config import load_config
from agentcom_peer.runtime import PeerRuntime


def write_config(base: Path, node_id: str, agent_id: str, skill_id: str) -> Path:
    secret = base / f"{agent_id}.credential"
    secret.write_text(f"{agent_id}-secret", encoding="utf-8")
    secret.chmod(0o600)
    config = {
        "node_id": node_id,
        "agent_id": agent_id,
        "peer_id": agent_id,
        "display_name": f"{agent_id} display",
        "advertised_url": "http://127.0.0.1:1",
        "supported_a2a_version": "1.0",
        "binding": "HTTP+JSON",
        "skills": [{"id": skill_id, "name": skill_id, "description": f"{skill_id} capability"}],
        "capabilities": {},
        "driver_type": "reference",
        "credential_secret_file": str(secret),
        "persistence_path": str(base / f"{agent_id}.sqlite3"),
    }
    path = base / f"{agent_id}.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


class AgentComPeerArchitectureTests(unittest.TestCase):
    def test_four_arbitrary_agents_use_same_runtime_and_distinct_skills(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            configs = [
                write_config(base, "node-red", "agent-alpha", "skill.alpha"),
                write_config(base, "node-red", "agent-beta", "skill.beta"),
                write_config(base, "node-blue", "agent-gamma", "skill.gamma"),
                write_config(base, "node-green", "agent-delta", "skill.delta"),
            ]
            runtimes = [PeerRuntime(load_config(path)) for path in configs]
            cards = [runtime.card() for runtime in runtimes]
            self.assertEqual({card["skills"][0]["id"] for card in cards}, {"skill.alpha", "skill.beta", "skill.gamma", "skill.delta"})
            self.assertEqual({card["capabilities"]["extensions"][0]["params"]["nodeId"] for card in cards}, {"node-red", "node-blue", "node-green"})

    def test_replacing_agent_config_requires_no_core_code_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            first = PeerRuntime(load_config(write_config(base, "node-a", "agent-original", "skill.one")))
            replacement = PeerRuntime(load_config(write_config(base, "node-a", "agent-replacement", "skill.two")))
            self.assertEqual(first.card()["skills"][0]["id"], "skill.one")
            self.assertEqual(replacement.card()["skills"][0]["id"], "skill.two")
            self.assertEqual(replacement.config.node_id, "node-a")

    def test_routing_data_is_identity_and_capability_based(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            receiver = PeerRuntime(load_config(write_config(base, "node-r", "agent-receiver", "skill.receive")))
            receiver.store.request_connection("agent-receiver", "agent-sender", "http://127.0.0.1:1", "incoming", "conn_dynamic")
            receiver.store.decide_connection("conn_dynamic", approve=True)
            self.assertTrue(receiver.store.approved_connection_exists("agent-receiver", "agent-sender"))
            self.assertEqual(receiver.skill_ids, {"skill.receive"})

    def test_tck_driver_is_not_production_selectable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = write_config(base, "node-a", "agent-a", "skill.a")
            data = json.loads(config_path.read_text(encoding="utf-8"))
            data["driver_type"] = "tck"
            config_path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(config_path)


if __name__ == "__main__":
    unittest.main()
