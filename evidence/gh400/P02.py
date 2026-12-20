def solve(features):
    # EVOLVE-BLOCK-START: parameters
    clients = features["clients"]
    capacity = features["capacity"]
    service = features["service"]
    window_ratio = features["mean_window"] / max(1.0, service)
    tight_windows = window_ratio <= 5.0
    small_capacity = capacity <= 20 * max(1.0, service)
    neighbours = 38 if tight_windows else 50
    if clients >= 400 and small_capacity:
        neighbours -= 4

    params = {
        "num_neighbours": max(1, min(clients - 1, neighbours)),
        "weight_wait_time": 0.30 if tight_windows else 0.20,
        "symmetric_proximity": True,
        "history_length": 240 if clients >= 300 else 300,
        "num_iters_no_improvement": 150000,
        "exhaustive_on_best": True,
        "min_perturbations": 2,
        "max_perturbations": 18 if tight_windows else 25,
        "solutions_between_updates": 300 if tight_windows else 500,
        "target_feasible": 0.68 if tight_windows else 0.65,
    }
    # EVOLVE-BLOCK-END: parameters
    # EVOLVE-BLOCK-START: search
    operators = ["Relocate1", "Swap11", "Relocate2", "Swap21"]
    if tight_windows:
        operators.extend(["SwapTails", "Swap22"])
    else:
        operators.extend(["Swap22", "Relocate3", "SwapTails"])
    # EVOLVE-BLOCK-END: search
    return {"params": params, "operators": operators}
