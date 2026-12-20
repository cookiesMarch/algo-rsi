"""Walk forward twice. The second fit may use observations from the first window."""


def invalid() -> dict:
    return {
        "valid": False,
        "score": None,
        "direction": "min",
        "metrics": {},
        "feedback": "每个 SKU 都须返回完整预测序列，每期预测为 0 到 10 亿之间的有限数值。",
    }


def evaluate(run, data: dict) -> dict:
    horizon = data["horizon"]
    series = data["series"]
    periods = len(next(iter(series.values())))
    if (
        horizon < 1
        or periods <= 2 * horizon
        or any(len(row) != periods for row in series.values())
    ):
        raise ValueError("各序列须对齐，且至少包含训练期和两个验证窗。")
    errors = []
    total = 0
    windows = []
    for cutoff in (periods - 2 * horizon, periods - horizon):
        history = {sku: row[:cutoff] for sku, row in series.items()}
        predictions = run({"history": history, "horizon": horizon})
        if not isinstance(predictions, dict) or predictions.keys() != series.keys():
            return invalid()
        for sku, row in series.items():
            forecast = predictions[sku]
            if not isinstance(forecast, list) or len(forecast) != horizon:
                return invalid()
            for step, value in enumerate(forecast):
                if type(value) not in (int, float) or not 0 <= value <= 1_000_000_000:
                    return invalid()
                actual = row[cutoff + step]
                total += actual
                errors.append(abs(value - actual))
        windows.append({"training_periods": cutoff, "predictions": predictions})
    if total <= 0:
        raise ValueError("验证期总销量须为正数，才能计算 WAPE。")
    wape = round(100 * sum(errors) / total, 6)
    peak = round(max(errors), 6)
    return {
        "valid": True,
        "direction": "min",
        "score": wape,
        "metrics": {"mae": round(sum(errors) / len(errors), 6), "peak_error": peak},
        "feedback": f"滚动验证 WAPE 为 {wape:.2f}%，单点最大误差 {peak:.2f}。可调整训练窗或趋势强度。",
        "artifacts": {"windows": windows},
    }
