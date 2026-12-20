from policy import bounded


def solve(payload: dict) -> dict:
    history = payload["history"]
    average = sum(history) / len(history)
    # EVOLVE-BLOCK-START: reorder_point
    reorder = round(average / 2)
    # EVOLVE-BLOCK-END: reorder_point
    # EVOLVE-BLOCK-START: order_target
    target = round(average * 1.5)
    # EVOLVE-BLOCK-END: order_target
    return bounded(reorder, target, payload["capacity"])
