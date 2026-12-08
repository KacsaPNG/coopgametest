"""End-to-end networking test: boot a server, connect two real sockets."""

from __future__ import annotations

import socket
import time

from server.net import GameServer
from shared import protocol as P


class FakeClient:
    def __init__(self, port: int) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.sock.settimeout(0.5)
        self.buffer = b""

    def send(self, message: dict) -> None:
        self.sock.sendall(P.encode(message))

    def read(self) -> dict | None:
        try:
            data = self.sock.recv(65536)
        except socket.timeout:
            return None
        if not data:
            raise ConnectionError("server closed the connection")
        self.buffer += data
        if b"\n" not in self.buffer:
            return None
        line, self.buffer = self.buffer.split(b"\n", 1)
        return P.decode(line)

    def wait_for(self, predicate, timeout: float = 4.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            message = self.read()
            if message is not None and predicate(message):
                return message
        raise AssertionError("timed out waiting for a matching message")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def test_two_clients_can_connect_start_and_move():
    server = GameServer(host="127.0.0.1", port=0)
    server.start()
    clients: list[FakeClient] = []
    try:
        first = FakeClient(server.port)
        clients.append(first)
        welcome1 = first.wait_for(lambda m: m["type"] == P.WELCOME)
        assert welcome1["player_id"] == 1
        assert welcome1["rows"]

        second = FakeClient(server.port)
        clients.append(second)
        welcome2 = second.wait_for(lambda m: m["type"] == P.WELCOME)
        assert welcome2["player_id"] == 2

        first.send({"type": P.HELLO, "name": "Alpha"})
        second.send({"type": P.HELLO, "name": "Beta"})

        lobby = first.wait_for(
            lambda m: m["type"] == P.STATE
            and {p["name"] for p in m.get("players", [])} == {"Alpha", "Beta"}
        )
        names = {p["name"] for p in lobby["players"]}
        assert "Alpha" in names and "Beta" in names

        first.send({"type": P.START})
        second.wait_for(lambda m: m["type"] == P.START)
        playing = first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
        start_x = next(p["x"] for p in playing["players"] if p["id"] == 1)

        first.send({"type": P.INPUT, "dx": 1, "dy": 0})
        moved = first.wait_for(
            lambda m: m["type"] == P.STATE
            and m["phase"] == "playing"
            and next(p["x"] for p in m["players"] if p["id"] == 1) > start_x + 5
        )
        end_x = next(p["x"] for p in moved["players"] if p["id"] == 1)
        assert end_x > start_x

        # Player 2 should be receiving the same kind of snapshots.
        second.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_third_client_is_rejected():
    server = GameServer(host="127.0.0.1", port=0)
    server.start()
    clients: list[FakeClient] = []
    try:
        for _ in range(2):
            client = FakeClient(server.port)
            clients.append(client)
            client.wait_for(lambda m: m["type"] == P.WELCOME)
        third = FakeClient(server.port)
        clients.append(third)
        rejected = third.wait_for(lambda m: m["type"] == P.ERROR)
        assert "full" in rejected["message"].lower()
    finally:
        for client in clients:
            client.close()
        server.stop()


def _start_two_player_game(server: GameServer) -> tuple[FakeClient, FakeClient]:
    first = FakeClient(server.port)
    first.wait_for(lambda m: m["type"] == P.WELCOME)
    second = FakeClient(server.port)
    second.wait_for(lambda m: m["type"] == P.WELCOME)
    first.send({"type": P.HELLO, "name": "Alpha"})
    second.send({"type": P.HELLO, "name": "Beta"})
    first.wait_for(lambda m: m["type"] == P.STATE and len(m.get("players", [])) == 2)
    first.send({"type": P.START})
    first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
    return first, second


def test_game_over_is_broadcast_to_both_players():
    from shared.level import tile_center

    server = GameServer(host="127.0.0.1", port=0)
    server.start()
    clients: list[FakeClient] = []
    try:
        first, second = _start_two_player_game(server)
        clients.extend([first, second])
        with server.sim_lock:
            exits = sorted(server.sim.level.exit_tiles)
            server.sim.keys = []
            server.sim.players[1].x, server.sim.players[1].y = tile_center(*exits[0])
            server.sim.players[2].x, server.sim.players[2].y = tile_center(*exits[1])

        result = first.wait_for(lambda m: m["type"] == P.GAME_OVER)
        assert result["result"] == "won"
        second.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "won")
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_disconnect_aborts_run_and_returns_to_lobby():
    server = GameServer(host="127.0.0.1", port=0)
    server.start()
    clients: list[FakeClient] = []
    try:
        first, second = _start_two_player_game(server)
        clients.append(first)
        second.close()

        event = first.wait_for(lambda m: m["type"] == P.EVENT and m["name"] == "partner_left")
        assert event["player_id"] == 2
        first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "lobby")
    finally:
        for client in clients:
            client.close()
        server.stop()

