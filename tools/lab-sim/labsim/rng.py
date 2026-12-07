"""以 sha256(seed:stream) 派生子 seed，使各 stream 互相獨立（SIM-GEN-03）。"""
import hashlib
import random


def stream(seed: int, name: str) -> random.Random:
    h = hashlib.sha256(f"{seed}:{name}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(h[:8], "big"))
