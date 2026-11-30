from __future__ import annotations

import sys

from agentcom_peer.config import load_config
from agentcom_peer.runtime import PeerRuntime
from agentcom_peer.server import serve
from tests.support.tck_scenario_driver import TckScenarioDriver


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print("usage: python -m tests.support.run_tck_peer <config.json>", file=sys.stderr)
        return 2
    config = load_config(args[0])
    runtime = PeerRuntime(
        config,
        a2a_response_adapter=TckScenarioDriver(),
        replay_protection=False,
        persist_messages=False,
    )
    serve(config, runtime=runtime)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
