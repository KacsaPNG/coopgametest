"""Rule-level tests for the authoritative simulation (no networking)."""

import pytest

from server.sim import Sim
from shared.config import DT, GAME_TIME, TILE
from shared.level import MAP_ROWS, parse_level, tile_center, validate_level


def make_sim() -> Sim:
    sim = Sim()
    assert sim.add_player(1, "One")
    assert sim.add_player(2, "Two")
    assert sim.start()
    return sim


def test_map_is_valid():
    level = parse_level(MAP_ROWS)
    assert validate_level(level) == []
    assert len(level.keys) == 3
    assert len(level.plates) == 2
    assert set(level.spawns) == {1, 2}
    assert level.exit_tiles


def test_start_requires_two_players():
    sim = Sim()
    sim.add_player(1, "One")
    assert sim.start() is False
    assert sim.phase == "lobby"


def test_player_moves_with_input():
    sim = make_sim()
    player = sim.players[1]
    start_x = player.x
    sim.set_input(1, 1, 0)
    for _ in range(10):
        sim.step(DT)
    assert player.x > start_x + 10


def test_walls_block_movement():
    sim = make_sim()
    player = sim.players[1]
    sim.set_input(1, -1, 0)
    for _ in range(200):
        sim.step(DT)
    # The border wall starts at x=32; the player half-size is 11.
    assert player.x >= TILE + 11 - 0.5


def test_plate_requires_both_players():
    sim = make_sim()
    plate_a, plate_b = sim.level.plates
    sim.players[1].x, sim.players[1].y = tile_center(*plate_a)
    sim.step(DT)
    assert sim.gate_open is False
    assert sim.plates_pressed == {0}

    sim.players[2].x, sim.players[2].y = tile_center(*plate_b)
    sim.step(DT)
    assert sim.gate_open is True


def test_gate_blocks_until_open():
    sim = make_sim()
    gate = next(iter(sim.level.gate))
    gx, gy = tile_center(*gate)
    assert sim._collides(gx, gy) is True

    sim.players[1].x, sim.players[1].y = tile_center(*sim.level.plates[0])
    sim.players[2].x, sim.players[2].y = tile_center(*sim.level.plates[1])
    sim.step(DT)
    assert sim.gate_open is True
    assert sim._collides(gx, gy) is False


def test_collecting_a_key():
    sim = make_sim()
    key = sim.keys[0]
    sim.players[1].x, sim.players[1].y = tile_center(*key)
    sim.step(DT)
    assert key not in sim.keys
    assert sim.keys_collected == 1


def test_win_when_both_players_reach_exit_with_all_keys():
    sim = make_sim()
    sim.keys = []  # pretend every key is collected
    exits = sorted(sim.level.exit_tiles)
    sim.players[1].x, sim.players[1].y = tile_center(*exits[0])
    sim.players[2].x, sim.players[2].y = tile_center(*exits[1])
    sim.step(DT)
    assert sim.phase == "won"


def test_one_player_alone_cannot_win():
    sim = make_sim()
    sim.keys = []
    exit_tile = tile_center(*next(iter(sim.level.exit_tiles)))
    sim.players[1].x, sim.players[1].y = exit_tile
    sim.players[2].x, sim.players[2].y = tile_center(5, 5)  # away from exit
    sim.step(DT)
    assert sim.phase == "playing"


def test_timer_runs_out():
    sim = make_sim()
    sim.time_left = DT / 2
    sim.step(DT)
    assert sim.phase == "lost"


def test_reset_clears_progress():
    sim = make_sim()
    sim.players[1].x, sim.players[1].y = tile_center(*sim.keys[0])
    sim.step(DT)
    assert sim.keys_collected == 1
    sim.reset_game()
    assert sim.keys_collected == 0
    assert sim.gate_open is False
    assert sim.time_left == pytest.approx(GAME_TIME)
