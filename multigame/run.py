"""Vault Escape launcher.

Usage:
    python run.py                         # open the in-game menu
    python run.py --relay                 # run a standalone relay server
    python run.py --online ADDRESS        # join a relay (room from prompt)
    python run.py --online ADDRESS --room ABC12
    python run.py --host                  # run a relay locally AND join it (LAN)
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from shared.config import DEFAULT_PORT


def _ensure_console() -> None:
    """Open a console window for relay mode when built as a windowed .exe."""
    if os.name != "nt":
        return
    if sys.stdout is not None and getattr(sys.stdout, "isatty", lambda: False)():
        return
    try:
        import ctypes

        ctypes.windll.kernel32.AllocConsole()
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        sys.stdin = open("CONIN$", "r", encoding="utf-8")
    except Exception:
        pass


def _show_error_dialog(message: str) -> None:
    """Best-effort error dialog, useful for the windowed .exe."""
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, "Vault Escape — error", 0x10)
            return
        except Exception:
            pass
    try:
        print(message, file=sys.stderr)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Vault Escape - 2 player co-op")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--relay",
        action="store_true",
        help="run a headless relay server (players connect to it)",
    )
    group.add_argument("--host", action="store_true", help="host a LAN relay locally")
    group.add_argument(
        "--online",
        metavar="ADDRESS",
        nargs="?",
        const="127.0.0.1",
        help="connect to a relay at host[:port]",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", DEFAULT_PORT)),
        help="relay port (default 5555, or $PORT)",
    )
    parser.add_argument("--room", default="", help="room code")
    parser.add_argument("--name", default=None, help="player name")
    args = parser.parse_args()

    if args.relay:
        _ensure_console()
        from server.net import RelayServer

        server = RelayServer(host="0.0.0.0", port=args.port)
        try:
            server.start()
        except OSError as error:
            raise SystemExit(f"Could not start relay on port {args.port}: {error}")
        print(f"Relay running on port {server.port}. Press Ctrl+C to stop.", flush=True)
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
        return

    mode = None
    address = "127.0.0.1"
    if args.host:
        mode = "host"
    elif args.online is not None:
        mode = "online"
        address = args.online

    from client.app import run_app

    if mode == "online":
        run_app(
            mode="online",
            relay=address,
            port=args.port,
            room=args.room,
            name=args.name,
        )
    elif mode == "host":
        run_app(mode="host", port=args.port, room=args.room, name=args.name)
    else:
        run_app(mode=None, port=args.port, name=args.name)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:  # pragma: no cover - last-resort UI guard
        import traceback

        traceback.print_exc()
        _show_error_dialog(f"{type(error).__name__}: {error}")
        raise SystemExit(1) from error
