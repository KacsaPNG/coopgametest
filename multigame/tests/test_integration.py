"""End-to-end relay tests: real sockets, real rooms, real simulation."""

from __future__ import annotations

import socket
import time

from server.net import RelayServer
from shared import protocol as P
from shared.level import tile_center


class FakeClient:
    def __init__(self, port: int) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.sock.settimeout(0.5)
        self.buffer = b""
        self.welcome = self.wait_for(lambda m: m["type"] == P.WELCOME)
        self.player_id: int | None = None
        self.room: str | None = None

    def send(self, message: dict) -> None:
        self.sock.sendall(P.encode(message))

    def read(self) -> dict | None:
        while b"\n" not in self.buffer:
            try:
                data = self.sock.recv(65536)
            except socket.timeout:
                return None
            if not data:
                raise ConnectionError("server closed the connection")
            self.buffer += data
        line, self.buffer = self.buffer.split(b"\n", 1)
        return P.decode(line)

    def wait_for(self, predicate, timeout: float = 4.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            message = self.read()
            if message is not None and predicate(message):
                return message
        raise AssertionError("timed out waiting for a matching message")

    def join(self, room: str, name: str) -> dict:
        self.send({"type": P.JOIN, "room": room, "name": name})
        joined = self.wait_for(
            lambda m: m["type"] in (P.JOINED, P.ERROR)
        )
        if joined["type"] == P.ERROR:
            raise AssertionError(f"join failed: {joined['message']}")
        self.player_id = joined["player_id"]
        self.room = joined["room"]
        return joined

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def start_server() -> RelayServer:
    server = RelayServer(host="127.0.0.1", port=0)
    server.start()
    return server


def start_two_player_room(server: RelayServer, room: str = "TEST") -> tuple[FakeClient, FakeClient]:
    first = FakeClient(server.port)
    first.join(room, "Alpha")
    second = FakeClient(server.port)
    second.join(room, "Beta")
    first.wait_for(
        lambda m: m["type"] == P.STATE
        and {p["name"] for p in m.get("players", [])} == {"Alpha", "Beta"}
    )
    first.send({"type": P.START})
    first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
    return first, second


def test_two_clients_join_a_room_start_and_move():
    server = start_server()
    clients: list[FakeClient] = []
    try:
        first, second = start_two_player_room(server)
        clients.extend([first, second])
        assert first.player_id == 1
        assert second.player_id == 2
        assert first.room == "TEST"

        playing = first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
        start_x = next(p["x"] for p in playing["players"] if p["id"] == 1)

        first.send({"type": P.INPUT, "dx": 1, "dy": 0})
        moved = first.wait_for(
            lambda m: m["type"] == P.STATE
            and m["phase"] == "playing"
            and next(p["x"] for p in m["players"] if p["id"] == 1) > start_x + 5
        )
        assert next(p["x"] for p in moved["players"] if p["id"] == 1) > start_x
        second.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_third_player_is_rejected_from_a_full_room():
    server = start_server()
    clients: list[FakeClient] = []
    try:
        first = FakeClient(server.port)
        first.join("FULL", "Alpha")
        second = FakeClient(server.port)
        second.join("FULL", "Beta")
        clients.extend([first, second])

        third = FakeClient(server.port)
        clients.append(third)
        third.send({"type": P.JOIN, "room": "FULL", "name": "Gamma"})
        error = third.wait_for(lambda m: m["type"] == P.ERROR)
        assert "full" in error["message"].lower()

        # The same relay still accepts the player in a different room.
        third.join("OTHER", "Gamma")
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_rooms_are_isolated():
    server = start_server()
    clients: list[FakeClient] = []
    try:
        a1 = FakeClient(server.port)
        a1.join("ROOMA", "A1")
        a2 = FakeClient(server.port)
        a2.join("ROOMA", "A2")
        b1 = FakeClient(server.port)
        b1.join("ROOMB", "B1")
        b2 = FakeClient(server.port)
        b2.join("ROOMB", "B2")
        clients.extend([a1, a2, b1, b2])

        a1.wait_for(lambda m: m["type"] == P.STATE and len(m.get("players", [])) == 2)
        a1.send({"type": P.START})
        a1.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")

        # Room B must still be in its lobby.
        lobby_b = b1.wait_for(
            lambda m: m["type"] == P.STATE and len(m.get("players", [])) == 2
        )
        assert lobby_b["phase"] == "lobby"

        # Moving player 1 in room A must not move player 1 in room B.
        spawn_b_x = next(p["x"] for p in lobby_b["players"] if p["id"] == 1)
        a1.send({"type": P.INPUT, "dx": 1, "dy": 0})
        a1.wait_for(
            lambda m: m["type"] == P.STATE
            and m["phase"] == "playing"
            and next(p["x"] for p in m["players"] if p["id"] == 1) > spawn_b_x + 5
        )
        check = b1.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "lobby")
        assert next(p["x"] for p in check["players"] if p["id"] == 1) == spawn_b_x
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_game_over_is_broadcast_to_both_players():
    server = start_server()
    clients: list[FakeClient] = []
    try:
        first, second = start_two_player_room(server, "WINNER")
        clients.extend([first, second])
        with server.world_lock:
            room = server.rooms["WINNER"]
            exits = sorted(room.sim.level.exit_tiles)
            room.sim.keys = []
            room.sim.players[1].x, room.sim.players[1].y = tile_center(*exits[0])
            room.sim.players[2].x, room.sim.players[2].y = tile_center(*exits[1])

        result = first.wait_for(lambda m: m["type"] == P.GAME_OVER)
        assert result["result"] == "won"
        second.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "won")
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_disconnect_aborts_run_and_returns_partner_to_lobby():
    server = start_server()
    clients: list[FakeClient] = []
    try:
        first, second = start_two_player_room(server, "LEAVE")
        clients.append(first)
        second.close()

        event = first.wait_for(lambda m: m["type"] == P.EVENT and m["name"] == "partner_left")
        assert event["player_id"] == 2
        first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "lobby")
        # Room persists for the remaining player.
        assert "LEAVE" in server.rooms
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_new_player_can_take_the_freed_slot_and_restart():
    server = start_server()
    clients: list[FakeClient] = []
    try:
        first, second = start_two_player_room(server, "RETRY")
        clients.append(first)
        second.close()
        first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "lobby")

        replacement = FakeClient(server.port)
        clients.append(replacement)
        replacement.join("RETRY", "Gamma")
        first.wait_for(
            lambda m: m["type"] == P.STATE
            and {p["name"] for p in m.get("players", [])} == {"Alpha", "Gamma"}
        )

        first.send({"type": P.START})
        first.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
        replacement.wait_for(lambda m: m["type"] == P.STATE and m["phase"] == "playing")
        assert replacement.player_id == 2
    finally:
        for client in clients:
            client.close()
        server.stop()
