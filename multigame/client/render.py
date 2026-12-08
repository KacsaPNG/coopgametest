"""All drawing for the world, players and HUD (pure pygame, no game logic)."""

from __future__ import annotations

import math

import pygame

from shared.config import PLAYER_HALF, TILE, WINDOW_H, WINDOW_W
from shared.level import Level

# Palette
BG = (12, 14, 20)
FLOOR_A = (30, 34, 46)
FLOOR_B = (34, 38, 52)
FLOOR_LINE = (40, 45, 60)
WALL = (50, 59, 82)
WALL_TOP = (72, 85, 118)
WALL_DARK = (34, 40, 56)
GATE_BAR = (232, 132, 52)
GATE_OPEN = (70, 120, 96)
PLATE = (196, 176, 84)
PLATE_ON = (255, 228, 120)
EXIT_LOCKED = (38, 66, 58)
EXIT_READY = (52, 214, 138)
KEY = (255, 206, 74)
KEY_GLOW = (120, 92, 30)
PLAYER_COLORS = {1: (72, 205, 255), 2: (255, 150, 72)}
TEXT = (232, 238, 250)
MUTED = (150, 162, 185)
DANGER = (255, 92, 92)
PANEL = (16, 19, 28, 235)
HUD_BG = (14, 17, 24)


def map_origin(level: Level) -> tuple[int, int]:
    return (WINDOW_W - level.width * TILE) // 2, (WINDOW_H - level.height * TILE) // 2 + 8


def _text(surface, font, text, color, pos, center=False, shadow=True) -> pygame.Rect:
    if shadow:
        shadow_img = font.render(text, True, (0, 0, 0))
        rect = shadow_img.get_rect()
        if center:
            rect.center = (pos[0] + 2, pos[1] + 2)
        else:
            rect.topleft = (pos[0] + 2, pos[1] + 2)
        surface.blit(shadow_img, rect)
    image = font.render(text, True, color)
    rect = image.get_rect()
    if center:
        rect.center = pos
    else:
        rect.topleft = pos
    surface.blit(image, rect)
    return rect


def draw_world(surface, level: Level, snap: dict, my_id: int | None, now: float) -> None:
    surface.fill(BG)
    ox, oy = map_origin(level)

    gate_open = bool(snap.get("gate_open"))
    plates_pressed = set(snap.get("plates_pressed", []))
    keys = snap.get("keys", [])
    keys_left = len(keys)
    exit_ready = keys_left == 0

    # Floor
    for ty in range(level.height):
        for tx in range(level.width):
            if (tx, ty) in level.walls:
                continue
            rect = pygame.Rect(ox + tx * TILE, oy + ty * TILE, TILE, TILE)
            color = FLOOR_A if (tx + ty) % 2 == 0 else FLOOR_B
            pygame.draw.rect(surface, color, rect)
            pygame.draw.rect(surface, FLOOR_LINE, rect, 1)

    # Exit tiles
    pulse = 0.5 + 0.5 * math.sin(now * 4.0)
    for tx, ty in level.exit_tiles:
        rect = pygame.Rect(ox + tx * TILE, oy + ty * TILE, TILE, TILE)
        if exit_ready:
            glow = int(70 + 60 * pulse)
            pygame.draw.rect(surface, (30, glow, 90), rect)
            pygame.draw.rect(surface, EXIT_READY, rect, 2)
        else:
            pygame.draw.rect(surface, EXIT_LOCKED, rect)
            pygame.draw.rect(surface, (60, 92, 80), rect, 1)

    # Plates
    for index, (tx, ty) in enumerate(level.plates):
        cx, cy = ox + tx * TILE + TILE // 2, oy + ty * TILE + TILE // 2
        pressed = index in plates_pressed
        pygame.draw.circle(surface, (26, 30, 40), (cx, cy), 12)
        pygame.draw.circle(surface, PLATE_ON if pressed else PLATE, (cx, cy), 11, 3)
        if pressed:
            pygame.draw.circle(surface, PLATE_ON, (cx, cy), 5)

    # Gate
    for tx, ty in level.gate:
        rect = pygame.Rect(ox + tx * TILE, oy + ty * TILE, TILE, TILE)
        if gate_open:
            pygame.draw.rect(surface, FLOOR_B, rect)
            pygame.draw.rect(surface, GATE_OPEN, rect, 2)
        else:
            pygame.draw.rect(surface, WALL_DARK, rect)
            for bar in range(3):
                bx = ox + tx * TILE + 6 + bar * 8
                pygame.draw.rect(surface, GATE_BAR, (bx, oy + ty * TILE + 3, 4, TILE - 6))
            pygame.draw.rect(surface, GATE_BAR, rect, 2)

    # Walls
    for tx, ty in level.walls:
        rect = pygame.Rect(ox + tx * TILE, oy + ty * TILE, TILE, TILE)
        pygame.draw.rect(surface, WALL, rect)
        pygame.draw.line(
            surface,
            WALL_TOP,
            (rect.left + 1, rect.top + 1),
            (rect.right - 2, rect.top + 1),
            2,
        )
        pygame.draw.rect(surface, WALL_DARK, rect, 1)

    # Keys
    for tx, ty in keys:
        cx, cy = ox + tx * TILE + TILE // 2, oy + ty * TILE + TILE // 2
        bob = math.sin(now * 3.0 + tx + ty) * 2.5
        cy += bob
        pygame.draw.circle(surface, KEY_GLOW, (int(cx), int(cy)), 11)
        points = [(cx, cy - 9), (cx + 8, cy), (cx, cy + 9), (cx - 8, cy)]
        pygame.draw.polygon(surface, KEY, points)
        pygame.draw.polygon(surface, (255, 240, 170), points, 1)

    # Players
    for player in snap.get("players", []):
        if not player.get("connected", True):
            continue
        px = ox + player["x"]
        py = oy + player["y"]
        color = PLAYER_COLORS.get(player["id"], (200, 200, 200))
        if player["id"] == my_id:
            pygame.draw.circle(surface, (255, 255, 255), (int(px), int(py)), PLAYER_HALF + 4, 2)
        pygame.draw.circle(surface, (8, 10, 14), (int(px), int(py)), PLAYER_HALF + 2)
        pygame.draw.circle(surface, color, (int(px), int(py)), PLAYER_HALF)
        pygame.draw.circle(surface, (255, 255, 255), (int(px), int(py)), PLAYER_HALF, 2)
        pygame.draw.circle(surface, (20, 24, 32), (int(px), int(py)), 4)


def _format_time(seconds: float) -> str:
    seconds = max(0, int(math.ceil(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def draw_hud(surface, fonts: dict, snap: dict, my_id: int | None, my_name: str) -> None:
    pygame.draw.rect(surface, HUD_BG, (0, 0, WINDOW_W, 64))
    pygame.draw.line(surface, (40, 46, 62), (0, 64), (WINDOW_W, 64), 1)

    time_left = snap.get("time_left", 0.0)
    time_color = DANGER if time_left <= 30 else TEXT
    _text(surface, fonts["hud"], f"TIME {_format_time(time_left)}", time_color, (24, 16))

    collected = snap.get("keys_collected", 0)
    total = snap.get("keys_total", 0)
    _text(surface, fonts["normal"], f"KEYS  {collected}/{total}", KEY, (205, 22))

    gate_open = snap.get("gate_open")
    _text(
        surface,
        fonts["normal"],
        "GATE  OPEN" if gate_open else "GATE  LOCKED",
        GATE_BAR if not gate_open else EXIT_READY,
        (355, 22),
    )

    label = f"YOU  {my_name}  (P{my_id})" if my_id else "SPECTATOR"
    image = fonts["small"].render(label, True, MUTED)
    rect = image.get_rect()
    rect.topright = (WINDOW_W - 24, 24)
    surface.blit(image, rect)


def draw_endscreen(surface, fonts: dict, title: str, subtitle: str, detail: str) -> None:
    overlay = pygame.Surface((WINDOW_W, WINDOW_H), pygame.SRCALPHA)
    overlay.fill((6, 8, 12, 190))
    surface.blit(overlay, (0, 0))
    _text(surface, fonts["title"], title, TEXT, (WINDOW_W // 2, WINDOW_H // 2 - 70), center=True)
    _text(surface, fonts["normal"], subtitle, MUTED, (WINDOW_W // 2, WINDOW_H // 2 + 10), center=True)
    _text(surface, fonts["small"], detail, MUTED, (WINDOW_W // 2, WINDOW_H // 2 + 60), center=True)
