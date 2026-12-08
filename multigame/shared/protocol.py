"""Tiny newline-delimited JSON protocol.

Every message is a JSON object terminated by a single ``\\n`` byte. This is
simple, easy to debug with a raw socket, and plenty for a 2-player prototype.
"""

from __future__ import annotations

import json
from typing import Any

JSON = dict[str, Any]


def encode(message: JSON) -> bytes:
    """Serialize a message to bytes ready to send over a TCP socket."""
    return json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"


def decode(line: bytes | str) -> JSON:
    """Parse a single protocol line into a message dict."""
    if isinstance(line, bytes):
        line = line.decode("utf-8")
    return json.loads(line)


# Message type constants (avoids typos across modules).
HELLO = "hello"
WELCOME = "welcome"
JOIN = "join"
JOINED = "joined"
INPUT = "input"
START = "start"
STATE = "state"
EVENT = "event"
GAME_OVER = "gameover"
ERROR = "error"
READY = "ready"

PROTOCOL_VERSION = 1

# Internal server-only control message used by reader threads.
DISCONNECT = "__disconnect__"
