"""Dependency-free differentiable optimization with analytic gradients."""

from math import isfinite


def dot(a, b):
    """Return the inner product of two equally sized vectors."""
    return sum(x * y for x, y in zip(a, b, strict=True))


def _is_number(value):
    return type(value) in (float, int) and isfinite(value)


def _validate_objective(value, gradient, size):
    if (
        not _is_number(value)
        or not isinstance(gradient, list)
        or len(gradient) != size
        or not all(map(_is_number, gradient))
    ):
        raise ValueError("Expected a finite value and a matching finite gradient list")


def _direction(gradient, history):
    direction = [-value for value in gradient]
    coefficients = []
    for offset, curvature, inverse in reversed(history):
        alpha = inverse * dot(offset, direction)
        coefficients.append(alpha)
        direction = [value - alpha * delta for value, delta in zip(direction, curvature)]
    if history:
        offset, curvature, _ = history[-1]
        scale = dot(offset, curvature) / dot(curvature, curvature)
        direction = [value * scale for value in direction]
    for (offset, curvature, inverse), alpha in zip(history, reversed(coefficients)):
        beta = inverse * dot(curvature, direction)
        direction = [
            value + (alpha - beta) * delta for value, delta in zip(direction, offset)
        ]
    return direction


def minimize(fun, x0, steps=80) -> list[float]:
    """Minimize fun(x) -> (value, gradient_list) with L-BFGS and backtracking."""
    x = list(x0)
    if not x or not all(map(_is_number, x)):
        raise ValueError("Expected a nonempty, finite initial vector")
    if type(steps) is not int or steps < 0:
        raise ValueError("steps must be a nonnegative integer")
    x = list(map(float, x))
    size = len(x)
    value, gradient = fun(x)
    _validate_objective(value, gradient, size)
    history = []
    for _ in range(steps):
        if max(map(abs, gradient)) <= 1e-8:
            break
        direction = _direction(gradient, history)
        slope = dot(gradient, direction)
        if slope >= 0:
            history.clear()
            direction = [-component for component in gradient]
            slope = -dot(gradient, gradient)
        step = 1.0 if history else 1.0 / max(1.0, max(map(abs, gradient)))
        for _ in range(32):
            offset = [step * component for component in direction]
            trial = [point + delta for point, delta in zip(x, offset)]
            next_value, next_gradient = fun(trial)
            _validate_objective(next_value, next_gradient, size)
            if next_value <= value + 1e-4 * step * slope:
                break
            step *= 0.5
        else:
            break
        curvature = [new - old for new, old in zip(next_gradient, gradient)]
        product = dot(offset, curvature)
        if product > 1e-18:
            history.append((offset, curvature, 1.0 / product))
            history = history[-7:]
        x, value, gradient = trial, next_value, next_gradient
    return x


def _evaluate_constraints(fun, x, count=None):
    value, gradient, constraints = fun(x)
    _validate_objective(value, gradient, len(x))
    if not isinstance(constraints, list) or (count is not None and len(constraints) != count):
        raise ValueError("Expected a list with a fixed number of constraints")
    for gap, derivative in constraints:
        if not _is_number(gap) or not isinstance(derivative, dict):
            raise ValueError("Expected each constraint as a finite value and a sparse gradient")
        if not all(
            type(index) is int and 0 <= index < len(x) and _is_number(component)
            for index, component in derivative.items()
        ):
            raise ValueError("Expected finite derivatives indexed by valid vector positions")
    return value, gradient, constraints


def constrained(fun, x0, rounds=8, steps=45) -> list[float]:
    """Minimize fun(x) -> (value, gradient_list, [(g, sparse_gradient), ...]).

    Constraints retain a fixed order and use g <= 0. This local augmented
    Lagrangian method returns its last iterate, which may remain infeasible.
    """
    x = list(x0)
    if not x or not all(map(_is_number, x)):
        raise ValueError("Expected a nonempty, finite initial vector")
    if type(rounds) is not int or rounds < 0:
        raise ValueError("rounds must be a nonnegative integer")
    if type(steps) is not int or steps < 0:
        raise ValueError("steps must be a nonnegative integer")
    x = list(map(float, x))
    _, _, constraints = _evaluate_constraints(fun, x)
    count = len(constraints)
    multipliers = [0.0] * count
    penalty = 10.0

    def objective(point):
        value, gradient, constraints = _evaluate_constraints(fun, point, count)
        gradient = gradient.copy()
        for multiplier, (gap, derivative) in zip(multipliers, constraints):
            weight = max(0.0, multiplier + penalty * gap)
            value += (weight * weight - multiplier * multiplier) / (2 * penalty)
            if weight > 0:
                for index, component in derivative.items():
                    gradient[index] += weight * component
        return value, gradient

    for _ in range(rounds):
        x = minimize(objective, x, steps)
        _, _, constraints = _evaluate_constraints(fun, x, count)
        multipliers = [
            max(0.0, multiplier + penalty * gap)
            for multiplier, (gap, _) in zip(multipliers, constraints)
        ]
        penalty *= 4.0
    return x
