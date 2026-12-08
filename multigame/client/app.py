"""Pygame application: menus, lobby, input, networking glue and rendering."""

from __future__ import annotations

import math
import os
import queue
import socket
import threading
import time

import pygame

from client import render
from client.net import NetClient
from shared.config import (
    DEFAULT_PORT,
    FPS,
    INPUT_SEND_INTERVAL,
    INTERP_DELAY,
    WINDOW_H,
    WINDOW_W,
)
from shared.level import MAP_ROWS, Level, parse_level
from server.net import GameServer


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
        pygame.display.set_caption("Vault Escape — 2-player co-op")
        self.screen = pygame.display.set_mode((WINDOW_W, WINDOW_H))
        self.clock = pygame.time.Clock()
        self.fonts = make_fonts()

        self.port = port
        self.name = (name or os.environ.get("USERNAME") or "Player")[:16]
        self.running = True

        self.state = "menu"
        self.menu_index = 0
        self.menu_rects: list[tuple[pygame.Rect, str]] = []
        self.ip_text = "127.0.0.1"
        self.connect_target = ""
        self.connect_started = 0.0
        self.cancel_connect = False
        self.connect_queue: queue.Queue = queue.Queue()

        self.net: NetClient | None = None
        self.server: GameServer | None = None
        self.is_host = False
        self.local_ip = "127.0.0.1"
        self.level: Level = parse_level(MAP_ROWS)

        self.result: str | None = None
        self.error_message = ""
        self.toasts: list[list] = []
        self.last_input = (99, 99)
        self.last_input_at = 0.0

    # ------------------------------------------------------------------ setup
    def start_host(self) -> None:
        server = GameServer(host="0.0.0.0", port=self.port)
        try:
            server.start()
        except OSError as error:
            server.stop()
            self.show_error(f"Could not host on port {self.port}.\n{error}")
            return
        self.server = server
        self.port = server.port
        self.is_host = True
        self.local_ip = get_local_ip()
        self.begin_connect("127.0.0.1")

    def begin_connect(self, host: str) -> None:
        self.connect_target = host
        self.cancel_connect = False
        self.state = "connecting"
        self.connect_started = time.perf_counter()
        threading.Thread(target=self._connect_worker, args=(host,), daemon=True).start()

    def _connect_worker(self, host: str) -> None:
        try:
            net = NetClient()
            net.connect(host, self.port, timeout=5.0)
            net.hello(self.name)
            self.connect_queue.put(("ok", net))
        except OSError as error:
            self.connect_queue.put(("err", str(error)))

    def leave_to_menu(self) -> None:
        if self.net is not None:
            self.net.close()
            self.net = None
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.is_host = False
        self.result = None
        self.menu_index = 0
        self.state = "menu"

    def show_error(self, message: str) -> None:
        self.error_message = message
        self.state = "error"

    def toast(self, message: str) -> None:
        self.toasts.append([message, time.perf_counter() + 2.8])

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
                self.activate_menu(("host", "join", "quit")[self.menu_index])
            elif key == pygame.K_ESCAPE:
                self.running = False
            elif key == pygame.K_h:
                self.activate_menu("host")
            elif key == pygame.K_j:
                self.activate_menu("join")
            return

        if self.state == "join":
            if key == pygame.K_ESCAPE:
                self.state = "menu"
            elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                raw = self.ip_text.strip() or "127.0.0.1"
                target = raw
                if raw.count(":") == 1:
                    host_part, port_part = raw.rsplit(":", 1)
                    if port_part.isdigit() and 0 < int(port_part) < 65536:
                        target = host_part or "127.0.0.1"
                        self.port = int(port_part)
                self.begin_connect(target)
            elif key == pygame.K_BACKSPACE:
                self.ip_text = self.ip_text[:-1]
            elif event.unicode and (event.unicode.isprintable()) and len(self.ip_text) < 40:
                if event.unicode not in ("\r", "\n", "\t"):
                    self.ip_text += event.unicode
            return

        if self.state == "connecting":
            if key == pygame.K_ESCAPE:
                self.cancel_connect = True
                if self.server is not None:
                    self.server.stop()
                    self.server = None
                self.is_host = False
                self.state = "menu"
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
        if action == "host":
            self.start_host()
        elif action == "join":
            self.state = "join"
        elif action == "quit":
            self.running = False

    # --------------------------------------------------------------- network
    def poll_network(self, now: float) -> None:
        # Result of a background connect attempt.
        while True:
            try:
                kind, payload = self.connect_queue.get_nowait()
            except queue.Empty:
                break
            if self.cancel_connect:
                if kind == "ok":
                    payload.close()
                continue
            if kind == "ok":
                self.net = payload
                self.connect_started = time.perf_counter()
            else:
                if self.server is not None:
                    self.server.stop()
                    self.server = None
                self.is_host = False
                self.show_error(f"Could not connect to {self.connect_target}:{self.port}\n{payload}")

        net = self.net
        if net is None:
            return

        for message in net.pop_control():
            mtype = message.get("type")
            if mtype == "welcome":
                rows = message.get("rows") or MAP_ROWS
                try:
                    self.level = parse_level(rows)
                except Exception:
                    self.level = parse_level(MAP_ROWS)
                self.state = "lobby"
                self.result = None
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
                self.show_error(message.get("message", "Server error"))
            elif mtype == "__closed__":
                if self.state not in ("menu", "error"):
                    self.error_message = "The connection to the host was closed."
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

        if self.state == "connecting" and now - self.connect_started > 6.0:
            self.show_error("No response from the server (timed out).")

    def update(self, now: float) -> None:
        self.toasts = [t for t in self.toasts if t[1] > now]

        if self.state == "playing" and self.net is not None:
            self.send_controls(now)
            newest = self.net.newest()
            if newest is not None:
                phase = newest.get("phase")
                if phase in ("won", "lost"):
                    self.result = phase
                    self.state = "result"
                    self.net.send_input(0, 0)
                elif phase == "lobby":
                    self.state = "lobby"
                    self.net.send_input(0, 0)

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
        elif self.state == "join":
            self.draw_join(now)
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
            (cx, 150),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "2-player online co-op  ·  find 3 keycards  ·  escape together",
            render.MUTED,
            (cx, 208),
            center=True,
        )

        options = [
            ("HOST GAME", "host"),
            ("JOIN GAME", "join"),
            ("QUIT", "quit"),
        ]
        self.menu_rects = []
        for index, (label, action) in enumerate(options):
            rect = pygame.Rect(0, 0, 320, 58)
            rect.center = (cx, 300 + index * 74)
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
            (cx, 545),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["small"],
            "Move: WASD / Arrows      Start: Space      Leave: Esc",
            render.MUTED,
            (cx, 580),
            center=True,
        )

    def draw_join(self, now: float) -> None:
        self.draw_background(now)
        cx = WINDOW_W // 2
        render._text(self.screen, self.fonts["title"], "JOIN GAME", render.TEXT, (cx, 160), center=True)
        render._text(
            self.screen,
            self.fonts["normal"],
            "Enter the host's IP address",
            render.MUTED,
            (cx, 240),
            center=True,
        )

        box = pygame.Rect(0, 0, 520, 64)
        box.center = (cx, 320)
        pygame.draw.rect(self.screen, (18, 22, 31), box, border_radius=8)
        pygame.draw.rect(self.screen, (90, 210, 255), box, 2, border_radius=8)
        caret = "|" if int(now * 2) % 2 == 0 else " "
        label = self.fonts["big"].render(self.ip_text + caret, True, render.TEXT)
        self.screen.blit(
            label,
            (box.left + 18, box.centery - label.get_height() // 2),
        )

        render._text(
            self.screen,
            self.fonts["small"],
            "The host's lobby screen shows their IP. Tip: you can type IP:PORT for a custom port.",
            render.MUTED,
            (cx, 380),
            center=True,
        )
        render._text(
            self.screen,
            self.fonts["normal"],
            "Enter to connect    ·    Esc to go back",
            render.MUTED,
            (cx, 470),
            center=True,
        )

    def draw_connecting(self, now: float) -> None:
        self.draw_background(now)
        cx = WINDOW_W // 2
        dots = "." * (1 + int(now * 3) % 3)
        render._text(
            self.screen,
            self.fonts["big"],
            f"Connecting to {self.connect_target}:{self.port}{dots}",
            render.TEXT,
            (cx, WINDOW_H // 2 - 20),
            center=True,
        )
        render._text(
            self.screen, self.fonts["small"], "Esc to cancel", render.MUTED, (cx, WINDOW_H // 2 + 40), center=True
        )

    def draw_lobby(self, now: float) -> None:
        snap = self.net.newest() if self.net else None
        if snap is not None:
            render.draw_world(self.screen, self.level, snap, self.net.player_id if self.net else None, now)
        else:
            self.draw_background(now)

        overlay = pygame.Surface((WINDOW_W, WINDOW_H), pygame.SRCALPHA)
        overlay.fill((6, 8, 12, 175))
        self.screen.blit(overlay, (0, 0))

        cx = WINDOW_W // 2
        players = snap.get("players", []) if snap else []
        count = len(players)

        render._text(self.screen, self.fonts["title"], "VAULT ESCAPE", (140, 225, 255), (cx, 110), center=True)
        status = "READY TO START" if count >= 2 else "WAITING FOR PARTNER"
        status_color = render.EXIT_READY if count >= 2 else render.GATE_BAR
        render._text(self.screen, self.fonts["big"], status, status_color, (cx, 185), center=True)

        # Player cards
        for index in range(2):
            rect = pygame.Rect(0, 0, 300, 84)
            rect.center = (cx - 165 + index * 330, 285)
            pygame.draw.rect(self.screen, (18, 22, 31), rect, border_radius=10)
            pid = index + 1
            present = next((p for p in players if p["id"] == pid), None)
            color = render.PLAYER_COLORS[pid]
            pygame.draw.rect(self.screen, color if present else (50, 56, 72), rect, 2, border_radius=10)
            pygame.draw.circle(self.screen, color if present else (50, 56, 72), (rect.left + 40, rect.centery), 16)
            name = present["name"] if present else "waiting..."
            render._text(self.screen, self.fonts["normal"], f"P{pid}", render.TEXT, (rect.left + 70, rect.top + 14))
            render._text(
                self.screen,
                self.fonts["small"],
                name[:18],
                render.MUTED,
                (rect.left + 70, rect.top + 46),
            )

        if self.is_host:
            render._text(
                self.screen,
                self.fonts["normal"],
                f"Your IP: {self.local_ip}    Port: {self.port}",
                (140, 225, 255),
                (cx, 370),
                center=True,
            )
            render._text(
                self.screen,
                self.fonts["small"],
                "Tell your partner this IP, then they choose JOIN GAME.",
                render.MUTED,
                (cx, 405),
                center=True,
            )
        else:
            render._text(
                self.screen,
                self.fonts["small"],
                f"Connected to {self.connect_target}:{self.port}",
                render.MUTED,
                (cx, 380),
                center=True,
            )

        if count >= 2:
            render._text(
                self.screen,
                self.fonts["normal"],
                "Press SPACE to start the run",
                render.TEXT,
                (cx, 475),
                center=True,
            )
        else:
            render._text(
                self.screen,
                self.fonts["small"],
                "Player 2 joins from the main menu → JOIN GAME",
                render.MUTED,
                (cx, 475),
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
        render._text(self.screen, self.fonts["title"], title, render.DANGER, (cx, WINDOW_H // 2 - 80), center=True)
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


def run_app(mode: str | None = None, host: str = "127.0.0.1", port: int = DEFAULT_PORT, name: str | None = None) -> None:
    app = App(port=port, name=name)
    if mode == "host":
        app.start_host()
    elif mode == "join":
        app.begin_connect(host or "127.0.0.1")

    try:
        app.run()
    except KeyboardInterrupt:
        app.leave_to_menu()
        pygame.quit()


if __name__ == "__main__":
    run_app()
