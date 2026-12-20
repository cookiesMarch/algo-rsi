import pytest

from algo_rsi.projects.scope import apply, inspect, preview, validate

BASE = {
    "pkg/a.py": "def solve(x):\n    # EVOLVE-BLOCK-START: a\n    y = x\n    # EVOLVE-BLOCK-END: a\n    return y\n",
    "b.py": "# EVOLVE-BLOCK-START b\na = 1\n# EVOLVE-BLOCK-END\n",
    "score.py": "def evaluate(run, data):\n    return {}\n",
    "dev.json": "[1]",
    "test.json": "[2]",
}
A = "pkg/a.py#block:a"
B = "b.py#block:b"


def config():
    meta = inspect(BASE)
    return meta["config"] | {
        "title": "t",
        "description": "d",
        "goal": "g",
        "targets": [A, B],
        "entry": "pkg/a.py:solve",
        "evaluator": "score.py:evaluate",
        "development": "dev.json",
        "test": "test.json",
    }


def test_scoped_change():
    c = config()
    validate(BASE, c)
    edits = {A: "    y = x * 2\n", B: "a = 2\n"}
    result = apply(BASE, c, edits)
    assert preview(result, c) == edits
    assert result["score.py"] == BASE["score.py"]
    assert BASE["b.py"] != result["b.py"]
    for bad in [
        {"score.py#module": "pass\n"},
        {A: "    invalid:\n"},
        {A: "    pass\n# EVOLVE-BLOCK-END: a\n"},
    ]:
        with pytest.raises(ValueError):
            apply(BASE, c, bad)


@pytest.mark.parametrize(
    "targets",
    [
        [A, A],
        [A, "pkg/a.py#function:solve"],
        ["score.py#module"],
        ["test.json#module"],
        [],
    ],
)
def test_reject_unsafe_scope(targets):
    with pytest.raises(ValueError):
        validate(BASE, config() | {"targets": targets})


@pytest.mark.parametrize(
    "name",
    [
        "../x.py",
        "/x.py",
        ".env",
        "foo/.git/index",
        "x.py:evil",
        "pkg/A.py",
        "foo\\x.py",
        "a/.env.py",
    ],
)
def test_paths(name):
    with pytest.raises(ValueError):
        inspect(BASE | {name: "pass"})


def test_top_level_function_and_module():
    c = config() | {"targets": ["pkg/a.py#function:solve", "b.py#module"]}
    edits = {
        "pkg/a.py#function:solve": "def solve(x):\n    return 0\n",
        "b.py#module": "value = 4\n",
    }
    assert preview(apply(BASE, c, edits), c) == edits
    with pytest.raises(ValueError):
        apply(
            BASE,
            c,
            {
                "pkg/a.py#function:solve": edits["pkg/a.py#function:solve"]
                + "print(1)\n"
            },
        )


@pytest.mark.parametrize("mark", ["\f", "\u2028", "\x85"])
@pytest.mark.parametrize("eol", ["\r\n", "\n", "\r"])
def test_only_python_physical_lines_define_edits(mark, eol):
    cfg = config() | {"targets": ["pkg/a.py#function:solve"]}
    body = "def solve(x):" + eol + "    return x" + eol
    fixed = "# note" + mark + "separator" + eol + "CONTROL = 19" + eol
    files = BASE | {"pkg/a.py": fixed + body}
    assert preview(files, cfg) == {"pkg/a.py#function:solve": body}
    new = body.replace("return x", "return x+1")
    assert (
        apply(files, cfg, {"pkg/a.py#function:solve": new})["pkg/a.py"] == fixed + new
    )


def test_model_context_keeps_paths_private():
    from algo_rsi.projects import worker

    cfg = config()
    regions = preview(BASE, cfg)
    with pytest.raises(ValueError):
        worker.prompt(
            cfg,
            regions,
            {"feedback": [{"feedback": "file /Users/example/private.txt"}]},
        )
    with pytest.raises(ValueError):
        worker.prompt(cfg | {"goal": "from /home/example/tasks"}, regions, {})


def test_diff_separates_lines_without_final_newline():
    from algo_rsi.projects.history import difference

    text = difference({"x.py": "x=1"}, {"x.py": "x=2"})
    assert "-x=1\n" in text and "\n+x=2\n" in text


def test_preflight_validates_test_format_and_preserves_text_ids():
    from algo_rsi.projects import task

    files = {"d.csv": "id,n\n001,7\n", "t.csv": "id,n\n1,7\n"}
    task.disjoint(files, "d.csv", "t.csv")
    for text in ["id,n\n1\n", "id,id\n1,7\n", "id,n\n001,7\n"]:
        with pytest.raises(ValueError):
            task.disjoint(files | {"t.csv": text}, "d.csv", "t.csv")
    with pytest.raises(ValueError):
        task.disjoint(files | {"test.json": '{"x":NaN}'}, "d.csv", "test.json")


def test_disjoint_compares_numeric_ids_without_rounding():
    from algo_rsi.projects import task

    files = {"d.csv": "id\n9007199254740993\n", "t.json": '[{"id":9007199254740992}]'}
    task.disjoint(files, "d.csv", "t.json")
    for value in ["9007199254740993", "9007199254740993.0", "90071992547409930e-1"]:
        with pytest.raises(ValueError):
            task.disjoint(files | {"t.csv": "id\n" + value}, "d.csv", "t.csv")


def test_python_size_uses_project_budget_and_keeps_edit_boundaries(tmp_path):
    from algo_rsi.projects import scope, worker

    source = "# " + "字" * 360_000 + "\n" + BASE["pkg/a.py"]
    files = BASE | {"pkg/a.py": source}
    cfg = config() | {"targets": ["pkg/a.py#module", B]}
    for name, text in files.items():
        p = tmp_path / name
        p.parent.mkdir(exist_ok=True)
        p.write_text(text)
    assert scope.directory(tmp_path) == files
    regions = validate(files, cfg)
    assert regions["pkg/a.py#module"] == source
    assert "64 KiB" not in worker.prompt(cfg, regions, {})
    edited = apply(files, cfg, {"pkg/a.py#module": source + "# changed\n"})
    assert edited["pkg/a.py"].endswith("# changed\n")
    assert edited["score.py"] == BASE["score.py"]
    with pytest.raises(ValueError, match="1 MiB"):
        scope.tree(files | {"large.csv": "a" * (1024**2 + 1)})
    with pytest.raises(ValueError, match="4 MiB"):
        scope.tree(files | {"big.py": "#" * (4 * 1024**2)})
    with pytest.raises(ValueError, match="4 MiB"):
        apply(files, cfg, {B: "#" * (4 * 1024**2)})
