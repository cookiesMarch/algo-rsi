def fit(sample: list[int]) -> tuple[float, float]:
    """Least squares with time centered at the middle of the window."""
    center = (len(sample) - 1) / 2
    level = sum(sample) / len(sample)
    variance = sum((t - center) ** 2 for t in range(len(sample)))
    covariance = sum((t - center) * (y - level) for t, y in enumerate(sample))
    return level, covariance / variance if variance else 0.0
