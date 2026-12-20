"""A frozen snapshot plus one immutable, Git-checked version per measured proposal."""

import difflib
import io
import json
import re
import zipfile
from pathlib import Path

from algo_rsi.custom.audit import git
from algo_rsi.experiment.records import digest, save

from .scope import check, path, tree

BUNDLED = Path(__file__).resolve().parents[2] / "evidence" / "projects"
ID = re.compile(r"[0-9a-f]{32}")


def changed(files, config):
    return {k: files[k] for k in sorted({path(t) for t in config["targets"]})}


def difference(before, after):
    lines = []
    for name in sorted(after):
        if before[name] == after[name]:
            continue
        for line in difflib.unified_diff(
            io.StringIO(before[name], newline="").readlines(),
            io.StringIO(after[name], newline="").readlines(),
            fromfile="a/" + name,
            tofile="b/" + name,
        ):
            lines.append(
                line
                if line.endswith(("\r", "\n"))
                else line + "\n\\ No newline at end of file\n"
            )
    return "".join(lines)


def commit(folder, label, sources, parent=None):
    repo = folder / "versions"
    if parent is None:
        repo.mkdir(mode=0o700)
        git(folder, "init", "-q")
    else:
        git(folder, "switch", "-q", "--detach", parent)
    for name, text in sources.items():
        dest = repo / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(text.encode())
    git(folder, "add", "--", *sorted(sources))
    git(
        folder,
        "-c",
        "user.name=Algo RSI",
        "-c",
        "user.email=local@example.invalid",
        "commit",
        "-qm",
        label,
    )
    sha = git(folder, "rev-parse", "HEAD").strip()
    verify_commit(folder, sha, sources, parent)
    return sha


def verify_commit(folder, sha, sources, parent):
    check(isinstance(sha, str) and re.fullmatch("[a-f0-9]{40}", sha))
    check(
        git(folder, "rev-list", "--parents", "-1", sha).split()
        == [sha] + ([parent] if parent else [])
    )
    check(
        sorted(
            git(folder, "ls-tree", "-rz", "--name-only", sha).rstrip("\0").split("\0")
        )
        == sorted(sources)
    )
    for name, text in sources.items():
        check(
            git(folder, "show", sha + ":" + name) == text,
            "项目试写结果与授权代码不一致",
        )


def raw(folder, name):
    p = folder / name
    check(not p.is_symlink() and p.is_file(), "记录缺失")
    return json.loads(p.read_bytes())


def store(folder, record):
    save(folder / "record.json", record | {"digest": digest(record)})


def load(folder):
    record = raw(folder, "record.json")
    check(
        record.pop("digest", None) == digest(record) and record["id"] == folder.name,
        "实验记录发生变化",
    )
    return record


def select(folder, record, pick):
    check(
        isinstance(pick, str) and re.fullmatch("P[0-9]{2,4}", pick), "请选择有效的版本"
    )
    if pick == "P00":
        key = record["initial"]
    else:
        row = next(
            (
                e
                for e in record["events"]
                if e["id"] == pick and e["phase"] == "finished"
            ),
            None,
        )
        check(row, "该版本尚未完成")
        key = row["detailHash"]
    version = raw(folder, pick + ".json")
    check(digest(version) == key, "版本内容发生变化")
    return version


def snapshot(folder, record):
    files = tree(raw(folder, "snapshot.json"))
    check(digest(files) == record["snapshot"], "项目快照已变化")
    return files


def delivery_files(files, config):
    """Reimport the exact experiment definition, with fresh dependency consent."""
    config = {key: value for key, value in config.items() if key != "environment"}
    original = json.loads(files.get("rsi.json", "{}"))
    if "schemaVersion" in original:
        config["schemaVersion"] = 1
    if original == config:
        return tree(files)
    manifest = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    return tree(files | {"rsi.json": manifest})


def download(folder, record, pick):
    version = select(folder, record, pick)
    check(version["sha"] and version["sources"], "本轮没有生成可用代码")
    files = snapshot(folder, record)
    check(version["sources"].keys() == changed(files, record["config"]).keys())
    sources = files | version["sources"]
    try:
        files = delivery_files(sources, record["config"])
    except ValueError:
        # Old snapshots may fill the project limit without a manifest. New
        # searches reserve its space at preflight and in the search worker.
        if "rsi.json" in sources:
            raise
        files = tree(sources)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in sorted(files.items()):
            z.writestr(name, text.encode())
    return output.getvalue()
