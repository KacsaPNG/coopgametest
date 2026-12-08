"""Vault Escape launcher.

Usage:
    python run.py                # open the in-game menu
    python run.py --host         # host a game, then join it locally
    python run.py --join IP      # join a game at IP
    python run.py --join IP --port 5555
"""

from __future__ import annotations

import argparse

from shared.config import DEFAULT_PORT


def main() -> None:
    parser = argparse.ArgumentParser(description="Vault Escape - 2 player co-op")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--host", action="store_true", help="host a game")
    group.add_argument("--join", metavar="IP", help="join a game at the given IP")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="network port")
    parser.add_argument("--name", default=None, help="player name")
    args = parser.parse_args()

    mode = None
    if args.host:
        mode = "host"
    elif args.join:
        mode = "join"

    from client.app import run_app

    run_app(mode=mode, host=args.join or "127.0.0.1", port=args.port, name=args.name)


if __name__ == "__main__":
    main()
