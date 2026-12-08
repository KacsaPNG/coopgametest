"""Multi-room relay server.

Both players connect **outbound** to this server, so nobody has to configure
port forwarding or expose their own machine. The relay groups connections into
rooms by a short room code and runs one authoritative simulation per room, so a
single relay can host many pairs at the same time.
"""

from __future__ import annotations

import queue
import socket
import threading
import time
from dataclasses import dataclass, field

from shared import protocol as P
from shared.config import DEFAULT_PORT, DT, MAX_PLAYERS
from shared.level import MAP_ROWS
from server.sim import Sim


def log(*args: object) -> None:
    try:
        print("[relay]", *args, flush=True)
    except Exception:
        pass


def normalize_room(value: object) -> str:
    text = str(value or "").strip().upper()
    text = "".join(ch for ch in text if ch.isalnum() or ch in "-_")
    return text[:12]


def sanitize_name(value: object) -> str:
    text = str(value or "").strip()
    text = "".join(ch for ch in text if ch.isprintable())[:16]
    return text or "Player"


class ClientConn:
    def __init__(self, conn_id: int, sock: socket.socket, addr: tuple) -> None:
        self.conn_id = conn_id
        self.sock = sock
        self.addr = addr
        self.name = "Player"
        self.room_code: str | None = None
        self.player_id: int | None = None
        self.send_lock = threading.Lock()
        self.alive = True

    def send(self, message: dict) -> None:
        if not self.alive:
            return
        try:
            data = P.encode(message)
            with self.send_lock:
                self.sock.sendall(data)
        except OSError:
            self.alive = False

    def close(self) -> None:
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


@dataclass
class Room:
    code: str
    sim: Sim = field(default_factory=Sim)
    clients: dict[int, ClientConn] = field(default_factory=dict)
    last_phase: str = "lobby"

    def add(self, client: ClientConn, name: str) -> int | None:
        free_id = next((i for i in range(1, MAX_PLAYERS + 1) if i not in self.clients), None)
        if free_id is None:
            return None
        self.clients[free_id] = client
        self.sim.add_player(free_id, name)
        return free_id

    def remove(self, player_id: int) -> None:
        self.clients.pop(player_id, None)
        self.sim.remove_player(player_id)

    def broadcast(self, message: dict) -> None:
        for client in list(self.clients.values()):
            client.send(message)

    def empty(self) -> bool:
        return not self.clients


class RelayServer:
    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = DEFAULT_PORT,
        max_rooms: int = 128,
    ) -> None:
        self.host = host
        self.port = port
        self.max_rooms = max_rooms

        self.clients: dict[int, ClientConn] = {}
        self.clients_lock = threading.Lock()
        self.world_lock = threading.RLock()
        self.rooms: dict[str, Room] = {}
        self.inbox: queue.Queue[tuple[int, dict]] = queue.Queue()
        self.running = False
        self._sock: socket.socket | None = None
        self._next_conn_id = 1

    # -------------------------------------------------------------- lifecycle
    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self.host, self.port))
            sock.listen(64)
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.2)
        self._sock = sock
        self.port = sock.getsockname()[1]
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        threading.Thread(target=self._tick_loop, daemon=True).start()
        log(f"listening on {self.host}:{self.port}")

    def stop(self) -> None:
        self.running = False
        try:
            if self._sock is not None:
                self._sock.close()
        except OSError:
            pass
        with self.clients_lock:
            clients = list(self.clients.values())
            self.clients.clear()
        for client in clients:
            client.close()

    # ------------------------------------------------------------------ accept
    def _accept_loop(self) -> None:
        while self.running and self._sock is not None:
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

            with self.clients_lock:
                conn_id = self._next_conn_id
                self._next_conn_id += 1
                client = ClientConn(conn_id, conn, addr)
                self.clients[conn_id] = client

            client.send({"type": P.WELCOME, "protocol": P.PROTOCOL_VERSION})
            threading.Thread(target=self._reader_loop, args=(client,), daemon=True).start()

    def _reader_loop(self, client: ClientConn) -> None:
        buffer = b""
        try:
            while self.running and client.alive:
                data = client.sock.recv(4096)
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
                    self.inbox.put((client.conn_id, message))
        except OSError:
            pass
        finally:
            self.inbox.put((client.conn_id, {"type": P.DISCONNECT}))

    # -------------------------------------------------------------------- tick
    def _tick_loop(self) -> None:
        last = time.perf_counter()
        accumulator = 0.0
        while self.running:
            now = time.perf_counter()
            accumulator += now - last
            last = now

            while True:
                try:
                    conn_id, message = self.inbox.get_nowait()
                except queue.Empty:
                    break
                self._handle_message(conn_id, message)

            stepped = False
            steps = 0
            while accumulator >= DT and steps < 6:
                for room in list(self.rooms.values()):
                    with self.world_lock:
                        events = room.sim.step(DT)
                        phase = room.sim.phase
                        snapshot = room.sim.snapshot()
                    for event in events:
                        room.broadcast({"type": P.EVENT, **event})
                    if phase in ("won", "lost") and room.last_phase not in ("won", "lost"):
                        room.broadcast({"type": P.GAME_OVER, "result": phase})
                    room.last_phase = phase
                    room.broadcast({"type": P.STATE, **snapshot})
                accumulator -= DT
                steps += 1
                stepped = True

            if accumulator > DT * 6:
                accumulator = DT * 6
            if not stepped:
                time.sleep(0.002)

    # ----------------------------------------------------------------- messages
    def _handle_message(self, conn_id: int, message: dict) -> None:
        mtype = message.get("type")

        if mtype == P.DISCONNECT:
            self._disconnect(conn_id)
            return

        with self.clients_lock:
            client = self.clients.get(conn_id)
        if client is None:
            return

        if mtype == P.JOIN:
            self._join(client, message)
            return

        room = self._room_of(client)
        if room is None:
            return

        if mtype == P.INPUT:
            try:
                dx = float(message.get("dx", 0.0))
                dy = float(message.get("dy", 0.0))
            except (TypeError, ValueError):
                return
            if client.player_id is not None:
                with self.world_lock:
                    room.sim.set_input(client.player_id, dx, dy)
            return

        if mtype == P.START:
            with self.world_lock:
                started = room.sim.start()
                phase = room.sim.phase
            if started:
                room.last_phase = phase
                room.broadcast({"type": P.START, "rows": MAP_ROWS})
                log(f"room {room.code} started")

    def _join(self, client: ClientConn, message: dict) -> None:
        if client.room_code is not None:
            client.send({"type": P.ERROR, "message": "You already joined a room."})
            return

        room_code = normalize_room(message.get("room"))
        name = sanitize_name(message.get("name"))
        if not room_code:
            client.send({"type": P.ERROR, "message": "Enter a room code (letters/numbers)."})
            return

        room = self.rooms.get(room_code)
        if room is None:
            if len(self.rooms) >= self.max_rooms:
                client.send({"type": P.ERROR, "message": "Relay is full. Try again soon."})
                return
            room = Room(room_code)
            self.rooms[room_code] = room

        client.name = name
        with self.world_lock:
            player_id = room.add(client, name)
        if player_id is None:
            if room.empty():
                self.rooms.pop(room_code, None)
            client.send(
                {"type": P.ERROR, "message": f"Room '{room_code}' is full (2 players)."}
            )
            return

        client.room_code = room_code
        client.player_id = player_id
        client.send(
            {
                "type": P.JOINED,
                "player_id": player_id,
                "room": room_code,
                "rows": MAP_ROWS,
            }
        )
        log(f"{name} joined room {room_code} as P{player_id} from {client.addr[0]}")

    def _room_of(self, client: ClientConn) -> Room | None:
        if client.room_code is None:
            return None
        return self.rooms.get(client.room_code)

    def _disconnect(self, conn_id: int) -> None:
        with self.clients_lock:
            client = self.clients.pop(conn_id, None)
        if client is None:
            return
        client.close()

        room = self._room_of(client)
        if room is not None and client.player_id is not None:
            with self.world_lock:
                room.remove(client.player_id)
            log(f"P{client.player_id} left room {room.code}")
            if room.empty():
                self.rooms.pop(room.code, None)
                log(f"room {room.code} closed")


# Backwards-friendly alias for anything that just wants "a server".
GameServer = RelayServer
