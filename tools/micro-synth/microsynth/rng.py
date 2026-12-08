"""Independent sub-streams derived from (seed, name) so that adding one stream never shifts another."""
import hashlib
import random


def stream(seed: int, name: str) -> random.Random:
    h = hashlib.sha256(f"microsynth:{seed}:{name}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(h[:8], "big"))
