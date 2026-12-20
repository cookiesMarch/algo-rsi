"""The published initial projects can be imported independently of replay."""

from pathlib import Path

import pytest

from algo_rsi.projects import frozen, gh_e, scope
from algo_rsi.server import Problem, Workspace

CIRCLE = "874af9a4775b4f4589d805552bf53d9b"
VRPTW = "69669424caa248d19a80af7c6ba2b256"


@pytest.fixture
def app(tmp_path):
    return Workspace(tmp_path / "repo", tmp_path / "data", None)


@pytest.mark.parametrize(
    ("folder", "run", "solve"),
    [("try-circle", CIRCLE, 200), ("gh1000-e", VRPTW, 5)],
)
def test_folders_import_public_p00_under_registered_execution(app, folder, run, solve):
    p00 = app.read("/api/projects/version", {"id": [run], "pick": ["P00"]})
    root = Path(__file__).resolve().parents[1] / "examples" / folder
    source = scope.directory(root)
    meta = app.write("/api/projects/inspect", {"files": source})
    cfg = meta["config"]
    assert {key: source[key] for key in p00["sources"]} == p00["sources"]
    assert not meta["intake"]["issues"]
    assert meta["fixedSeconds"] == solve
    assert meta["designerLocal"] and frozen.designer_local(source)
    with pytest.raises(Problem, match="受保护的评测规则") as caught:
        app.write("/api/assistant/prepare", {"files": source})
    assert caught.value.status == 400
    if folder == "try-circle":
        assert meta["intake"]["environment"]["dependencies"] == ["numpy==2.5.5"]
        assert set(source) == {
            "dev.json",
            "judge.py",
            "pyproject.toml",
            "rsi.json",
            "rsi-checks.json",
            "solver.py",
            "uv.lock",
        }
        assert "2.635983084919" not in cfg["description"] + cfg["goal"]
    else:
        gh_e.require_original(source, cfg)
        assert cfg["guards"] == cfg["searchGuards"]
        assert len(cfg["guards"]) == 6


def test_symlink_cannot_shadow_a_public_record(app, tmp_path):
    app.projects.root.mkdir(parents=True)
    external = tmp_path / "unchecked"
    external.mkdir()
    (app.projects.root / CIRCLE).symlink_to(external)
    replay = app.read("/api/projects/run", {"id": [CIRCLE]})
    assert replay["showcase"]
    assert any(r["id"] == CIRCLE and r["showcase"] for r in app.projects.summaries())
    with pytest.raises(Problem) as caught:
        app.write("/api/projects/inspect", {"reuse": CIRCLE})
    assert caught.value.status == 404
