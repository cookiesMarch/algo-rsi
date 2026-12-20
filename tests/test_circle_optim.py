import importlib.util
from pathlib import Path

import pytest

source = Path(__file__).parents[1] / "examples/projects/circle/optim.py"
spec = importlib.util.spec_from_file_location("circle_optim", source)
optim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(optim)


def test_dot_requires_equal_lengths():
    assert optim.dot([1, 2], [3, 4]) == 11
    with pytest.raises(ValueError):
        optim.dot([1], [2, 3])


def test_minimize_quadratic():
    def objective(x):
        a, b = x[0] - 2, x[1] + 3
        return a * a + 4 * b * b, [2 * a, 8 * b]

    assert optim.minimize(objective, [0, 0]) == pytest.approx([2, -3], abs=1e-6)


def test_constrained_with_active_and_inactive_inequalities():
    def objective(x):
        a, b = x
        return (
            (a - 2) ** 2 + (b - 1) ** 2,
            [2 * (a - 2), 2 * (b - 1)],
            [(a + b - 1, {0: 1, 1: 1}), (-b - 1, {1: -1})],
        )

    assert optim.constrained(objective, [4, 4]) == pytest.approx([1, 0], abs=1e-6)


@pytest.mark.parametrize(
    "fun",
    [
        lambda x: (float("nan"), [0.0]),
        lambda x: (0.0, [0.0, 1.0]),
        lambda x: (0.0, [True]),
    ],
)
def test_minimize_rejects_invalid_objective(fun):
    with pytest.raises(ValueError):
        optim.minimize(fun, [0])


@pytest.mark.parametrize(
    "constraints",
    [
        [(0, {-1: 1})],
        [(0, {1: 1})],
        [(0, {0: float("inf")})],
        [(float("nan"), {})],
        [(0, [1])],
    ],
)
def test_constrained_rejects_invalid_sparse_gradients(constraints):
    with pytest.raises(ValueError):
        optim.constrained(lambda x: (0, [0], constraints), [0])
