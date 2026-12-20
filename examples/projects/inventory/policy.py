def bounded(reorder: int, target: int, capacity: int) -> dict:
    point = min(max(0, reorder), capacity - 1)
    return {"reorder": point, "target": min(capacity, max(point + 1, target))}
