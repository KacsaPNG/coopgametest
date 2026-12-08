"""Authoritative game simulation.

This module has no networking or graphics code. The server runs it, and the
tests exercise it directly, which makes the rules easy to verify.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from shared.config import GAME_TIME, PLAYER_HALF, PLAYER_SPEED, TILE
from shared.level import MAP_ROWS, Level, parse_level, tile_center


@dataclass
class PlayerState:
    id: int
    name: str
    x: float
    y: float
    connected: bool = True
    input_x: float = 0.0
    input_y: float = 0.0

    def tile(self) -> tuple[int, int]:
        return int(self.x // TILE), int(self.y // TILE)


@dataclass
class Sim:
    level: Level = field(default_factory=lambda: parse_level(MAP_ROWS))

    players: dict[int, PlayerState] = field(default_factory=dict)
    keys: list[tuple[int, int]] = field(default_factory=list)
    keys_total: int = 0
    gate_open: bool = False
    plates_pressed: set[int] = field(default_factory=set)
    phase: str = "lobby"  # lobby | playing | won | lost
    time_left: float = GAME_TIME
    tick: int = 0
    events: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.keys_total = len(self.level.keys)
        self.reset_to_lobby()

    # ------------------------------------------------------------------ setup
    def reset_to_lobby(self) -> None:
        self.phase = "lobby"
        self.keys = list(self.level.keys)
        self.keys_total = len(self.level.keys)
        self.gate_open = False
        self.plates_pressed = set()
        self.time_left = GAME_TIME
        self.tick = 0
        for player in self.players.values():
            spawn = self.level.spawns.get(player.id)
            if spawn is not None:
                player.x, player.y = spawn
            player.input_x = 0.0
            player.input_y = 0.0

    def add_player(self, player_id: int, name: str) -> bool:
        if player_id not in (1, 2) or player_id in self.players:
            return False
        spawn = self.level.spawns[player_id]
        self.players[player_id] = PlayerState(player_id, name, spawn[0], spawn[1])
        return True

    def remove_player(self, player_id: int) -> None:
        player = self.players.pop(player_id, None)
        if player is None:
            return
        self.events.append({"name": "partner_left", "player_id": player_id})
        if self.phase != "lobby":
            self.reset_to_lobby()
            self.events.append({"name": "aborted"})

    def start(self) -> bool:
        if self.phase in ("playing",):
            return False
        if self.connected_count() < 2:
            return False
        self.reset_game()
        return True

    def reset_game(self) -> None:
        self.keys = list(self.level.keys)
        self.keys_total = len(self.level.keys)
        self.gate_open = False
        self.plates_pressed = set()
        self.time_left = GAME_TIME
        self.tick = 0
        for player in self.players.values():
            spawn = self.level.spawns.get(player.id)
            if spawn is not None:
                player.x, player.y = spawn
            player.input_x = 0.0
            player.input_y = 0.0
        self.phase = "playing"

    # ----------------------------------------------------------------- inputs
    def set_input(self, player_id: int, dx: float, dy: float) -> None:
        player = self.players.get(player_id)
        if player is None:
            return
        player.input_x = max(-1.0, min(1.0, float(dx)))
        player.input_y = max(-1.0, min(1.0, float(dy)))

    def connected_count(self) -> int:
        return sum(1 for p in self.players.values() if p.connected)

    # ------------------------------------------------------------------- step
    def step(self, dt: float) -> list[dict]:
        if self.phase == "playing":
            self.tick += 1
            for player in self.players.values():
                self._move_player(player, dt)
            self._collect_keys()
            self._check_plates()
            self.time_left = max(0.0, self.time_left - dt)
            self._check_end()
        # Return (and clear) every event queued since the last step, including
        # events queued by lobby actions such as a player disconnecting.
        events = self.events
        self.events = []
        return events

    def _move_player(self, player: PlayerState, dt: float) -> None:
        dx, dy = player.input_x, player.input_y
        length = (dx * dx + dy * dy) ** 0.5
        if length == 0:
            return
        dx /= length
        dy /= length
        distance = PLAYER_SPEED * dt

        next_x = player.x + dx * distance
        if not self._collides(next_x, player.y):
            player.x = next_x
        next_y = player.y + dy * distance
        if not self._collides(player.x, next_y):
            player.y = next_y

    def _blocked(self, tx: int, ty: int) -> bool:
        if not (0 <= tx < self.level.width and 0 <= ty < self.level.height):
            return True
        if (tx, ty) in self.level.walls:
            return True
        if (tx, ty) in self.level.gate and not self.gate_open:
            return True
        return False

    def _collides(self, x: float, y: float) -> bool:
        left = x - PLAYER_HALF
        right = x + PLAYER_HALF - 1e-6
        top = y - PLAYER_HALF
        bottom = y + PLAYER_HALF - 1e-6
        tx0, tx1 = int(left // TILE), int(right // TILE)
        ty0, ty1 = int(top // TILE), int(bottom // TILE)
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                if self._blocked(tx, ty):
                    return True
        return False

    def _collect_keys(self) -> None:
        if not self.keys:
            return
        remaining: list[tuple[int, int]] = []
        for key in self.keys:
            cx, cy = tile_center(*key)
            picked = False
            for player in self.players.values():
                if (player.x - cx) ** 2 + (player.y - cy) ** 2 <= (TILE * 0.6) ** 2:
                    picked = True
                    self.events.append(
                        {"name": "pickup", "player_id": player.id, "tile": [key[0], key[1]]}
                    )
                    break
            if not picked:
                remaining.append(key)
        self.keys = remaining

    def _check_plates(self) -> None:
        if self.gate_open:
            self.plates_pressed = set(range(len(self.level.plates)))
            return
        pressed: set[int] = set()
        for index, plate in enumerate(self.level.plates):
            for player in self.players.values():
                if player.tile() == plate:
                    pressed.add(index)
                    break
        self.plates_pressed = pressed
        if len(self.level.plates) > 0 and len(pressed) == len(self.level.plates):
            self.gate_open = True
            self.events.append({"name": "gate_open"})

    def _check_end(self) -> None:
        connected = [p for p in self.players.values() if p.connected]
        if self.time_left <= 0.0:
            self.phase = "lost"
            self.events.append({"name": "lost"})
            return
        if (
            self.keys_collected == self.keys_total
            and len(connected) >= 2
            and all(p.tile() in self.level.exit_tiles for p in connected)
        ):
            self.phase = "won"
            self.events.append({"name": "won"})

    # --------------------------------------------------------------- snapshot
    @property
    def keys_collected(self) -> int:
        return self.keys_total - len(self.keys)

    def snapshot(self) -> dict:
        return {
            "phase": self.phase,
            "time_left": round(self.time_left, 2),
            "players": [
                {
                    "id": p.id,
                    "name": p.name,
                    "x": round(p.x, 2),
                    "y": round(p.y, 2),
                    "connected": p.connected,
                }
                for p in sorted(self.players.values(), key=lambda p: p.id)
            ],
            "keys": [[tx, ty] for tx, ty in self.keys],
            "keys_total": self.keys_total,
            "keys_collected": self.keys_collected,
            "gate_open": self.gate_open,
            "plates_pressed": sorted(self.plates_pressed),
        }
