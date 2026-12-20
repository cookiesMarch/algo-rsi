"""Additional local checks never rewrite the archived experiment."""

import json
from types import SimpleNamespace

import pytest

from algo_rsi.experiment.records import digest
from algo_rsi.projects import history, solution_review, workspace


@pytest.fixture
def archived(tmp_path):
    key = "32a8ed3cee64408787c85da44c5f2b09"
    folder = tmp_path / "projects" / key
    folder.mkdir(parents=True)
    for name in ("record.json", "snapshot.json", "P08.json"):
        (folder / name).write_bytes((history.BUNDLED / key / name).read_bytes())
    record = history.load(folder)
    best = next(e for e in record["events"] if e["id"] == record["best"])
    saved = {"valid": True, "score": 140, "value": 40}
    review = {
        "schema": 1,
        "id": key,
        "record": digest(record),
        "version": best["id"],
        "detailHash": best["detailHash"],
        "metric": "distance",
        "saved": saved,
        "recheck": saved.copy(),
        "rerun": {"valid": True, "score": 145, "value": 45},
    }
    path = tmp_path / "solution-reviews" / (key + ".json")
    path.parent.mkdir()
    return folder, path, review


def _store(path, review):
    path.write_text(json.dumps(review | {"digest": digest(review)}))


def test_only_matching_local_evidence_is_projected(tmp_path, archived):
    folder, path, review = archived
    api = workspace.Projects(SimpleNamespace(data=tmp_path), ValueError, [])
    query = {"id": [folder.name]}
    before = history.load(folder)
    _store(folder / path.name, review)
    original = api.read("run", query)
    assert "solutionReview" not in original
    _store(path, review)
    response = api.read("run", query)
    assert response.pop("solutionReview") == {
        "version": "P08",
        "metric": "distance",
        "saved": 40,
        "recheck": 40,
        "rerun": 45,
    }
    assert response == original
    assert history.load(folder) == before
    (folder / "P08.json").write_text("{}")
    assert "solutionReview" not in api.read("run", query)


@pytest.mark.parametrize(
    "change",
    [
        {"record": "a" * 64},
        {"version": "P01"},
        {"detailHash": "b" * 64},
        {"metric": "vehicles"},
        {"saved": {"valid": True, "score": 135, "value": 40}},
        {"recheck": {"valid": True, "score": 140, "value": 40.00000000000001}},
        {"recheck": {"valid": True, "score": 141, "value": 40}},
        {"rerun": {"valid": False, "score": 144, "value": 44}},
        {"rerun": {"valid": True, "score": 144, "value": True}},
    ],
)
def test_inconsistent_review_is_ignored(tmp_path, archived, change):
    folder, path, review = archived
    _store(path, review | change)
    assert solution_review.view(tmp_path, folder, history.load(folder)) is None


def test_malformed_review_is_optional(tmp_path, archived):
    folder, path, review = archived
    record = history.load(folder)
    _store(path, review)
    raw = path.read_text()
    for invalid in ("{", "[]", raw.replace("45}", "46}"), raw.replace("45}", "NaN}")):
        path.write_text(invalid)
        assert solution_review.view(tmp_path, folder, record) is None
    path.unlink()
    _store(folder / path.name, review)
    path.symlink_to(folder / path.name)
    assert solution_review.view(tmp_path, folder, record) is None
    path.unlink()
    path.parent.rmdir()
    path.parent.symlink_to(folder)
    assert solution_review.view(tmp_path, folder, record) is None
