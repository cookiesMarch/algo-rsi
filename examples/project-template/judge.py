def evaluate(run, data):
    x = run(data)
    valid = type(x) is int and data["lo"] <= x <= data["hi"]
    return {
        "valid": valid,
        "score": abs(x - data["target"]) if valid else None,
        "direction": "min",
        "feedback": "" if valid else "须为区间内的整数",
        "metrics": {},
    }
