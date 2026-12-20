def solve(features):
    # EVOLVE-BLOCK-START: parameters
    params = {
        "num_neighbours": 50,
        "weight_wait_time": 0.2,
        "symmetric_proximity": True,
        "history_length": 300,
        "num_iters_no_improvement": 150000,
        "exhaustive_on_best": True,
        "min_perturbations": 1,
        "max_perturbations": 25,
        "solutions_between_updates": 500,
        "target_feasible": 0.65,
    }
    # EVOLVE-BLOCK-END: parameters
    # EVOLVE-BLOCK-START: search
    operators = ["Relocate1", "Relocate2", "Swap11", "Swap21", "Swap22", "SwapTails"]
    # EVOLVE-BLOCK-END: search
    return {"params": params, "operators": operators}
