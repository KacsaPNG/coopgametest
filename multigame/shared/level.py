"""Level data and helpers.

The map is a plain ASCII grid so it can be edited without touching code.

Legend
    #  wall
    .  floor
    1  player 1 spawn
    2  player 2 spawn
    K  keycard
    P  pressure plate
    G  gate (blocked until every plate is held at once)
    E  exit tile (all players here + every key = win)
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from shared.config import TILE

MAP_ROWS: list[str] = [
    "#########################",
    "#.......................#",
    "#..K.................K..#",
    "#.......................#",
    "#.......#.......#.......#",
    "#....P.............P....#",
    "#.......................#",
    "#.........##G##.........#",
    "#.........#.K.#.........#",
    "#.........#...#.........#",
    "#.........#EEE#.........#",
    "#.........#####.........#",
    "#.......................#",
    "#1.....................2#",
    "#########################",
]

WALL = "#"
GATE = "G"
SPAWN1 = "1"
SPAWN2 = "2"
KEY = "K"
PLATE = "P"
EXIT = "E"


def tile_center(tx: int, ty: int) -> tuple[float, float]:
    """Pixel centre of a tile."""
    return (tx + 0.5) * TILE, (ty + 0.5) * TILE


@dataclass(frozen=True)
class Level:
    rows: list[str]
    width: int
    height: int
    walls: frozenset[tuple[int, int]]
    gate: frozenset[tuple[int, int]]
    spawns: dict[int, tuple[float, float]]
    keys: tuple[tuple[int, int], ...]
    plates: tuple[tuple[int, int], ...]
    exit_tiles: frozenset[tuple[int, int]]


def parse_level(rows: list[str]) -> Level:
    walls: set[tuple[int, int]] = set()
    gate: set[tuple[int, int]] = set()
    keys: list[tuple[int, int]] = []
    plates: list[tuple[int, int]] = []
    exit_tiles: set[tuple[int, int]] = set()
    spawns: dict[int, tuple[float, float]] = {}

    for ty, row in enumerate(rows):
        for tx, char in enumerate(row):
            if char == WALL:
                walls.add((tx, ty))
            elif char == GATE:
                gate.add((tx, ty))
            elif char == KEY:
                keys.append((tx, ty))
            elif char == PLATE:
                plates.append((tx, ty))
            elif char == EXIT:
                exit_tiles.add((tx, ty))
            elif char == SPAWN1:
                spawns[1] = tile_center(tx, ty)
            elif char == SPAWN2:
                spawns[2] = tile_center(tx, ty)

    width = max((len(r) for r in rows), default=0)
    return Level(
        rows=list(rows),
        width=width,
        height=len(rows),
        walls=frozenset(walls),
        gate=frozenset(gate),
        spawns=spawns,
        keys=tuple(keys),
        plates=tuple(plates),
        exit_tiles=frozenset(exit_tiles),
    )


def validate_level(level: Level) -> list[str]:
    """Return a list of human-readable problems (empty means the map is sane)."""
    problems: list[str] = []

    if not level.rows:
        return ["map is empty"]
    if any(len(row) != level.width for row in level.rows):
        problems.append("all map rows must have the same width")
    if set(level.spawns) != {1, 2}:
        problems.append("map needs exactly one spawn '1' and one '2'")
    if not level.keys:
        problems.append("map needs at least one key 'K'")
    if len(level.plates) != 2:
        problems.append("map needs exactly two plates 'P'")
    if not level.exit_tiles:
        problems.append("map needs an exit zone 'E'")
    if not level.gate:
        problems.append("map needs at least one gate tile 'G'")

    # Border sanity: everything the player can walk off into must be walled.
    for tx in range(level.width):
        if (tx, 0) not in level.walls or (tx, level.height - 1) not in level.walls:
            problems.append("map border must be solid walls")
            break
    for ty in range(level.height):
        if (0, ty) not in level.walls or (level.width - 1, ty) not in level.walls:
            problems.append("map border must be solid walls")
            break

    if problems:
        return problems

    # Everything must be reachable from player 1's spawn, treating the gate as
    # passable (it opens during play).
    start = (int(level.spawns[1][0] // TILE), int(level.spawns[1][1] // TILE))
    seen: set[tuple[int, int]] = set()
    queue: deque[tuple[int, int]] = deque([start])
    while queue:
        tx, ty = queue.popleft()
        if (tx, ty) in seen:
            continue
        if (tx, ty) in level.walls:
            continue
        if not (0 <= tx < level.width and 0 <= ty < level.height):
            continue
        seen.add((tx, ty))
        queue.extend(((tx + 1, ty), (tx - 1, ty), (tx, ty + 1), (tx, ty - 1)))

    required = set(level.keys) | set(level.plates) | set(level.exit_tiles) | level.gate
    for tile in required:
        if tile not in seen:
            problems.append(f"tile {tile} is not reachable from the spawn")
    for pid, pos in level.spawns.items():
        spawn_tile = (int(pos[0] // TILE), int(pos[1] // TILE))
        if spawn_tile not in seen:
            problems.append(f"spawn {pid} is not reachable")

    return problems
