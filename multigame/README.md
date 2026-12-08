# Vault Escape — 2-player online co-op (relay edition)

A small top-down co-op escape game for **two players over the network**. Explore a
locked facility, collect three keycards, hold two pressure plates at the same time
to open the vault gate, and both reach the exit before the timer runs out.

Built with **Python + pygame**. Networking is **relay-based**: both players connect
*outbound* to one relay process, which groups them into a room and runs the
authoritative simulation. Run the relay on a public host and players never have to
port-forward their own machines.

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

## Quick start (single .exe)

The prebuilt single-file executable is at **`dist\VaultEscape.exe`**. No Python
install is needed on the player machines.

There are two roles:

| Role | Who | Command |
| --- | --- | --- |
| **Relay** | one always-on machine (VPS or a friend's PC) | `VaultEscape.exe --relay --port 5555` |
| **Player** | each of the two players | double-click `VaultEscape.exe` |

Both players open the game, choose **PLAY ONLINE**, enter the **same relay
address** and the **same room code**, and connect. One player presses `Space` in
the lobby to start.

### Testing on one PC / LAN (no public relay)

Double-click the exe, choose **HOST LOCAL RELAY**. That starts a relay inside the
game and joins it automatically. The lobby shows the LAN address and room code;
the second player uses **PLAY ONLINE** with that address + room code.

This works on the same machine (`127.0.0.1`), on a LAN, or over the internet if
the host is reachable (port-forward / tunnel / Tailscale).

### Command-line shortcuts

```bat
:: Run a standalone relay (also opens a console window for logs)
VaultEscape.exe --relay --port 5555

:: Open the game menu
VaultEscape.exe

:: Jump straight into a relay + room
VaultEscape.exe --online 203.0.113.42:5555 --room ABC12

:: Start a local relay and join it immediately
VaultEscape.exe --host --room ABC12
```

Room codes are any letters/numbers (`R` in the join screen generates a random
one). The relay can host many rooms at once, so one relay serves many pairs.

---

## Hosting a relay for internet play

Because the relay is the only reachable piece, host it somewhere with a public
IP. Any of these work:

**Option A — small VPS / spare PC (recommended, lowest ping)**

1. Copy `VaultEscape.exe` (Windows) or the project folder (Linux) to the server.
2. Start it: `VaultEscape.exe --relay --port 5555`.
3. Allow inbound **TCP 5555** in the firewall / cloud security group.
4. Players join `SERVER_PUBLIC_IP:5555` with the same room code.

**Option B — Docker**

```bash
docker build -t vault-escape-relay .
docker run -d --name vault-relay -p 5555:5555 vault-escape-relay
```

**Option C — tunnel from a player's PC (no VPS, no port-forward)**

```bat
VaultEscape.exe --relay --port 5555
:: in another terminal, expose it
ngrok tcp 5555
```

Players join the tunnel address, e.g. `0.tcp.ngrok.io:17423`, with the same room
code. Higher ping, but works behind CGNAT.

**Option D — virtual LAN (Tailscale / ZeroTier)**

Run `--relay` on one player's PC and let the other join its Tailscale IP. Also
works without router changes.

> The relay has **no password/authentication** beyond the room code. Run it for
> friends; don't expose it as an open public service.

---

## Running from source (development)

Python 3.12 and pygame are installed on this machine:

```bat
run.bat                 :: opens the menu
run.bat --relay         :: standalone relay
run.bat --host          :: local relay + join (LAN test)
run.bat --online 127.0.0.1:5555 --room ABC12
```

If `run.bat` cannot find Python, use the full interpreter path:

```bat
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" run.py
```

### Rebuild the .exe

```bat
build.bat
```

This uses PyInstaller (`--onefile --windowed`) and writes
`dist\VaultEscape.exe` (~14 MB). Relay mode opens its own console for logs even
though the build is windowed.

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
| Switch join fields | `Tab` |
| New random room code | `R` (room field) |

The HUD shows the timer, collected keycards, gate state, and which player you are.
Your own character has a white ring; the other player has their own colour.

---

## Project layout

```
multigame/
├─ run.py                 # launcher: menu, --relay, --host, --online
├─ run.bat                # source launcher
├─ build.bat              # builds dist\VaultEscape.exe
├─ Dockerfile             # deploy the relay on any Docker host
├─ requirements.txt
├─ pytest.ini
├─ shared/
│  ├─ config.py           # tick rate, speeds, timer, window size
│  ├─ protocol.py         # newline-delimited JSON messages
│  └─ level.py            # ASCII map + parsing/validation
├─ server/
│  ├─ sim.py              # authoritative rules (no sockets, no pygame)
│  └─ net.py              # multi-room relay, TCP accept, 30 Hz tick loop
├─ client/
│  ├─ app.py              # pygame loop, menus, relay/room UI, network glue
│  ├─ net.py              # socket thread + snapshot interpolation
│  └─ render.py           # world, players, HUD, overlays
└─ tests/
   ├─ test_sim.py         # movement, collision, plates, win/lose
   └─ test_integration.py # real sockets: rooms, isolation, disconnect
```

**Networking model:** each room has its own authoritative `Sim`. The relay ticks
all rooms at 30 Hz. Clients send only input (`dx`, `dy`) and receive state
snapshots over TCP (JSON lines, `TCP_NODELAY`). Clients interpolate positions
with ~70 ms of buffer so remote movement is smooth. Rules live on the relay, so
clients cannot desync. A disconnect mid-run aborts that room back to its lobby
and frees the slot.

---

## Tuning the game

Everything is data-driven:

- **`shared/config.py`** — timer (`GAME_TIME`), move speed, tick rate, window size.
  Set `DEFAULT_RELAY = "your.relay.host:5555"` to bake your public relay into a
  build so players don't have to type the address (then rerun `build.bat`).
- **`shared/level.py`** — edit `MAP_ROWS` to change the level. The map is checked
  by `validate_level` (dimensions, required tiles, reachability). Add/remove `K`,
  `P`, `G`, `E` tiles freely, then run the tests.
- Default relay port: `DEFAULT_PORT` in `shared/config.py`, or pass `--port`
  (also honors the `PORT` environment variable, handy for PaaS hosting).

## Running the tests

```bat
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -m pytest -q
```

17 tests cover map validity, movement/collision, the two-plate gate, pickups,
win/lose, room join/start/move, full-room rejection, room isolation, game-over
broadcast, disconnect handling, and reconnecting into a freed slot.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `python` opens the Microsoft Store | Use `run.bat`, the full Python path, or the .exe. |
| "Could not reach …" when connecting | Wrong relay address/port, relay not running, or firewall blocking the server. |
| Both players connected but different games | They are in different room codes. Compare the code shown in the lobby. |
| "Room is full (2 players)" | Someone else is already in that room; pick another code. |
| Relay is not reachable over the internet | Check inbound TCP 5555 on the relay's firewall and cloud security group, or use a tunnel/VPN. |
| Relay mode shows no window output | The windowed .exe opens a separate console window for relay logs. |
| Very laggy internet play | Use a relay geographically near both players; TCP retransmits on packet loss. |
| Gate will not open | Both plates must be held **at the same time** by the two players. |
| Cannot escape | Collect **all 3** keycards; **both** players must stand on the exit tiles. |
