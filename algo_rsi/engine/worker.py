"""OpenEvolve model and evaluator hooks. Only JSON crosses the attempt boundary."""

import hashlib
import json
from pathlib import Path

from algo_rsi.agent import build_prompt, decode_proposal
from algo_rsi.delivery import RegressionFailed, Trials
from algo_rsi.rules import render_rule


def write(path: Path, data: object) -> None:
    with path.open("x") as handle:
        json.dump(data, handle, allow_nan=False)


class Client:
    def __init__(self, config, *, folder, agent):
        self.folder = folder
        self.agent = agent

    async def generate_with_context(
        self, system_message: str, messages: list, **kwargs
    ) -> str | None:
        grant = json.loads((self.folder / "grant.json").read_text())
        path = self.folder / grant["id"]
        request = grant["request"]
        scenario = request["scenario"]
        source = render_rule(request["parent_rule"], scenario=scenario)
        if messages != [{"role": "user", "content": source}]:
            raise ValueError("stale_parent")
        prompt = build_prompt(**request)
        # File creation is exclusive. Even a repeated worker task cannot spend this grant twice.
        write(path / "started.json", grant["id"])
        receipt = self.agent.propose(**request, seen=grant["seen"])
        if (
            receipt["prompt"] != prompt
            or receipt["prompt_sha256"] != hashlib.sha256(prompt.encode()).hexdigest()
        ):
            raise ValueError("prompt_mismatch")
        write(path / "receipt.json", receipt)
        if receipt["status"] != "ok":
            return None
        response = decode_proposal(
            receipt["response_text"], seen=grant["seen"], scenario=scenario
        )
        if receipt["response"] != response:
            raise ValueError("response_mismatch")
        return render_rule(response["rule"], scenario=scenario)


def evaluate(program_path: str, *, directory: str) -> dict:
    folder = Path(directory)
    grant = json.loads((folder / "grant.json").read_text())
    path = folder / grant["id"]
    request = grant["request"]
    receipt = json.loads((path / "receipt.json").read_text())
    rule = receipt["response"]["rule"]
    trials = Trials(
        grant["root"],
        grant["base"],
        scenario=request["scenario"],
        dataset=grant["dataset"],
    )
    if (
        Path(program_path).read_bytes()
        != render_rule(rule, scenario=trials.problem.id).encode()
    ):
        raise ValueError("source_drift")
    try:
        result = trials.trial(
            request["parent"], request["parent_rule"], rule, seen=grant["seen"]
        )
    except RegressionFailed as error:
        write(
            path / "failure.json",
            {"verdict": str(error), "regression": error.regression},
        )
        return {"error": str(error)}
    except ValueError as error:
        status = "source_drift" if str(error) == "source_drift" else "evaluation_failed"
        write(path / "failure.json", {"verdict": status})
        return {"error": status}
    write(path / "trial.json", result)
    # Only compare against the current elite, never scalarize the raw objectives.
    return {
        "combined_score": grant["rank"]
        - trials.problem.adapter.compare(result["evaluation"], grant["before"])
    }
