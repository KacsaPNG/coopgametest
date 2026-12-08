"""Central tuning values for Vault Escape."""

# Networking
DEFAULT_PORT = 5555
TICK_RATE = 30
DT = 1.0 / TICK_RATE
MAX_PLAYERS = 2
INTERP_DELAY = 0.07  # seconds of buffer used to smooth remote positions

# World
TILE = 32
PLAYER_HALF = 11  # collision half-size in pixels
PLAYER_SPEED = TILE * 3.6  # pixels per second
GAME_TIME = 150.0  # seconds to escape

# Display
WINDOW_W = 960
WINDOW_H = 640
FPS = 60

# Relay
# Optional: bake in a public relay address here (e.g. "vault.example.com:5555")
# so players do not have to type it. Empty means the UI defaults to localhost.
DEFAULT_RELAY = ""

# Input throttle (client -> server)
INPUT_SEND_INTERVAL = 1.0 / 30.0
