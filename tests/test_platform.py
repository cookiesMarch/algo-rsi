"""The public registry and experiment API bind trusted code, never user paths."""

import pytest

from algo_rsi.experiment import prepare, run

pytest_plugins = ("test_delivery",)


def test_catalog_and_description_are_bound_to_confirmation(repo):
    from algo_rsi.problems import catalog

    entry = next(item for item in catalog() if item["id"] == "vrptw")
    assert entry["target"] == "vrptw/priority.py"
    assert entry["evaluator"] == "vrptw.adapter.evaluate"
    goal = entry["goal"]
    legacy = prepare(repo, goal)
    assert "description" not in legacy
    draft = prepare(repo, goal, scenario=entry["id"], description="周一配送")
    assert draft["token"] != legacy["token"]
    assert draft["description"] == "周一配送"
    with pytest.raises(ValueError, match="confirmation_required"):
        run(
            repo,
            repo.with_suffix(".run"),
            dict(draft, description="新任务"),
            confirm=draft["token"],
        )
    for scenario in ("../vrptw", "json", "", "vrptw.adapter", [], None):
        with pytest.raises(ValueError, match="unknown_scenario"):
            prepare(repo, goal, scenario=scenario)


def test_reject_committed_evaluator_drift_before_confirmation(repo):
    from test_delivery import git

    from algo_rsi.problems import resolve

    (repo / "vrptw/judge.py").write_text("pass\n")
    git(repo, "commit", "-qam", "changed registered evaluator")
    with pytest.raises(ValueError, match="incompatible_adapter"):
        prepare(repo, resolve("vrptw").adapter.GOAL)


def test_proposal_context_uses_only_registered_inputs():
    from algo_rsi.agent import build_prompt, decode_proposal
    from algo_rsi.rules import RuleError, render_rule

    request = {
        "parent": "a" * 40,
        "incumbent": "a" * 40,
        "remaining": 2,
        "feedback": [],
    }
    prompt = build_prompt(**request, scenario="vrptw", parent_rule="cost")
    assert render_rule("cost", scenario="vrptw").splitlines()[0] in prompt
    with pytest.raises(RuleError):
        decode_proposal('{"rule":"duration","hypothesis":"试验"}', scenario="vrptw")
    with pytest.raises(ValueError, match="unknown_scenario"):
        build_prompt(**request, scenario="os", parent_rule="cost")


def test_experiment_replays_with_its_description_and_evaluator(repo):
    import json

    from algo_rsi.experiment import verify
    from algo_rsi.problems import resolve

    draft = prepare(
        repo, resolve("vrptw").adapter.GOAL, description="未审查的描述", limit=1
    )
    folder = repo.with_suffix(".result")
    state = run(repo, folder, draft, confirm=draft["token"])
    assert state["events"][1]["verdict"] == "promoted"
    assert "未审查的描述" not in state["events"][1]["receipt"]["prompt"]
    assert verify(repo, folder) == state
    state["experiment"]["plan"]["scenario"] = "scheduling"
    (folder / "experiment.json").write_text(json.dumps(state["experiment"]))
    with pytest.raises(ValueError):
        verify(repo, folder)


def test_no_case_outside_declared_development_budget_can_enter_feedback():
    from algo_rsi.agent import build_prompt

    with pytest.raises(ValueError, match="invalid_case"):
        build_prompt(
            parent="a" * 40,
            incumbent="a" * 40,
            remaining=1,
            parent_rule="cost",
            feedback=[{"id": "P01", "reason": "tie", "case": "dev-1"}],
        )


def test_catalog_targets_use_their_own_registered_signature_and_metrics():
    from algo_rsi.agent import build_prompt
    from algo_rsi.problems import catalog, resolve
    from algo_rsi.rules import RuleError, render_rule

    for entry in catalog():
        scenario = entry["id"]
        adapter = resolve(scenario).adapter
        source = render_rule(adapter.BASELINE_RULE, scenario=scenario)
        assert source.startswith(adapter.SIGNATURE + "\n")
        if scenario == "scheduling":
            assert source.endswith("    return duration\n")
            with pytest.raises(RuleError):
                render_rule("demand", scenario=scenario)
            with pytest.raises(ValueError, match="invalid_metrics"):
                build_prompt(
                    parent="a" * 40,
                    incumbent="a" * 40,
                    remaining=1,
                    parent_rule="duration",
                    scenario=scenario,
                    feedback=[{"id": "P01", "reason": "tie", "vehicles": [1, 1]}],
                )


def test_delivery_rejects_uploads_instead_of_ignoring_custom_data(repo):
    from algo_rsi.problems import catalog, parse_dataset, resolve

    assert not next(row for row in catalog() if row["id"] == "vrptw")["datasetFormats"]
    with pytest.raises(ValueError, match="dataset"):
        parse_dataset("vrptw", "csv", "name,weight")
    with pytest.raises(ValueError, match="dataset"):
        prepare(repo, resolve("vrptw").adapter.GOAL, dataset=[])


def test_trial_cannot_bind_unregistered_development_data(repo):
    from test_delivery import git

    from algo_rsi.delivery import Trials

    with pytest.raises(ValueError, match="unsupported_dataset"):
        Trials(repo, git(repo, "rev-parse", "HEAD"), dataset=[{"name": "upload"}])


def test_uploaded_cases_feed_trials_but_never_prompts_or_holdout(repo):
    import json
    import shutil
    from pathlib import Path

    from test_delivery import git

    from algo_rsi.delivery import Trials
    from algo_rsi.experiment import verify
    from algo_rsi.problems import catalog, parse_dataset, resolve
    from algo_rsi.rules import render_rule

    if not any(item["id"] == "scheduling" for item in catalog()):
        pytest.skip("optional scheduling project is absent")
    adapter = resolve("scheduling").adapter
    # A disposable project with a real regression test, independent of this checkout's HEAD.
    (repo / "scheduling").mkdir()
    for path in Path("scheduling").glob("*.py"):
        shutil.copy(path, repo / path)
    (repo / adapter.TARGET).write_text(
        render_rule(adapter.BASELINE_RULE, scenario="scheduling")
    )
    (repo / "tests/test_scheduling.py").write_text(
        "from scheduling.priority import priority\n"
        "def test_rule(): assert isinstance(priority(1, 2, 3), (int, float))\n"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "registered scheduling project")
    csv = "name,id,duration,weight,due\n内部批次,1,2,1,6\n内部批次,2,3,3,7\n"
    dataset = parse_dataset("scheduling", "csv", csv)
    draft = prepare(repo, adapter.GOAL, scenario="scheduling", dataset=dataset)
    equivalent = parse_dataset("scheduling", "json", json.dumps(dataset))
    assert draft == prepare(
        repo, adapter.GOAL, scenario="scheduling", dataset=equivalent
    )
    assert draft["plan"]["budget"]["development"] == 1
    assert draft["plan"]["budget"]["totalJobs"] == 2
    folder = repo.with_suffix(".upload")
    equivalent[0]["jobs"][0]["duration"] = 9
    with pytest.raises(ValueError, match="confirmation_required"):
        run(repo, folder, dict(draft, dataset=equivalent), confirm=draft["token"])
    state = run(repo, folder, draft, confirm=draft["token"])
    assert state["baseline"]["weightedCompletion"] == 17
    first, second = state["events"][1::2]
    assert first["trial"]["evaluation"]["weightedCompletion"] == 14
    assert first["trial"]["evaluation"]["cases"][0]["instance"] == dataset[0]
    assert second["feedback"] == [first["feedbackOut"]]
    assert first["feedbackOut"]["totals"]["weightedCompletion"] == [17, 14]
    assert all(
        "内部批次" not in event["receipt"]["prompt"] for event in (first, second)
    )
    holdout = state["decision"]["holdout"]
    assert len(holdout["seeds"]) == 12
    assert "内部批次" not in json.dumps(holdout, ensure_ascii=False)
    assert verify(repo, folder) == state
    other = Trials(
        repo, draft["project"]["sha"], scenario="scheduling", dataset=equivalent
    )
    alternate = other.evaluate(
        other.base, adapter.BASELINE_RULE, other.development_seeds
    )
    # Job 2 now finishes first at 3, job 1 at 12. 3*3 + 12 = 21.
    assert alternate["weightedCompletion"] == 21
    state["experiment"]["dataset"] = equivalent
    (folder / "experiment.json").write_text(json.dumps(state["experiment"]))
    with pytest.raises(ValueError):
        verify(repo, folder)
