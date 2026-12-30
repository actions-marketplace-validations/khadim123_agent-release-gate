"""Run both example servers on their default ports for manual CLI use."""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from restaurant_agent import FAULTS, create_agent_server  # noqa: E402
from stub_judge import create_judge_server  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the example restaurant agent and stub judge")
    parser.add_argument("--fault", default="none", choices=FAULTS)
    parser.add_argument("--agent-port", type=int, default=8010)
    parser.add_argument("--judge-port", type=int, default=8020)
    args = parser.parse_args()
    judge = create_judge_server(port=args.judge_port)
    threading.Thread(target=judge.serve_forever, daemon=True).start()
    agent = create_agent_server(port=args.agent_port, fault=args.fault)
    print(f"stub judge: http://127.0.0.1:{args.judge_port}/v1/chat/completions", flush=True)
    print(f"restaurant agent: http://127.0.0.1:{args.agent_port}/invoke (fault={args.fault})", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    try:
        agent.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        agent.server_close()
        judge.shutdown()
        judge.server_close()


if __name__ == "__main__":
    main()
