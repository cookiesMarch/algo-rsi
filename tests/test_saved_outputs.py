import os
import sys
from pathlib import Path

import pytest

from algo_rsi.projects import intake, scope, task

PROJECT = Path(__file__).resolve().parents[1] / "examples/projects/circle"


@pytest.mark.skipif(
    sys.platform != "darwin" or os.uname().machine != "arm64",
    reason="approved numeric wheels require macOS arm64",
)
def test_saved_output_review_runs_fixed_judge_and_rejects_overlaps():
    files = scope.directory(PROJECT)
    config = intake.inspect(files)["config"]
    sample = {
        "artifacts": {
            "circles": [
                [0.1 + (i % 6) * 0.15, 0.1 + (i // 6) * 0.15, 0.01] for i in range(26)
            ]
        }
    }
    result = task.review_output(files, config, sample, "circles")
    assert result["valid"] and result["score"] == 0.26
    sample["artifacts"]["circles"][1] = sample["artifacts"]["circles"][0]
    assert not task.review_output(files, config, sample, "circles")["valid"]
    with pytest.raises(ValueError):
        task.review_output(files, config, {}, "circles")
