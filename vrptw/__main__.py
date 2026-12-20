"""Run only the installed worktree's priority. The request supplies seeds, never code."""

import json
import sys

from .adapter import evaluate


def main() -> None:
    request = json.load(sys.stdin)
    if (
        not isinstance(request, dict)
        or set(request) != {"seeds"}
        or not isinstance(request["seeds"], list)
    ):
        raise ValueError("只接受 seeds 列表")
    result = evaluate(request["seeds"])
    json.dump(result, sys.stdout, ensure_ascii=False, allow_nan=False)
    print()


if __name__ == "__main__":
    main()
