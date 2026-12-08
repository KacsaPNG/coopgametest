"""Pygame application: menus, relay lobby, input, networking glue and rendering."""

from __future__ import annotations

import json
import math
import os
import queue
import random
import socket
import threading
import time
from pathlib import Path

import pygame

from client import render
from client.net import NetClient
from shared.config import (
    DEFAULT_PORT,
    DEFAULT_RELAY,
    FPS,
    INPUT_SEND_INTERVAL,
    INTERP_DELAY,
    WINDOW_H,
    WINDOW_W,
)
from shared.level import MAP_ROWS, Level, parse_level
from server.net import RelayServer


# --------------------------------------------------------------------- config
CONFIG_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "VaultEscape"
CONFIG_PATH = CONFIG_DIR / "config.json"


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(data: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def random_room() -> str:
    return "".join(random.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=5))


def normalize_room(value: str) -> str:
    text = "".join(ch for ch in value.strip().upper() if ch.isalnum() or ch in "-_")
    return text[:12]


def parse_relay(value: str, default_port: int) -> tuple[str, int]:
    raw = value.strip() or "127.0.0.1"
    if raw.count(":") == 1:
        host_part, port_part = raw.rsplit(":", 1)
        if port_part.isdigit() and 0 < int(port_part) < 65536:
            return (host_part or "127.0.0.1"), int(port_part)
    return raw, default_port


def get_local_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        return "127.0.0.1"


def make_fonts() -> dict:
    return {
        "title": pygame.font.SysFont("consolas", 62, bold=True),
        "big": pygame.font.SysFont("consolas", 40, bold=True),
        "hud": pygame.font.SysFont("consolas", 30, bold=True),
        "normal": pygame.font.SysFont("consolas", 22, bold=True),
        "small": pygame.font.SysFont("consolas", 17),
    }


class App:
    def __init__(self, port: int = DEFAULT_PORT, name: str | None = None) -> None:
        pygame.init()
        pygame.display.set_caption("Vault Escape — relay co-op")
        self.screen = pygame.display.set_mode((WINDOW_W, WINDOW_H))
        self.clock = pygame.time.Clock()
        self.fonts = make_fonts()

        config = load_config()
        self.port = port
        self.name = (name or os.environ.get("USERNAME") or "Player")[:16]
        self.running = True

        self.state = "menu"
        self.menu_index = 0
        self.menu_rects: list[tuple[pygame.Rect, str]] = []

        self.relay_text = str(
            config.get("relay") or DEFAULT_RELAY or f"127.0.0.1:{port}"
        )
        self.room_text = normalize_room(str(config.get("room") or random_room())) or random_room()
        self.field = 0  # 0 = relay address, 1 = room code
        self.relay_error = ""

        self.connect_target = ""
        self.connect_port = port
        self.connect_room = ""
        self.connect_started = 0.0
        self.cancel_connect = False
        self.connect_gen = 0
        self.connect_queue: queue.Queue = queue.Queue()

        self.net: NetClient | None = None
        self.server: RelayServer | None = None
        self.is_local_relay = False
        self.local_ip = "127.0.0.1"
        self.room_code = ""
        self.level: Level = parse_level(MAP_ROWS)

        self.result: str | None = None
        self.error_message = ""
        self.toasts: list[list] = []
        self.last_input = (99, 99)
        self.last_input_at = 0.0

    # ------------------------------------------------------------------ setup
    def connect_online(self) -> None:
        room = normalize_room(self.room_text)
        if not room:
            self.relay_error = "Enter a room code so you and your partner meet up."
            self.state = "online"
            return
        self.room_text = room
        host, port = parse_relay(self.relay_text, self.port)
        self.relay_text = f"{host}:{port}"
        save_config({"relay": self.relay_text, "room": self.room_text})
        self.begin_connect(host, port, room)

    def start_local_relay(self) -> None:
        room = normalize_room(self.room_text) or random_room()
        self.room_text = room
        server = RelayServer(host="0.0.0.0", port=self.port)
        try:
            server.start()
        except OSError as error:
            server.stop()
            self.show_error(f"Could not host a relay on port {self.port}.\n{error}")
            return
        self.server = server
        self.port = server.port
        self.is_local_relay = True
        self.local_ip = get_local_ip()
        self.relay_text = f"127.0.0.1:{self.port}"
        save_config({"relay": self.relay_text, "room": self.room_text})
        self.begin_connect("127.0.0.1", self.port, room, local=True)

    def begin_connect(self, host: str, port: int, room: str, local: bool = False) -> None:
        self.connect_target = host
        self.connect_port = port
        self.connect_room = room
        self.room_code = room
        self.is_local_relay = local
        self.relay_error = ""
        self.cancel_connect = False
        self.state = "connecting"
        self.connect_started = time.perf_counter()
        self.connect_gen += 1
        generation = self.connect_gen
        threading.Thread(
            target=self._connect_worker, args=(host, port, room, generation), daemon=True
        ).start()

    def _connect_worker(self, host: str, port: int, room: str, generation: int) -> None:
        try:
            net = NetClient()
            net.connect(host, port, timeout=6.0)
            net.join(room, self.name)
            self.connect_queue.put((generation, "ok", net))
        except OSError as error:
            self.connect_queue.put((generation, "err", str(error)))

    def leave_to_menu(self) -> None:
        if self.net is not None:
            self.net.close()
            self.net = None
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.is_local_relay = False
        self.result = None
        self.room_code = ""
        self.menu_index = 0
        self.state = "menu"

    def show_error(self, message: str) -> None:
        self.error_message = message
        self.state = "error"

    def toast(self, message: str) -> None:
        self.toasts.append([message, time.perf_counter() + 2.8])

    def _drop_connection(self) -> None:
        if self.net is not None:
            self.net.close()
            self.net = None
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.is_local_relay = False

    # ------------------------------------------------------------------- loop
    def run(self) -> None:
        while self.running:
            now = time.perf_counter()
            self.handle_events(now)
            self.poll_network(now)
            self.update(now)
            self.draw(now)
            pygame.display.flip()
            self.clock.tick(FPS)
        self.leave_to_menu()
        pygame.quit()

    # ----------------------------------------------------------------- events
    def handle_events(self, now: float) -> None:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
                return
            if event.type == pygame.KEYDOWN:
                self.handle_key(event, now)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if self.state == "menu":
                    for rect, action in self.menu_rects:
                        if rect.collidepoint(event.pos):
                            self.activate_menu(action)
                            break

    def handle_key(self, event: pygame.event.Event, now: float) -> None:
        key = event.key
        if self.state == "menu":
            if key in (pygame.K_UP, pygame.K_w):
                self.menu_index = (self.menu_index - 1) % 3
            elif key in (pygame.K_DOWN, pygame.K_s):
                self.menu_index = (self.menu_index + 1) % 3
            elif key in (pygame.K_RETURN, pygame.K_SPACE, pygame.K_KP_ENTER):
                self.activate_menu(("online", "host", "quit")[self.menu_index])
            elif key == pygame.K_ESCAPE:
                self.running = False
            elif key == pygame.K_o:
                self.activate_menu("online")
            elif key == pygame.K_h:
                self.activate_menu("host")
            return

        if self.state == "online":
            if key == pygame.K_ESCAPE:
                self.state = "menu"
            elif key == pygame.K_TAB:
                self.field = 1 - self.field
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                self.connect_online()
            elif key == pygame.K_r and self.field == 1:
                self.room_text = random_room()
            elif key == pygame.K_BACKSPACE:
                if self.field == 0:
                    self.relay_text = self.relay_text[:-1]
                else:
                    self.room_text = self.room_text[:-1]
            elif event.unicode and event.unicode.isprintable():
                if self.field == 0 and len(self.relay_text) < 64:
                    self.relay_text += event.unicode
                elif self.field == 1 and len(self.room_text) < 12:
                    self.room_text = normalize_room(self.room_text + event.unicode.upper())
            return

        if self.state == "connecting":
            if key == pygame.K_ESCAPE:
                self.cancel_connect = True
                self._drop_connection()
                self.relay_error = "Connection cancelled."
                self.state = "online"
            return

        if self.state == "lobby":
            if key == pygame.K_ESCAPE:
                self.leave_to_menu()
            elif key == pygame.K_SPACE and self.net is not None:
                self.net.request_start()
            return

        if self.state == "playing":
            if key == pygame.K_ESCAPE:
                self.leave_to_menu()
            return

        if self.state == "result":
            if key == pygame.K_ESCAPE:
                self.leave_to_menu()
            elif key == pygame.K_SPACE and self.net is not None:
                self.net.request_start()
            return

        if self.state in ("error", "disconnected"):
            if key == pygame.K_ESCAPE:
                self.leave_to_menu()

    def activate_menu(self, action: str) -> None:
        if action == "online":
            self.relay_error = ""
            self.field = 0
            self.state = "online"
        elif action == "host":
            self.start_local_relay()
        elif action == "quit":
            self.running = False

    # --------------------------------------------------------------- network
    def poll_network(self, now: float) -> None:
        while True:
            try:
                generation, kind, payload = self.connect_queue.get_nowait()
            except queue.Empty:
                break
            if generation != self.connect_gen:
                if kind == "ok":
                    payload.close()
                continue
            if self.cancel_connect:
                if kind == "ok":
                    payload.close()
                continue
            if kind == "ok":
                self.net = payload
                self.connect_started = time.perf_counter()
            else:
                self._drop_connection()
                self.relay_error = (
                    f"Could not reach {self.connect_target}:{self.connect_port}\n{payload}"
                )
                self.state = "online"

        net = self.net
        if net is None:
            return

        for message in net.pop_control():
            mtype = message.get("type")
            if mtype == "joined":
                rows = message.get("rows") or MAP_ROWS
                try:
                    self.level = parse_level(rows)
                except Exception:
                    self.level = parse_level(MAP_ROWS)
                self.room_code = message.get("room") or self.connect_room
                self.relay_error = ""
                self.result = None
                self.state = "lobby"
            elif mtype == "start":
                rows = message.get("rows")
                if rows:
                    try:
                        self.level = parse_level(rows)
                    except Exception:
                        pass
                self.state = "playing"
                self.result = None
                self.last_input = (99, 99)
                self.toast("GO!  Find all keycards.")
            elif mtype == "gameover":
                self.result = message.get("result")
            elif mtype == "error":
                self._drop_connection()
                self.relay_error = message.get("message", "Server error")
                self.state = "online"
            elif mtype == "__closed__":
                if self.state == "connecting":
                    self._drop_connection()
                    self.relay_error = "The relay closed the connection."
                    self.state = "online"
                elif self.state not in ("menu", "online", "error"):
                    self._drop_connection()
                    self.error_message = "The connection to the relay was closed."
                    self.state = "disconnected"

        for event in net.pop_events():
            name = event.get("name")
            if name == "pickup":
                self.toast("Keycard collected!")
            elif name == "gate_open":
                self.toast("Both plates held — the gate is open!")
            elif name == "partner_left":
                self.toast("Your partner disconnected.")
            elif name == "aborted":
                self.toast("Run aborted.")
            elif name == "won":
                self.toast("You escaped!")
            elif name == "lost":
                self.toast("Time ran out.")

        if self.state == "connecting" and now - self.connect_started > 8.0:
            self._drop_connection()
            self.relay_error = "The relay did not answer (timed out)."
            self.state = "online"

    def update(self, now: float) -> None:
        self.toasts = [t for t in self.toasts if t[1] > now]

        net = self.net
        if net is None:
            return

        if self.state == "playing":
            self.send_controls(now)
        elif self.state not in ("lobby", "result"):
            return

        newest = net.newest()
        if newest is None:
            return
        phase = newest.get("phase")

        if phase in ("won", "lost"):
            if self.state != "result":
                self.result = phase
                self.state = "result"
                net.send_input(0, 0)
        elif phase == "playing":
            if self.state != "playing":
                self.result = None
                self.state = "playing"
                self.last_input = (99, 99)
                self.toast("GO!  Find all keycards.")
        elif phase == "lobby":
            if self.state != "lobby":
                self.result = None
                self.state = "lobby"
                net.send_input(0, 0)

    def send_controls(self, now: float) -> None:
        pressed = pygame.key.get_pressed()
        dx = int(
            (pressed[pygame.K_d] or pressed[pygame.K_RIGHT])
            - (pressed[pygame.K_a] or pressed[pygame.K_LEFT])
        )
        dy = int(
            (pressed[pygame.K_s] or pressed[pygame.K_DOWN])
            - (pressed[pygame.K_w] or pressed[pygame.K_UP])
        )
        if (dx, dy) != self.last_input or now - self.last_input_at >= INPUT_SEND_INTERVAL:
            self.last_input = (dx, dy)
            self.last_input_at = now
            if self.net is not None:
                self.net.send_input(dx, dy)

    # ------------------------------------------------------------------ draw
    def draw(self, now: float) -> None:
        if self.state == "menu":
            self.draw_menu(now)
        elif self.state == "online":
            self.draw_online(now)
        elif self.state == "connecting":
            self.draw_connecting(now)
        elif self.state == "lobby":
            self.draw_lobby(now)
        elif self.state == "playing":
            self.draw_game(now)
        elif self.state == "result":
            self.draw_game(now)
            self.draw_result(now)
        elif self.state in ("error", "disconnected"):
            self.draw_message()

        self.draw_toasts(now)

    def draw_background(self, now: float) -> None:
        self.screen.fill(render.BG)
        step = 40
        offset = int((now * 14) % step)
        for x in range(-step, WINDOW_W + step, step):
            pygame.draw.line(
                self.screen, (20, 24, 34), (x + offset, 0), (x + offset, WINDOW_H), 1
            )
        for y in range(0, WINDOW_H, step):
            pygame.draw.line(self.screen, (20, 24, 34), (0, y), (WINDOW_W, y), 1)

    def draw_menu(self, now: float) -> None:
        self.draw_background(now)
        cx = WINDOW_W // 2
        pulse = 0.5 + 0.5 * math.sin(now * 2.0)
        render._text(
            self.screen,
            self.fonts["title"],
            "VAULT ESCAPE",
            (int(120 + 100 * pulse), 235, 255),
            (cx, 138),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "Relay-based 2-player co-op  ·  both players connect out  ·  no port forwarding",
            render.MUTED,
            (cx, 196),
            center=True,
        )

        options = [
            ("PLAY ONLINE", "online"),
            ("HOST LOCAL RELAY", "host"),
            ("QUIT", "quit"),
        ]
        self.menu_rects = []
        for index, (label, action) in enumerate(options):
            rect = pygame.Rect(0, 0, 360, 58)
            rect.center = (cx, 292 + index * 72)
            self.menu_rects.append((rect, action))
            selected = index == self.menu_index
            if selected:
                pygame.draw.rect(self.screen, (30, 62, 82), rect, border_radius=8)
                pygame.draw.rect(self.screen, (90, 210, 255), rect, 2, border_radius=8)
            else:
                pygame.draw.rect(self.screen, (22, 26, 36), rect, border_radius=8)
                pygame.draw.rect(self.screen, (52, 60, 80), rect, 1, border_radius=8)
            render._text(
                self.screen,
                self.fonts["big"],
                label,
                render.TEXT if selected else render.MUTED,
                rect.center,
                center=True,
            )

        render._text(
            self.screen,
            self.fonts["small"],
            "W / S or mouse to choose   ·   Enter to select",
            render.MUTED,
            (cx, 520),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "Online needs a relay host:  VaultEscape.exe --relay --port 5555",
            (110, 150, 175),
            (cx, 560),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "Move: WASD / Arrows   ·   Start: Space   ·   Leave: Esc",
            render.MUTED,
            (cx, 590),
            center=True,
        )

    def draw_field(
        self, rect: pygame.Rect, label: str, value: str, focused: bool, now: float
    ) -> None:
        render._text(
            self.screen, self.fonts["small"], label, render.MUTED, (rect.left, rect.top - 26)
        )
        pygame.draw.rect(self.screen, (18, 22, 31), rect, border_radius=8)
        pygame.draw.rect(
            self.screen,
            (90, 210, 255) if focused else (52, 60, 80),
            rect,
            2,
            border_radius=8,
        )
        caret = "|" if focused and int(now * 2) % 2 == 0 else ""
        image = self.fonts["big"].render(value + caret, True, render.TEXT)
        self.screen.blit(image, (rect.left + 16, rect.centery - image.get_height() // 2))

    def draw_online(self, now: float) -> None:
        self.draw_background(now)
        cx = WINDOW_W // 2
        render._text(
            self.screen, self.fonts["title"], "PLAY ONLINE", render.TEXT, (cx, 88), center=True
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "Both players must enter the same relay address and room code.",
            render.MUTED,
            (cx, 132),
            center=True,
        )

        relay_rect = pygame.Rect(0, 0, 660, 62)
        relay_rect.center = (cx, 218)
        room_rect = pygame.Rect(0, 0, 660, 62)
        room_rect.center = (cx, 324)

        self.draw_field(
            relay_rect,
            "RELAY ADDRESS  (host:port)",
            self.relay_text,
            self.field == 0,
            now,
        )
        self.draw_field(
            room_rect,
            "ROOM CODE  (share this with your partner)",
            self.room_text,
            self.field == 1,
            now,
        )

        render._text(
            self.screen,
            self.fonts["small"],
            "Tab switches fields   ·   R = new random room code   ·   Enter = connect   ·   Esc = back",
            render.MUTED,
            (cx, 388),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "The relay host runs:  VaultEscape.exe --relay --port 5555",
            (110, 150, 175),
            (cx, 420),
            center=True,
        )

        if self.relay_error:
            for index, line in enumerate(self.relay_error.split("\n")):
                render._text(
                    self.screen,
                    self.fonts["normal"],
                    line,
                    render.DANGER,
                    (cx, 465 + index * 30),
                    center=True,
                )

        render._text(
            self.screen,
            self.fonts["small"],
            "Tip: HOST LOCAL RELAY runs a relay + joins it. On a LAN, share that address.",
            render.MUTED,
            (cx, 560),
            center=True,
        )

    def draw_connecting(self, now: float) -> None:
        self.draw_background(now)
        cx = WINDOW_W // 2
        dots = "." * (1 + int(now * 3) % 3)
        render._text(
            self.screen,
            self.fonts["big"],
            f"Connecting to {self.connect_target}:{self.connect_port}{dots}",
            render.TEXT,
            (cx, WINDOW_H // 2 - 40),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["normal"],
            f"Joining room {self.connect_room}",
            (140, 225, 255),
            (cx, WINDOW_H // 2 + 16),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "Esc to cancel",
            render.MUTED,
            (cx, WINDOW_H // 2 + 64),
            center=True,
        )

    def draw_lobby(self, now: float) -> None:
        snap = self.net.newest() if self.net else None
        if snap is not None:
            render.draw_world(
                self.screen, self.level, snap, self.net.player_id if self.net else None, now
            )
        else:
            self.draw_background(now)

        overlay = pygame.Surface((WINDOW_W, WINDOW_H), pygame.SRCALPHA)
        overlay.fill((6, 8, 12, 182))
        self.screen.blit(overlay, (0, 0))

        cx = WINDOW_W // 2
        players = snap.get("players", []) if snap else []
        count = len(players)

        render._text(
            self.screen, self.fonts["title"], "VAULT ESCAPE", (140, 225, 255), (cx, 92), center=True
        )
        status = "READY TO START" if count >= 2 else "WAITING FOR PARTNER"
        status_color = render.EXIT_READY if count >= 2 else render.GATE_BAR
        render._text(self.screen, self.fonts["big"], status, status_color, (cx, 158), center=True)

        for index in range(2):
            rect = pygame.Rect(0, 0, 300, 78)
            rect.center = (cx - 165 + index * 330, 242)
            pygame.draw.rect(self.screen, (18, 22, 31), rect, border_radius=10)
            pid = index + 1
            present = next((p for p in players if p["id"] == pid), None)
            color = render.PLAYER_COLORS[pid]
            pygame.draw.rect(
                self.screen, color if present else (50, 56, 72), rect, 2, border_radius=10
            )
            pygame.draw.circle(
                self.screen,
                color if present else (50, 56, 72),
                (rect.left + 38, rect.centery),
                15,
            )
            name = present["name"] if present else "waiting..."
            render._text(
                self.screen, self.fonts["normal"], f"P{pid}", render.TEXT, (rect.left + 68, rect.top + 12)
            )
            render._text(
                self.screen, self.fonts["small"], name[:18], render.MUTED, (rect.left + 68, rect.top + 43)
            )

        # Relay + room details
        if self.is_local_relay:
            relay_line = f"LAN RELAY  {self.local_ip}:{self.port}"
            hint = "Partner: PLAY ONLINE → that address + this room code."
        else:
            relay_line = f"RELAY  {self.connect_target}:{self.connect_port}"
            hint = "Partner: PLAY ONLINE → same relay + this room code."
        render._text(
            self.screen, self.fonts["small"], relay_line, (140, 225, 255), (cx, 318), center=True
        )
        render._text(
            self.screen,
            self.fonts["big"],
            f"ROOM  {self.room_code}",
            render.KEY,
            (cx, 362),
            center=True,
        )
        render._text(self.screen, self.fonts["small"], hint, render.MUTED, (cx, 404), center=True)

        if count >= 2:
            render._text(
                self.screen,
                self.fonts["normal"],
                "Press SPACE to start the run",
                render.TEXT,
                (cx, 470),
                center=True,
            )
        else:
            render._text(
                self.screen,
                self.fonts["small"],
                "Waiting for player 2 to join this room...",
                render.MUTED,
                (cx, 470),
                center=True,
            )
        render._text(
            self.screen,
            self.fonts["small"],
            "Move: WASD / Arrows   ·   Esc: leave",
            render.MUTED,
            (cx, 545),
            center=True,
        )

    def draw_game(self, now: float) -> None:
        snap = self.net.sample(now - INTERP_DELAY) if self.net else None
        if snap is None and self.net is not None:
            snap = self.net.newest()
        if snap is None:
            snap = {
                "players": [],
                "keys": [],
                "keys_total": 3,
                "keys_collected": 0,
                "time_left": 0,
                "phase": "lobby",
                "gate_open": False,
                "plates_pressed": [],
            }
        my_id = self.net.player_id if self.net else None
        render.draw_world(self.screen, self.level, snap, my_id, now)
        render.draw_hud(self.screen, self.fonts, snap, my_id, self.name)

    def draw_result(self, now: float) -> None:
        won = self.result == "won"
        title = "YOU ESCAPED!" if won else "TIME'S UP"
        subtitle = (
            "Both players reached the vault in time."
            if won
            else "The vault locked down before you made it out."
        )
        detail = "Press SPACE to play again   ·   Esc to leave"
        render.draw_endscreen(self.screen, self.fonts, title, subtitle, detail)

    def draw_message(self) -> None:
        self.draw_background(time.perf_counter())
        cx = WINDOW_W // 2
        title = "DISCONNECTED" if self.state == "disconnected" else "OOPS"
        render._text(
            self.screen, self.fonts["title"], title, render.DANGER, (cx, WINDOW_H // 2 - 80), center=True
        )
        for index, line in enumerate(self.error_message.split("\n")):
            render._text(
                self.screen,
                self.fonts["normal"],
                line,
                render.TEXT,
                (cx, WINDOW_H // 2 - 10 + index * 32),
                center=True,
            )
        render._text(
            self.screen,
            self.fonts["small"],
            "Press Esc to return to the menu",
            render.MUTED,
            (cx, WINDOW_H // 2 + 120),
            center=True,
        )

    def draw_toasts(self, now: float) -> None:
        if not self.toasts:
            return
        for index, (message, _expire) in enumerate(self.toasts[-4:]):
            image = self.fonts["normal"].render(message, True, render.TEXT)
            rect = image.get_rect()
            rect.center = (WINDOW_W // 2, WINDOW_H - 46 - index * 34)
            background = rect.inflate(24, 12)
            surface = pygame.Surface(background.size, pygame.SRCALPHA)
            surface.fill((10, 14, 20, 200))
            self.screen.blit(surface, background.topleft)
            pygame.draw.rect(self.screen, (60, 70, 92), background, 1, border_radius=6)
            self.screen.blit(image, rect)


def run_app(
    mode: str | None = None,
    relay: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    room: str = "",
    name: str | None = None,
) -> None:
    app = App(port=port, name=name)
    if mode == "online":
        if relay:
            app.relay_text = relay
        if room:
            app.room_text = normalize_room(room)
        app.connect_online()
    elif mode == "host":
        if room:
            app.room_text = normalize_room(room)
        app.start_local_relay()

    try:
        app.run()
    except KeyboardInterrupt:
        app.leave_to_menu()
        pygame.quit()


if __name__ == "__main__":
    run_app()
