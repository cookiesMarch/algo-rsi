"""Fixed offline fixture for the real scheduling and delivery path."""

import hashlib
import json
from dataclasses import dataclass

from algo_rsi.agent import build_prompt, decode_proposal
from algo_rsi.problems import DEFAULT, resolve
from algo_rsi.rules import RuleError, render_rule

WINNER = resolve(DEFAULT).adapter.FIXTURE_RULES[0]


@dataclass
class FixedAgent:
    rules: tuple | None = None
    limit: int = 4

    def propose(self, *, seen, **request):
        prompt = build_prompt(**request)
        scenario = request.get("scenario", DEFAULT)
        rules = (
            self.rules
            if self.rules is not None
            else resolve(scenario).adapter.FIXTURE_RULES
        )
        index = self.limit - request["remaining"]
        rule = rules[index] if index < len(rules) else None
        result = {
            "prompt": prompt,
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            "model": "fixture",
            "requested_model": None,
            "elapsed_ms": 0,
            "usage": None,
            "response": None,
            "response_text": None,
        }
        text = (
            json.dumps({"rule": rule, "hypothesis": "仅作工程测试。"})
            if rule is not None
            else "{"
        )
        try:
            response = decode_proposal(text, scenario=scenario, seen=seen)
        except RuleError as error:
            return dict(result, status=str(error))
        return dict(result, status="ok", response=response, response_text=text)


def main():
    import argparse
    from pathlib import Path

    from algo_rsi.delivery import Trials
    from algo_rsi.engine import search

    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default=DEFAULT)
    scenario = parser.parse_args().scenario
    adapter = resolve(scenario).adapter
    root = Path.cwd()
    base = adapter.project(root)["sha"]
    trials = Trials(root, base, scenario=scenario)
    baseline = trials.evaluate(base, adapter.BASELINE_RULE, adapter.DEV_SEEDS)
    events = []
    best = search(
        trials=trials, agent=FixedAgent(), baseline=baseline, emit=events.append
    )
    win, loss = [e for e in events[1::2] if e["trial"]]
    assert win["verdict"] == "promoted" and loss["verdict"] == "rejected"
    assert all(e["parent"] == best == win["trial"]["sha"] for e in events[2:])
    old_source = render_rule(adapter.BASELINE_RULE, scenario=scenario)
    for key, source in (("diff", win["trial"]["source"]), ("patch", old_source)):
        assert "-" + source.splitlines()[-1] in loss["trial"][key].splitlines()
    prompt = json.loads(loss["receipt"]["prompt"].splitlines()[-1])
    assert prompt["feedback"] == loss["feedback"]
    first, *errors = prompt["feedback"]
    assert first["id"] == "P01" and first["rule"] == adapter.FIXTURE_RULES[0]
    for key in trials.problem.metric_types:
        assert first["totals"][key] == [baseline[key], win["trial"]["evaluation"][key]]
    assert errors == [
        {"id": event["id"], "error": "invalid_response"} for event in events[3:-1:2]
    ]
    trials.check()
    print(
        json.dumps(
            {
                "mode": "fixture",
                "base": base,
                "best": best,
                "baseline": baseline,
                "events": events,
            },
            ensure_ascii=False,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
