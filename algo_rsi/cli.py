"""Local plan, experiment and evidence commands. No network on replay."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from algo_rsi.experiment import (
    prepare,
    review,
    run,
    snapshot,
    stop,
    suggest,
    verify,
    withdraw,
)
from algo_rsi.problems import DEFAULT, MAX_DATA_BYTES, parse_dataset, resolve


def _summary(state: dict) -> dict:
    exp, decision = state["experiment"], state["decision"]
    return {
        "runId": exp["runId"],
        "mode": exp["mode"],
        "status": state["status"],
        "attempts": state["attempts"],
        "best": state["best"],
        "reason": decision["reason"],
        "patchSha256": decision["patchSha256"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    for name in (
        "plan",
        "run",
        "snapshot",
        "stop",
        "suggest",
        "verify",
        "review",
        "withdraw",
    ):
        command = commands.add_parser(name)
        if name != "plan":
            command.add_argument("folder", type=Path)
        if name in ("plan", "run"):
            command.add_argument(
                "--mode", choices=("fixture", "codex"), default="fixture"
            )
            command.add_argument("--scenario", default=DEFAULT)
            command.add_argument("--description", default="")
            command.add_argument("--goal")
            command.add_argument(
                "--dataset-format",
                choices=("json", "csv"),
                help="从标准输入读取开发实例",
            )
            command.add_argument("--limit", type=int, default=4)
            command.add_argument("--policy", choices=("attempts",))
        if name in ("run", "review", "withdraw"):
            command.add_argument("--confirm", required=True)
        if name == "suggest":
            command.add_argument("text")
    args = parser.parse_args(argv)
    root = Path.cwd()
    action = args.action
    code = 0
    try:
        if action in ("plan", "run"):
            goal = (
                resolve(args.scenario).adapter.GOAL if args.goal is None else args.goal
            )
            dataset = None
            if args.dataset_format:
                text = sys.stdin.buffer.read(MAX_DATA_BYTES + 1).decode()
                dataset = parse_dataset(args.scenario, args.dataset_format, text)
            draft = prepare(
                root,
                goal,
                scenario=args.scenario,
                description=args.description,
                dataset=dataset,
                mode=args.mode,
                limit=args.limit,
                policy=args.policy,
            )
            if action == "plan":
                result = draft
                code = 0 if draft["plan"]["valid"] else 1
            else:
                result = _summary(run(root, args.folder, draft, confirm=args.confirm))
                code = 1 if result["status"] == "blocked" else 0
        elif action == "verify":
            result = _summary(verify(root, args.folder))
        elif action == "snapshot":
            result = snapshot(args.folder)
        elif action in ("review", "withdraw"):
            handler = review if action == "review" else withdraw
            result = handler(root, args.folder, confirm=args.confirm)
        else:
            if action == "suggest":
                suggest(args.folder, args.text)
            else:
                stop(args.folder)
            result = {"accepted": action}
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
