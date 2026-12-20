def solve(case):
    points = sorted([(case["a"], case["wa"]), (case["b"], case["wb"]), (case["c"], case["wc"])])
    total = case["wa"] + case["wb"] + case["wc"]
    cumulative = 0
    for position, weight in points:
        cumulative += weight
        if 2 * cumulative >= total:
            return max(case["lo"], min(case["hi"], position))