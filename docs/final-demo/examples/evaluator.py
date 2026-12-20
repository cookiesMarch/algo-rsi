def evaluate(case, result):
    if not isinstance(result, int) or isinstance(result, bool):
        return None
    if not case["lo"] <= result <= case["hi"]:
        return None
    return (
        case["wa"] * abs(result - case["a"])
        + case["wb"] * abs(result - case["b"])
        + case["wc"] * abs(result - case["c"])
    )
