import os
import sys
from copy import deepcopy
from hashlib import sha256
from random import Random
from time import monotonic

import pytest

from algo_rsi.projects import gh_e_runner as runner

_macos = pytest.mark.skipif(
    sys.platform != "darwin" or not os.access("/usr/bin/sandbox-exec", os.X_OK),
    reason="Requires the macOS candidate sandbox",
)


def _case():
    name = "engineering"
    nodes = range(1, 1002)
    header = [
        f"NAME : {name}",
        "DIMENSION : 1001",
        "EDGE_WEIGHT_TYPE : EUC_2D",
        "TYPE : VRPTW",
        "CAPACITY : 1000",
        "VEHICLES : 1000",
        "SERVICE_TIME : 0",
    ]
    raw = "\n".join(
        [
            *header,
            "NODE_COORD_SECTION",
            *(f"{i} {0 if i == 1 else (-1) ** i} 0" for i in nodes),
            "TIME_WINDOW_SECTION",
            *(f"{i} 0 10000" for i in nodes),
            "DEMAND_SECTION",
            *(f"{i} 1" for i in nodes),
            "DEPOT_SECTION",
            "1",
        ]
    )
    return {"name": name, "raw": raw, "sha256": sha256(raw.encode()).hexdigest()}


def _files(search):
    return {
        "algorithm.py": search,
        "operators.py": """def partition(ids):
    return [ids[::2], ids[1::2]]
""",
        "policy.py": "LIMIT = 1",
        # Protected files are ignored by the runner and never staged.
        "judge.py": "raise RuntimeError('must not load user judge')",
    }


_SEARCH = """import operators
from policy import LIMIT

class Strategy:
    def routes(self, ids):
        return operators.partition(ids)

def search(parsed, publish, elapsed, seed, vehicle_cap):
    assert vehicle_cap == LIMIT
    ids = list(range(1, len(parsed[1])))
    publish([ids])
    publish(Strategy().routes(ids))
    publish([ids[:-1] + ids[:1]])
    return {"iterations": 3, "unregistered": 42}
"""


@_macos
def test_isolated_cross_module_search_keeps_compliant_best_and_replays():
    runner.check_environment()
    case = _case()
    result = runner.solve(case, _files(_SEARCH), vehicle_cap=1)
    assert result["valid"], result
    assert result["vehicles"] == 1
    assert result["observed"]["vehicles"] == 2
    assert result["observed"]["distance"] < result["distance"]
    assert result["profile"] == {"iterations": 3}
    assert len(runner._decode_evidence(result["evidence"]["routes"])) == 2
    assert runner.replay_row(case, result, vehicle_cap=1) == result
    assert "seed" not in result["evidence"]
    tampered = deepcopy(result)
    tampered["observed"]["distance"] = 0
    with pytest.raises(ValueError, match="复核"):
        runner.replay_row(case, tampered, vehicle_cap=1)
    tampered = deepcopy(result)
    tampered["evidence"]["routes"] = result["evidence"]["routes"][:-4]
    with pytest.raises(ValueError, match="证据"):
        runner.replay_row(case, tampered, vehicle_cap=1)


@_macos
def test_isolated_search_uses_the_bound_random_seed():
    source = """from random import Random

def search(parsed, publish, elapsed, seed, vehicle_cap):
    ids = list(range(1, len(parsed[1])))
    Random(seed).shuffle(ids)
    publish([ids])
    return {}
"""
    case = _case()
    for seed in (7, 79):
        expected_route = list(range(1, 1001))
        Random(seed).shuffle(expected_route)
        result = runner.solve(case, _files(source), vehicle_cap=1, seed=seed)
        assert result["routes"] == [expected_route]
        assert result["observation"]["seed"] == result["evidence"]["seed"] == seed
        assert runner.replay_row(case, result, vehicle_cap=1, seed=seed) == result
        with pytest.raises(ValueError, match="种子不符"):
            runner.replay_row(case, result, vehicle_cap=1)


def test_timeout_evidence_is_bound_to_a_seed(monkeypatch):
    monkeypatch.setattr(runner, "_run", lambda *_: ([], "timeout", 0))
    case = _case()
    result = runner.solve(case, _files(_SEARCH), seed=17)
    assert result["error"] == "timeout"
    assert result["evidence"] == {
        "routes": runner._encode_evidence([]),
        "status": "timeout",
        "seed": 17,
    }
    assert runner.replay_row(case, result, seed=17) == result
    with pytest.raises(ValueError, match="种子不符"):
        runner.replay_row(case, result, seed=18)


@pytest.mark.parametrize("seed", [True, -1, 2**64, "42"])
def test_rejects_invalid_seed(seed):
    with pytest.raises(ValueError, match="64 位"):
        runner.solve(_case(), _files(_SEARCH), seed=seed)
    with pytest.raises(ValueError, match="64 位"):
        runner.replay_row(_case(), {}, seed=seed)


@_macos
def test_only_over_cap_solution_retained_as_evidence_for_business_gate():
    source = _SEARCH.replace("    publish([ids])\n", "")
    case = _case()
    result = runner.solve(case, _files(source), vehicle_cap=1)
    assert result["valid"]
    assert result["vehicles"] == 2
    assert runner.replay_row(case, result, vehicle_cap=1) == result


@_macos
def test_timeout_counts_module_initialization_and_keeps_on_time_solution(monkeypatch):
    # The actual five-second path is also exercised on the public development
    # case. Shorten this deadline while keeping the same child and I/O paths.
    monkeypatch.setattr(runner, "_LIMIT_NS", 250_000_000)
    source = _SEARCH.replace(
        "    return {", "    while elapsed() < 6:\n        pass\n    return {"
    )
    now = monotonic()
    result = runner.solve(_case(), _files(source), vehicle_cap=1)
    assert monotonic() - now < 2
    assert result["valid"] and result["vehicles"] == 1
    assert result["evidence"]["status"] == "timeout"
    assert result["runtime_ns"] == 250_000_000
    assert 0 < result["elapsed_ns"] < result["runtime_ns"]
    source = "while True:\n    pass\n" + _SEARCH
    result = runner.solve(_case(), _files(source), vehicle_cap=1)
    assert result["error"] == "timeout"
    assert result["elapsed_ns"] == 0


@_macos
def test_short_overall_budget_does_not_score_truncated_case():
    result = runner.solve(
        _case(), _files(_SEARCH), vehicle_cap=1, deadline=monotonic() + 4
    )
    assert result["error"] == "timeout"
    assert result["runtime_ns"] == 0


@_macos
def test_invalid_route_does_not_score_or_disappear_from_replay():
    source = _SEARCH.replace("    publish([ids])\n", "").replace(
        "    publish(Strategy().routes(ids))\n", ""
    )
    case = _case()
    result = runner.solve(case, _files(source), vehicle_cap=1)
    assert not result["valid"]
    assert result["feedback"] == "客户重复或越界"
    assert runner.replay_row(case, result, vehicle_cap=1) == result


@pytest.mark.parametrize(
    "source",
    [
        "import os",
        "from operator import attrgetter",
        "answer = f.__globals__",
        "answer = 123456789012345678901234567890",
        "answer = [" + "1," * 400 + "]",
    ],
)
def test_validate_blocks_unapproved_modules_introspection_and_embedded_tables(source):
    with pytest.raises(ValueError):
        runner.validate(_files(source))
