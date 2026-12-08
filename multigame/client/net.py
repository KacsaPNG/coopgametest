"""Client-side networking.

A background thread reads newline-delimited JSON from the server and files the
messages into thread-safe queues. The render loop samples those snapshots with
a small delay so other players glide smoothly between 30 Hz updates.
"""

from __future__ import annotations

import socket
import threading
import time
from collections import deque

from shared import protocol as P


def _blend(older: dict, newer: dict, alpha: float) -> dict:
    """Interpolate player positions from ``older`` towards ``newer``."""
    by_id = {p["id"]: p for p in older.get("players", [])}
    players = []
    for player in newer.get("players", []):
        copy = dict(player)
        previous = by_id.get(player["id"])
        if previous is not None:
            copy["x"] = previous["x"] + (player["x"] - previous["x"]) * alpha
            copy["y"] = previous["y"] + (player["y"] - previous["y"]) * alpha
        players.append(copy)
    result = dict(newer)
    result["players"] = players
    return result


class NetClient:
    def __init__(self) -> None:
        self.sock: socket.socket | None = None
        self.player_id: int | None = None
        self.level_rows: list[str] | None = None
        self.room: str | None = None
        self.joined = False
        self.running = False
        self.connected = False
        self.error: str | None = None

        self._lock = threading.Lock()
        self._snapshots: deque[tuple[float, dict]] = deque(maxlen=90)
        self._control: deque[dict] = deque()
        self._events: deque[dict] = deque()
        self._thread: threading.Thread | None = None

    # ----------------------------------------------------------------- connect
    def connect(self, host: str, port: int, timeout: float = 5.0) -> None:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(None)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self.sock = sock
        self.running = True
        self.connected = True
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()

    def _reader_loop(self) -> None:
        assert self.sock is not None
        buffer = b""
        try:
            while self.running:
                data = self.sock.recv(8192)
                if not data:
                    break
                buffer += data
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        message = P.decode(line)
                    except (ValueError, UnicodeDecodeError):
                        continue
                    self._dispatch(message)
        except OSError:
            pass
        finally:
            self.connected = False
            with self._lock:
                self._control.append({"type": "__closed__"})

    def _dispatch(self, message: dict) -> None:
        mtype = message.get("type")
        now = time.perf_counter()
        with self._lock:
            if mtype == P.WELCOME:
                self._control.append(message)
            elif mtype == P.JOINED:
                self.player_id = message.get("player_id")
                self.level_rows = message.get("rows")
                self.room = message.get("room")
                self.joined = True
                self._control.append(message)
            elif mtype == P.STATE:
                self._snapshots.append((now, message))
            elif mtype == P.START:
                self._snapshots.clear()
                self._control.append(message)
            elif mtype == P.EVENT:
                self._events.append(message)
            elif mtype == P.GAME_OVER:
                self._control.append(message)
            elif mtype == P.ERROR:
                self.error = message.get("message", "Unknown error")
                self._control.append(message)

    # -------------------------------------------------------------------- send
    def send(self, message: dict) -> None:
        if self.sock is None or not self.running:
            return
        try:
            self.sock.sendall(P.encode(message))
        except OSError:
            self.connected = False

    def hello(self, name: str) -> None:
        self.send({"type": P.HELLO, "name": name})

    def join(self, room: str, name: str) -> None:
        self.send({"type": P.JOIN, "room": room, "name": name})

    def send_input(self, dx: float, dy: float) -> None:
        self.send({"type": P.INPUT, "dx": dx, "dy": dy})

    def request_start(self) -> None:
        self.send({"type": P.START})

    def close(self) -> None:
        self.running = False
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    # ------------------------------------------------------------------ queues
    def pop_control(self) -> list[dict]:
        with self._lock:
            items = list(self._control)
            self._control.clear()
            return items

    def pop_events(self) -> list[dict]:
        with self._lock:
            items = list(self._events)
            self._events.clear()
            return items

    def newest(self) -> dict | None:
        with self._lock:
            return self._snapshots[-1][1] if self._snapshots else None

    def sample(self, render_time: float | None = None) -> dict | None:
        """Return a snapshot interpolated for ``render_time`` (perf_counter)."""
        if render_time is None:
            render_time = time.perf_counter()
        with self._lock:
            snapshots = list(self._snapshots)
        if not snapshots:
            return None
        newest = snapshots[-1][1]
        if render_time <= snapshots[0][0]:
            return snapshots[0][1]
        if render_time >= snapshots[-1][0]:
            return newest
        for index in range(len(snapshots) - 1):
            t0, older = snapshots[index]
            t1, newer = snapshots[index + 1]
            if t0 <= render_time <= t1:
                alpha = (render_time - t0) / (t1 - t0) if t1 > t0 else 1.0
                return _blend(older, newer, alpha)
        return newest
