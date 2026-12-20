"""Run only the local, registered module."""

import json
import sys

from .adapter import evaluate
from .dataset import unique_fields


def main() -> None:
    request = json.load(sys.stdin, object_pairs_hook=unique_fields)
    if not (
        isinstance(request, dict)
        and request.keys() in ({"seeds"}, {"seeds", "dataset"})
        and ("dataset" not in request or isinstance(request["dataset"], list))
        and isinstance(request["seeds"], list)
    ):
        raise ValueError("只接受 seeds 列表和可选的 dataset 数组")
    json.dump(evaluate(**request), sys.stdout, ensure_ascii=False, allow_nan=False)
    print()


if __name__ == "__main__":
    main()
