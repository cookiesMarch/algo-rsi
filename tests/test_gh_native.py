"""Focused admission and fixed evidence checks for native GH1000 trials."""

import pytest

from algo_rsi.projects import gh_native, gh_policy


@pytest.fixture
def policy():
    return (gh_policy._ROOT / "policy.py").read_text(encoding="utf-8")


def test_all_five_policy_regions_support_controlled_changes(policy):
    source = (
        policy.replace("history_length=300", "history_length=250")
        .replace(
            "if op.supports(data)",
            "if op.supports(data) and op.__name__ not in ('Relocate2',)",
        )
        .replace("stale == params.num_iters_no_improvement", "stale >= 5_000")
        .replace(
            "local_search(current, costs, exhaustive=False)",
            "local_search(best if stale > 500 else current, costs, exhaustive=stale % 7 == 0)",
        )
        .replace(
            "candidate_cost < current_cost",
            "candidate_cost < current_cost * 1.001 and stale > 20",
        )
    )
    gh_policy.validate(source)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("callbacks=observer", "callbacks=None"),
        ("num_neighbours=50", "num_neighbours=1000"),
        ("history_length=300", "history_length=True"),
        ("return SolveParams", "observer.start = 0\n    return SolveParams"),
        ("num_neighbours=50", "num_neighbours=__import__('os').getpid()"),
        ("def accept(", "@open('secret')\ndef accept("),
        ("if op.supports(data)", "if op.__dict__"),
        ("stale == params.num_iters_no_improvement", "params.__class__ == 3"),
        ("exhaustive=False", "exhaustive=local_search.__class__ == 1"),
        ("candidate_cost < history_cost", "candidate_cost < 2**10**9"),
    ],
)
def test_policy_rejects_changes_outside_expression_grammar(policy, old, new):
    assert old in policy
    with pytest.raises(ValueError):
        gh_policy.validate(policy.replace(old, new))


def test_evidence_requires_cutoff_and_matching_route_count():
    data = {
        "routes": [list(range(1, 1001))],
        "trace": [[5_000_000_000, 100, 1]],
        "elapsed_ns": 5_400_000_000,
        "iterations": 1234,
        "fixed_iterations": None,
        "seed": 42,
    }
    assert gh_native._validate_result(data) == data
    with pytest.raises(ValueError, match="时间轨迹"):
        gh_native._validate_result(data | {"trace": [[5_000_000_001, 100, 1]]})
    with pytest.raises(ValueError, match="一致"):
        gh_native._validate_result(data | {"trace": [[5_000_000_000, 100, 2]]})


def test_missing_runtime_configuration_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("RSI_GH1000_PYTHON", str(tmp_path / "missing"))
    with pytest.raises(gh_native.RunnerUnavailable):
        gh_native._command(tmp_path)


def test_startup_eof_stops_before_sending_candidate(monkeypatch):
    from algo_rsi.projects import runner

    calls = []

    def premature_exit(proc, request, deadline, role):
        calls.append(request)
        raise ValueError("模拟沙盒退出")

    monkeypatch.setattr(runner, "_exchange", premature_exit)
    with pytest.raises(gh_native.RunnerUnavailable, match="沙盒"):
        gh_native._run_process(None, {"raw": "a candidate case"})
    assert calls == [None]


@pytest.mark.parametrize(
    ("failure", "expected"),
    [(ValueError, ValueError), ("monitor", gh_native.RunnerUnavailable)],
)
def test_candidate_failure_is_distinct_from_monitor_failure(
    monkeypatch, failure, expected
):
    from algo_rsi.projects import runner

    calls = []

    def exchange(proc, request, deadline, role):
        calls.append(request)
        if request is None:
            return ["result", {"ready": True}]
        error = runner.MemoryMonitorUnavailable if failure == "monitor" else failure
        raise error("模拟运行中故障")

    monkeypatch.setattr(runner, "_exchange", exchange)
    request = {"raw": "a candidate case"}
    with pytest.raises(expected) as result:
        gh_native._run_process(None, request)
    assert type(result.value) is expected
    assert calls == [None, request]


def test_expired_deadline_rejects_launch():
    with pytest.raises(ValueError, match="总时间预算"):
        gh_native._run(None, None, deadline=0)


def test_absolute_deadline_is_forwarded_to_both_exchange_phases(monkeypatch):
    from algo_rsi.projects import runner

    calls = []

    def exchange(proc, request, deadline, role):
        calls.append(deadline)
        if request is not None:
            raise ValueError("模拟候选超时")
        return ["result", {"ready": True}]

    monkeypatch.setattr(gh_native, "monotonic", lambda: 12)
    monkeypatch.setattr(runner, "_exchange", exchange)
    with pytest.raises(ValueError, match="候选超时"):
        gh_native._run_process(None, {}, deadline=13)
    assert calls == [13, 13]


@pytest.mark.parametrize("changed", ["solver.py", "policy.py"])
def test_pinned_pyvrp_sources_reject_drift_before_staging(
    monkeypatch, tmp_path, changed
):
    for name in ("solver.py", "policy.py"):
        data = (gh_policy._ROOT / name).read_bytes()
        (tmp_path / name).write_bytes(data + (b"\n" if name == changed else b""))
    monkeypatch.setattr(gh_policy, "_ROOT", tmp_path)

    def no_sandbox(*args, **kwargs):
        pytest.fail("changed source reached the sandbox")

    monkeypatch.setattr(gh_native, "_run_sandbox", no_sandbox)
    with pytest.raises(gh_native.RunnerUnavailable, match=rf"源码摘要不符.*{changed}"):
        gh_native._run(None, None)


def test_pyvrp_stages_checked_text_and_allows_validated_candidate(monkeypatch, policy):
    solver = (gh_policy._ROOT / "solver.py").read_bytes().decode("utf-8")
    candidate = policy.replace("history_length=300", "history_length=250")
    assert candidate != policy
    gh_policy.validate(candidate)
    staged = []

    def capture(request, files, sandbox_command, *, deadline):
        staged.append(files)

    monkeypatch.setattr(gh_native, "_run_sandbox", capture)
    gh_native._run(None, None)
    gh_native._run({}, candidate)
    assert staged == [
        {"solver.py": solver, "policy.py": policy},
        {"solver.py": solver, "policy.py": candidate},
    ]
