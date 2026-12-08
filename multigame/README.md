# Vault Escape — 2-player online co-op

A small top-down co-op escape game for **two players over the network**. Explore a
locked facility, collect three keycards, hold two pressure plates at the same time
to open the vault gate, and both reach the exit before the timer runs out.

Built with **Python + pygame** and a **host-authoritative TCP server**. One player
hosts; the other joins with the host's IP.

```
#########################
#.......................#
#..K.................K..#
#.......................#
#.......#.......#.......#
#....P.............P....#
#.......................#
#.........##G##.........#
#.........#.K.#.........#
#.........#...#.........#
#.........#EEE#.........#
#.........#####.........#
#.......................#
#1.....................2#
#########################
```

`K` keycard · `P` pressure plate · `G` gate · `E` exit · `1`/`2` spawns

---

## Quick start (Windows)

Python 3.12 and pygame are already installed on this machine. Run:

```bat
run.bat
```

Then choose **HOST GAME** on one PC and **JOIN GAME** on the other.

If `run.bat` cannot find Python, run the full path directly:

```bat
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" run.py
```

### Command-line shortcuts (handy for testing two windows on one PC)

```bat
:: Window 1
run.bat --host

:: Window 2
run.bat --join 127.0.0.1

:: Custom port
run.bat --host --port 6000
run.bat --join 127.0.0.1 --port 6000
```

You can also type `IP:PORT` in the JOIN screen.

---

## How to play

1. Both players spawn at opposite ends of the facility.
2. Walk over **3 keycards** (pickups are automatic; the inventory is shared).
3. One keycard sits inside the vault. Its gate opens only when **both pressure
   plates are held at the same time** — split up, stand on both plates, and the
   gate stays open.
4. With all 3 keycards collected, the exit lights up.
5. **Both players must stand on the exit** to escape.
6. If the timer reaches zero first, you lose.

| Action | Keys |
| --- | --- |
| Move | `WASD` or Arrow keys |
| Start run / play again | `Space` (in lobby / results) |
| Leave to menu | `Esc` |
| Menu navigate | `W`/`S` or mouse + `Enter` |

The HUD shows the timer, collected keycards, gate state, and which player you are.
Your own character has a white ring; the other player has their own colour.

---

## Playing over LAN

1. **Host** launches the game, chooses **HOST GAME**, and reads the **Your IP**
   line on the lobby screen (e.g. `192.168.1.42`).
2. **Guest** chooses **JOIN GAME** and types that IP.
3. When both players show as connected, press `Space` to start.

If the guest cannot connect:
- Make sure both PCs are on the same network.
- Allow Python through **Windows Defender Firewall** (Private networks) on the
  host, or allow the app when Windows prompts.
- Host and guest must use the same port (default `5555`).

## Playing over the internet

Direct internet play needs the host's router to forward a TCP port:

1. Forward TCP port `5555` (or your chosen `--port`) to the host PC's LAN IP.
2. The guest joins using the host's **public IP**: `JOIN GAME` → `PUBLIC_IP:5555`.
3. If you cannot port-forward, use a TCP tunnel such as
   [playit.gg](https://playit.gg) or `ngrok tcp 5555`, and join the tunnel address
   (use the `IP:PORT` form).

Only the host needs to be reachable. Game logic is authoritative on the host, so
both players always see the same keys, gate, timer, and result.

---

## Project layout

```
multigame/
├─ run.py                 # launcher (menu, --host, --join)
├─ run.bat                # Windows convenience wrapper
├─ requirements.txt
├─ pytest.ini
├─ shared/
│  ├─ config.py           # tick rate, speeds, timer, window size
│  ├─ protocol.py         # newline-delimited JSON messages
│  └─ level.py            # ASCII map + parsing/validation
├─ server/
│  ├─ sim.py              # authoritative rules (no sockets, no pygame)
│  └─ net.py              # TCP server, lobby, 30 Hz tick loop
├─ client/
│  ├─ app.py              # pygame loop, scenes, input, network glue
│  ├─ net.py              # socket thread + snapshot interpolation
│  └─ render.py           # world, players, HUD, overlays
└─ tests/
   ├─ test_sim.py         # movement, collision, plates, win/lose
   └─ test_integration.py # real two-client TCP tests
```

**Networking model:** the host runs the authoritative simulation. Clients send
input (`dx`, `dy`) and receive 30 Hz state snapshots over TCP (JSON lines,
`TCP_NODELAY`). The client interpolates positions with ~70 ms of buffer so remote
movement is smooth. Because the server owns all rules, clients cannot desync.

---

## Tuning the game

Everything is data-driven:

- **`shared/config.py`** — timer (`GAME_TIME`), move speed, tick rate, window size.
- **`shared/level.py`** — edit `MAP_ROWS` to change the level. The map is checked
  by `validate_level` (dimensions, required tiles, reachability). Add/remove `K`,
  `P`, `G`, `E` tiles freely, then run the tests.
- Default port: `DEFAULT_PORT` in `shared/config.py`, or pass `--port`.

## Running the tests

```bat
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -m pytest -q
```

15 tests cover map validity, movement/collision, the two-plate gate, pickups,
win/lose conditions, two-client connect/start/move, server-full rejection,
game-over broadcast, and disconnect handling.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `python` opens the Microsoft Store | Use `run.bat` or the full Python path above. |
| `Could not host on port 5555` | Another process is using the port. Use `--port 6000` (and the same when joining). |
| `Connection refused` / timeout | Wrong IP, firewall blocking the host, or host not started. |
| Guest connects but never sees the lobby | Check host/guest use the same port. |
| Very laggy internet play | Use a nearby tunnel/port-forward; TCP retransmits on packet loss. LAN is smoothest. |
| Gate will not open | Both plates must be held **at the same time** by the two players. |
| Cannot escape | Collect **all 3** keycards; **both** players must stand on the exit tiles. |
