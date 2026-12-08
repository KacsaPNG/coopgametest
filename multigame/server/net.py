"""Host-authoritative TCP server.

The host's game process runs this in the background. All game state lives in
``Sim``; client sockets only deliver input and receive snapshots, so the two
machines can never disagree about the rules.
"""

from __future__ import annotations

import queue
import socket
import threading
import time

from shared import protocol as P
from shared.config import DEFAULT_PORT, DT, MAX_PLAYERS
from shared.level import MAP_ROWS
from server.sim import Sim


def log(*args: object) -> None:
    print("[server]", *args, flush=True)


class ClientConn:
    def __init__(self, client_id: int, sock: socket.socket, addr: tuple) -> None:
        self.id = client_id
        self.sock = sock
        self.addr = addr
        self.name = f"Player {client_id}"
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


class GameServer:
    def __init__(self, host: str = "0.0.0.0", port: int = DEFAULT_PORT) -> None:
        self.host = host
        self.port = port
        self.sim = Sim()
        self.sim_lock = threading.Lock()
        self.clients: dict[int, ClientConn] = {}
        self.clients_lock = threading.Lock()
        self.inbox: queue.Queue[tuple[int, dict]] = queue.Queue()
        self.running = False
        self._sock: socket.socket | None = None
        self.last_phase = "lobby"

    # -------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(MAX_PLAYERS + 2)
        self._sock.settimeout(0.2)
        self.port = self._sock.getsockname()[1]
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
                free_id = next(
                    (i for i in range(1, MAX_PLAYERS + 1) if i not in self.clients),
                    None,
                )
                if free_id is None:
                    try:
                        conn.sendall(P.encode({"type": P.ERROR, "message": "Server is full"}))
                    finally:
                        conn.close()
                    continue
                client = ClientConn(free_id, conn, addr)
                self.clients[free_id] = client

            with self.sim_lock:
                self.sim.add_player(free_id, client.name)

            log(f"player {free_id} connected from {addr[0]}:{addr[1]}")
            client.send({"type": P.WELCOME, "player_id": free_id, "rows": MAP_ROWS})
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
                    self.inbox.put((client.id, message))
        except OSError:
            pass
        finally:
            self.inbox.put((client.id, {"type": P.DISCONNECT}))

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
                    client_id, message = self.inbox.get_nowait()
                except queue.Empty:
                    break
                self._handle_message(client_id, message)

            stepped = False
            steps = 0
            while accumulator >= DT and steps < 6:
                with self.sim_lock:
                    events = self.sim.step(DT)
                    phase = self.sim.phase
                for event in events:
                    self.broadcast({"type": P.EVENT, **event})
                if phase in ("won", "lost") and self.last_phase not in ("won", "lost"):
                    self.broadcast({"type": P.GAME_OVER, "result": phase})
                self.last_phase = phase
                accumulator -= DT
                steps += 1
                stepped = True

            if accumulator > DT * 6:
                accumulator = DT * 6

            if stepped:
                with self.sim_lock:
                    snapshot = self.sim.snapshot()
                self.broadcast({"type": P.STATE, **snapshot})
            else:
                time.sleep(0.002)

    # ----------------------------------------------------------------- messages
    def _handle_message(self, client_id: int, message: dict) -> None:
        mtype = message.get("type")

        if mtype == P.DISCONNECT:
            with self.clients_lock:
                client = self.clients.pop(client_id, None)
            if client is not None:
                client.close()
            with self.sim_lock:
                self.sim.remove_player(client_id)
            log(f"player {client_id} disconnected")
            return

        if mtype == P.HELLO:
            name = str(message.get("name", ""))[:16].strip() or f"Player {client_id}"
            with self.clients_lock:
                client = self.clients.get(client_id)
                if client is not None:
                    client.name = name
            with self.sim_lock:
                player = self.sim.players.get(client_id)
                if player is not None:
                    player.name = name
            return

        if mtype == P.INPUT:
            try:
                dx = float(message.get("dx", 0.0))
                dy = float(message.get("dy", 0.0))
            except (TypeError, ValueError):
                return
            with self.sim_lock:
                self.sim.set_input(client_id, dx, dy)
            return

        if mtype == P.START:
            with self.sim_lock:
                started = self.sim.start()
                phase = self.sim.phase
            if started:
                self.last_phase = phase
                self.broadcast({"type": P.START, "rows": MAP_ROWS})
                log("game started")
            return

    # ----------------------------------------------------------------- broadcast
    def broadcast(self, message: dict) -> None:
        with self.clients_lock:
            clients = list(self.clients.values())
        for client in clients:
            client.send(message)
