"""Place circles by sampling batches of uniformly random centers."""

from math import hypot
from random import Random


def solve(payload: dict) -> list[list[float]]:
    """Return n circles as [x, y, radius] rows."""
    rng = Random(42)
    circles = []
    for _ in range(payload["n"]):
        for _ in range(100):
            best = None
            best_clearance = 0
            for _ in range(8):
                x, y = rng.random(), rng.random()
                clearance = min(x, y, 1 - x, 1 - y)
                for cx, cy, radius in circles:
                    clearance = min(clearance, hypot(x - cx, y - cy) - radius)
                if clearance > best_clearance:
                    best_clearance = clearance
                    best = [x, y, clearance * (1 - 1e-12)]
            if best is not None:
                circles.append(best)
                break
        else:
            raise ValueError("无法在采样次数上限内放置下一个圆")
    return circles
