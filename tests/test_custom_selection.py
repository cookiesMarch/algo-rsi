import json
from pathlib import Path

import pytest

from algo_rsi.custom import workspace as custom
from algo_rsi.custom.audit import load, save, verify
from algo_rsi.server import Workspace


def test_original_custom_replay(monkeypatch):
    monkeypatch.setenv("ALGO_RSI_PROPOSAL_MODELS", "invalid")
    assert verify(Path("evidence/custom")) == {"verified": True}


def test_split_and_examples():
    sample = custom.samples()["sample"]
    plan = custom.create(sample, "one")
    assert plan["testCount"] == 3
    with pytest.raises(ValueError, match="重合"):
        custom.create(dict(sample, testText=sample["text"]), "two")
    another = custom.create(
        dict(sample, testText=sample["testText"].replace("15", "16")), "three"
    )
    assert another["token"] != plan["token"]
    assert another["baseline"] == plan["baseline"]


@pytest.mark.parametrize(
    "case", ["pass", "loss", "quota", "absent", "no_winner", "runtime"]
)
def test_holdout_delivery(case, tmp_path, monkeypatch):
    app = Workspace(tmp_path / "repo", tmp_path / "records", None)
    inputs = custom.samples()["sample"]
    if case == "absent":
        del inputs["testText"], inputs["testFormat"]
    if case == "runtime":
        inputs["evaluator"] = (
            "def evaluate(case, result):\n    return abs(result-case['c']) / (case['lo'] + 2)\n"
        )
        inputs["testText"] = "a,b,c,wa,wb,wc,lo,hi\n1,4,4,1,1,4,-2,7\n"
    if case == "loss":
        inputs["testText"] = (
            "a,b,c,wa,wb,wc,lo,hi\n3,3,5,4,1,1,0,10\n1,8,9,1,2,4,0,10\n"
        )
    plan = app.write("/api/custom/plan", inputs)
    source = "def solve(case):\n    return min(case['hi'], case['c'])\n"
    if case == "no_winner":
        source = "def solve(case):\n    return case['lo']\n"

    def stub(**args):
        assert len(args["cases"]) == 4
        assert "testText" not in args
        from hashlib import sha256

        from algo_rsi.agent import routing
        from algo_rsi.custom import engine

        best, best_score, code = "P00", 128, inputs["algorithm"]
        best_score = args["baseline"]["score"]
        feedback = []
        for n in (1, 2):
            candidate = (
                source if n == 1 else "def solve(case):\n    return case['lo'] + 0\n"
            )
            key = f"P0{n}"
            parent = best
            requested = routing.pick(args["model_policy"], n)
            args["emit"](
                {
                    "id": key,
                    "phase": "started",
                    "parent": parent,
                    "requestedModel": requested,
                }
            )
            prompt = engine.build_prompt(
                description=args["description"],
                goal=args["goal"],
                direction="min",
                source=code,
                parent=parent,
                parent_score=best_score,
                id=key,
                remaining=3 - n,
                feedback=feedback,
                policy=args["policy"],
                read_only=args["read_only"],
            )
            result = custom.runtime.evaluate(
                candidate, inputs["evaluator"], args["cases"]
            )
            prior = best_score
            response = {"hypothesis": "测试", "source": candidate}
            receipt = {
                "status": "ok",
                "response": response,
                "response_text": json.dumps(response),
                "prompt": prompt,
                "prompt_sha256": sha256(prompt.encode()).hexdigest(),
                "requested_model": requested,
                "model": None,
                "usage": None,
                "elapsed_ms": 0,
            }
            verdict = "tie" if result["score"] == best_score else "rejected"
            if n == 2 and case == "quota":
                receipt.update(status="quota", response=None, response_text=None)
                candidate, result, verdict = None, None, "quota"
            elif result["score"] < best_score:
                best, best_score, code = key, result["score"], candidate
                verdict = "promoted"
            event = {
                "id": key,
                "phase": "finished",
                "requestedModel": requested,
                "parent": parent,
                "source": candidate,
                "receipt": receipt,
                "evaluation": result,
                "verdict": verdict,
                "best": best,
                "feedback": feedback.copy(),
            }
            args["emit"](event)
            feedback.append(engine.feedback_for(event, prior))
        return code

    monkeypatch.setattr(custom, "evolve", stub)
    run = app.write(
        "/api/custom/start",
        {"ticket": plan["ticket"], "confirm": plan["token"], "consent": True},
    )
    app.uploads.worker.join(timeout=20)
    folder = app.uploads.root / run["id"]
    record = load(folder)
    expected = {
        "pass": "passed",
        "loss": "regression",
        "quota": "sealed",
        "absent": "not_provided",
        "no_winner": "sealed",
        "runtime": "failed",
    }[case]
    assert record["generalization"]["reason"] == expected
    assert record["selected"] == ("P01" if case == "pass" else "P00")
    assert record["status"] == ("blocked" if case == "quota" else "completed")
    assert verify(folder)["verified"]
    record["generalization"]["reason"] = "changed"
    save(folder, record)
    with pytest.raises(ValueError):
        verify(folder)
