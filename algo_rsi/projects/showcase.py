"""Display-only public projections. No snapshot, model context or search inputs."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from algo_rsi.experiment.records import digest

from . import history, intake, quickstart
from .scope import check

# Publication order and digests of the reviewed, redacted records. Each record
# pins its projected version details (source files and direct-parent Diff).
_PUBLIC = {
    "874af9a4775b4f4589d805552bf53d9b": "5a9d9f1080d1e3153d1730434eb4d90931cdfbf2e28fb45c0d02540d723e6227",
    "69669424caa248d19a80af7c6ba2b256": "90736a1887abbb3be53f9e924b009e873e2f9963cff257323c372ab897c17fc8",
}
RANK = {key: index for index, key in enumerate(_PUBLIC, 1)}


def root():
    # Keep these out of normal journal discovery and holdout reuse accounting.
    return history.BUNDLED.parent / "showcase-v1"


def load(folder):
    check(folder.name in _PUBLIC and folder.parent == root())
    check(not folder.is_symlink() and not folder.parent.is_symlink())
    record = history.load(folder)
    check(digest(record) == _PUBLIC[folder.name], "公开展示包已变更")
    return record


_STARTERS = {
    "874af9a4775b4f4589d805552bf53d9b": "circle-packing",
    "69669424caa248d19a80af7c6ba2b256": "vrptw",
}


def starter(key):
    folder = root() / key
    record = load(folder)
    check(record["status"] == "completed")
    files, budget = quickstart.published(_STARTERS[key])
    config = intake.inspect(files)["config"]
    initial = history.select(folder, record, "P00")
    check(history.changed(files, config) == initial["sources"])
    strategy = {"iterations": budget["limit"], **budget["strategy"]}
    check(record["limit"] == budget["limit"] and record["strategy"] == strategy)
    # Never pass the replay, its report, or later versions to the new draft.
    return {
        "config": config,
        "strategy": strategy,
        "limit": budget["limit"],
        "status": "completed",
    }, files


def read(path, key, query):
    folder = root() / key
    record = load(folder)
    if path == "run":
        return record
    version = history.select(folder, record, query["pick"][0])
    if path == "version":
        return version
    check(path == "download" and version["sources"], "没有可供下载的算法代码")
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, source in version["sources"].items():
            archive.writestr(name, source.encode())
    return output.getvalue()
