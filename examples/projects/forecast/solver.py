from trend import fit


def forecast(history: list[int], horizon: int) -> list[float]:
    # EVOLVE-BLOCK-START: training_window
    sample = history[-4:]
    # EVOLVE-BLOCK-END: training_window
    level, slope = fit(sample)
    predictions = []
    for lead in range(1, horizon + 1):
        offset = (len(sample) - 1) / 2 + lead
        # EVOLVE-BLOCK-START: projection
        estimate = level + 0.25 * slope * offset
        # EVOLVE-BLOCK-END: projection
        predictions.append(max(0.0, estimate))
    return predictions


def solve(payload: dict) -> dict:
    return {
        sku: forecast(history, payload["horizon"])
        for sku, history in payload["history"].items()
    }
