import json
from pathlib import Path

from algo_rsi import proposal_context
from algo_rsi.custom import audit
from algo_rsi.custom import worker as upload_worker
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.projects import scope, search, worker


def test_vrptw_next_stop_context_uses_immutable_surroundings(monkeypatch):
    files = scope.directory(Path("examples/projects/vrptw"))
    config = scope.inspect(files)["config"]
    key = "solver.py#block:next_stop"
    config.update(targets=[key], searchGuards={"vehicles": "min"})
    files["judge.py"] += "\n# evaluator_private\n"
    files["unrelated.py"] = "def unrelated_private():\n    return 781\n"
    files["solver.py"] += (
        '\ndef other(customer):\n    return priority(False, customer["private_field"], 0, 0)\n'
        "\ndef shadow(priority, private_arg):\n    return priority(private_arg)\n"
    )
    files["solver.py"] = files["solver.py"].replace(
        "    depot =", "    shadow(abs, 0)\n    depot ="
    )
    files["travel.py"] += (
        '\ndef other_dependency(case):\n    return case["private_dependency"]\n'
    )
    files["dev.json"] = files["dev.json"].replace(
        '"customers"', '"private_field": 781, "private_dependency": 781, "customers"'
    )
    baseline = {"valid": True, "score": 158, "metrics": {"vehicles": 2}}
    monkeypatch.setattr(search.task, "score", lambda *_: baseline)
    settings = PRESETS["quick"]

    legacy = search.prepare(files, config, settings, 2)
    plan = search.prepare(files, config, settings, 2, contextual=True)
    context = plan["proposalContext"]
    facts = context["regions"][key]
    assert (
        facts["enclosingFunction"]
        == "priority(first: bool, customer: dict, leg: int, start: int) -> float"
    )
    assert facts["indentation"] == {"spaces": 4, "tabs": 0}
    assert "priority(not route, customer, leg, start)" in facts["callers"][0]["use"]
    assert "min(choices)" in facts["callers"][0]["subsequentUse"]
    assert facts["dependencies"][0]["signature"] == "distance(a: dict, b: dict) -> int"
    assert context["searchGuards"] == {"vehicles": {"direction": "min", "baseline": 2}}
    customers = context["input"]["structure"]["customers"][0]
    assert customers["due"] == customers["x"] == customers["y"] == "int"
    assert len(facts["callers"]) == 1
    assert plan["preview"] == {key: '    return customer["due"]\n'}
    assert plan["token"] != legacy["token"]
    assert search.prepare(files, config, settings, 2, replay_record=plan) == plan
    assert search.prepare(files, config, settings, 2, replay_record=legacy) == legacy

    feedback = {
        "id": "P01",
        "verdict": "invalid_candidate",
        "score": None,
        "feedback": "raw_feedback",
    }
    payload = worker.prompt(
        config, plan["preview"], {"feedback": [feedback]}, read_only=context
    )
    assert not any(
        word in payload
        for word in (
            "evaluator_private",
            "judge.py",
            "test.json",
            "private",
            "781",
            "raw_feedback",
        )
    )
    assert (
        json.loads(payload.splitlines()[-1])["feedback"][0]["verdict"]
        == "invalid_candidate"
    )
    assert '"raw_feedback"' in worker.prompt(
        config, legacy["preview"], {"feedback": [feedback]}
    )


def test_upload_context_binds_only_code_referenced_development_shape():
    inputs = {
        "description": "Use input",
        "goal": "Minimize",
        "direction": "min",
        "algorithm": 'def solve(case):\n    return case["cost"]\n',
        "evaluator": "def evaluate(case, result):\n    return result\n",
        "format": "json",
        "text": '[{"cost": 781, "secret": "private_dev"}]',
        "testFormat": "json",
        "testText": '[{"cost": 123, "holdout": "private_test"}]',
        "limit": 2,
    }
    current = audit.create(inputs.copy(), "current", contextual=True)
    legacy = audit.create(inputs.copy(), "legacy")
    context = current["proposalContext"]
    assert context == proposal_context.upload(
        inputs["algorithm"], [{"cost": 1}], "json"
    )
    assert context["input"]["structure"] == [{"cost": "int"}]
    assert current["token"] != legacy["token"]
    assert (
        audit.create(inputs.copy(), "current", replay_record=current)["token"]
        == current["token"]
    )
    assert (
        audit.create(inputs.copy(), "legacy", replay_record=legacy)["token"]
        == legacy["token"]
    )
    kwargs = {
        "description": inputs["description"],
        "goal": inputs["goal"],
        "direction": "min",
        "source": inputs["algorithm"],
        "parent": "P00",
        "parent_score": 781,
        "id": "P01",
        "remaining": 2,
        "feedback": [],
    }
    prompt = upload_worker.build_prompt(**kwargs, read_only=context)
    assert not any(
        word in prompt for word in ("private_dev", "private_test", "holdout", "secret")
    )
    assert json.loads(prompt[prompt.index('{"description"') :])["readOnly"] == context
    assert '"readOnly"' not in upload_worker.build_prompt(**kwargs)


def test_project_import_paths_and_f_strings_exclude_unapproved_literals():
    key = "src/pkg/helper.py#block:cost"
    files = {
        "app/solver.py": (
            "from pkg.helper import priority\n"
            "from local_rules import extra\n"
            "def solve(payload):\n"
            '    return f"secret_label={priority(payload):secret_format}/{extra(payload)}"\n'
        ),
        "app/local_rules.py": 'def extra(payload):\n    return payload["app_field"]\n',
        "src/pkg/helper.py": (
            "def priority(payload):\n"
            "    # EVOLVE-BLOCK-START: cost\n"
            '    return payload["src_field"]\n'
            "    # EVOLVE-BLOCK-END: cost\n"
        ),
        "judge.py": "def evaluate(run, data):\n    return run(data)\n",
        "dev.json": '{"app_field": 1, "src_field": 3}',
    }
    config = scope.inspect(files)["config"] | {"targets": [key]}
    context = proposal_context.project(files, config, {})
    (caller,) = context["regions"][key]["callers"]
    assert caller["file"] == "app/solver.py"
    assert "priority(payload)" in caller["use"]
    assert "extra(payload)" in caller["use"]
    assert "secret_label" not in caller["use"]
    assert "secret_format" not in caller["use"]
    assert context["input"]["structure"] == {"app_field": "int", "src_field": "int"}


def test_selected_module_replays_first_four_callers_in_source_order():
    key = "helper.py#function:cost"
    files = {
        "helper.py": "def cost(x):\n    return x\n",
        "solver.py": (
            "from helper import cost\ndef solve(x):\n    return a(x)\n"
            + "".join(f"def {n}(x):\n    return cost(x)\n" for n in "abcdef")
        ),
        "judge.py": "def evaluate(run, data):\n    return run(data)\n",
        "dev.json": '{"x": 1}',
    }
    config = scope.inspect(files)["config"] | {"targets": [key, "solver.py#module"]}
    for _ in range(3):
        facts = proposal_context.project(files, config, {})["regions"][key]
        assert [caller["in"] for caller in facts["callers"]] == [
            "a(x)",
            "b(x)",
            "c(x)",
            "d(x)",
        ]
