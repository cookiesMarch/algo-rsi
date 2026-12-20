"""Product evidence is projected from the same frozen run used in the viewer."""

import io
import json
import os
import subprocess
import sys
import zipfile

import pytest

from algo_rsi import insights
from algo_rsi.projects import history, scope, task
from algo_rsi.server import Workspace

VRP = "32a8ed3cee64408787c85da44c5f2b09"


def test_overview_uses_the_same_frozen_version_in_both_columns(tmp_path):
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    record = app.read("/api/projects/run", {"id": [VRP]})
    assert len(record["routePoints"]) == 6
    original = history.snapshot(history.BUNDLED / VRP, record)
    assert (
        insights.route_points(original | {"judge.py": "# uses customer IDs"}, record)
        is None
    )
    assert "0.25 * depot_distance" in record["events"][7]["change"]["after"]
    assert "change" not in history.load(history.BUNDLED / VRP)["events"][7]
    subprocess.run(
        ["node", "--input-type=module"],
        check=True,
        text=True,
        timeout=10,
        input=r"""
        import assert from 'node:assert/strict'
        import {datasetResults,improvement,programList,statistics} from './web/exploration.js'
        import {versions,outcome} from './web/project-views.js'
        const record=JSON.parse(process.env.WALK)
        const rows=versions(record), winner=rows[8]
        const html=outcome(record,rows,winner,{})
        for (const s of ['+11.39%','+15.29%','−3.90 个百分点','开发集得分 156 → 140','P05 → P08 · 查看 Diff',
          '两组各 1 例','推荐 P08','冻结版 P08']) assert.ok(html.includes(s),s)
        assert.doesNotMatch(html,/0.25 \* depot_distance|预期 · 。/)
        const detail=outcome(record,rows,winner,JSON.parse(process.env.VERSION))
        assert.match(detail,/id="version-diff"[^]*0\.25 \* depot_distance/)
        const cells=detail.replace(/<[^>]*>/g,' ').replace(/\s+/g,' ')
        for(const s of ['主分 156 140 -16','distance 56 40 -16','waiting 0 2 +2']) assert.ok(cells.includes(s),s)
        assert.match(programList(record,rows,winner),/data-row="P10"[^]*同分/)
        assert.doesNotMatch(html,/undefined|NaN|Infinity/)
        const table=programList(record,rows,winner,'earliest','branch')
        assert.deepEqual([...table.matchAll(/data-row="(P[0-9]+)"/g)].map(m=>m[1]),['P00','P02','P05','P08'])
        for(const s of ['94.33 秒','94.51 秒','10.66 秒','75.08 秒'])
          assert.ok(statistics(record,rows).includes(s),s)
        const waiting={...record,createdAt:'2026-01-01',confirmedAt:record.createdAt}
        assert.match(statistics(waiting,rows),/94\.51 秒/)
        const missing={...record,createdAt:null,completedAt:null,elapsed:null}
        assert.doesNotMatch(statistics(missing,rows),/1970|NaN|undefined/)
        assert.equal(improvement(-4,-2,'max'),50)
        assert.equal(improvement(-4,-6,'min'),50)
        assert.equal(improvement(0,2,'max'),null)
        assert.equal(improvement(3,null,'min'),null)
        const files={inputs:{direction:'max'},frozen:'P01',baseline:{valid:true,score:-10},selected:'P00',
          generalization:{passed:false,reason:'regression',baseline:8,candidate:6}}
        const best={id:'P01',evaluation:{valid:true,score:-8}}
        const both=datasetResults(files,best,'开发最佳','独立复评未通过')
        for(const s of ['+20.00%','−25.00%','+45.00 个百分点','冻结版 P01']) assert.ok(both.includes(s))
        for(const edit of [{frozen:'P02'},{supplement:{}},{generalization:{reason:'sealed'}},
            {generalization:{reason:'invalid',baseline:5,candidate:0}},{baseline:{valid:true,score:0}}])
          assert.doesNotMatch(datasetResults({...files,...edit},best,'开发最佳','待核对'),/泛化差距/)
        """,
        env=os.environ.copy()
        | {
            "WALK": json.dumps(record, ensure_ascii=False),
            "VERSION": json.dumps(history.select(history.BUNDLED / VRP, record, "P08")),
        },
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS project runner required")
def test_real_archive_reimports_actual_recommendation():
    folder = history.BUNDLED / VRP
    record = history.load(folder)
    data = history.download(folder, record, record["selected"])
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = {name: z.read(name).decode() for name in z.namelist()}
    config = scope.inspect(files)["config"]
    assert task.score(files, config) == record["events"][7]["evaluation"]
    receipts = [
        history.select(folder, record, row["id"])["receipt"] for row in record["events"]
    ]
    assert sum(r["requested_model"] == "gpt-6.1-terra" for r in receipts) == 8
    assert sum(r["requested_model"] == "gpt-6.2-sol" for r in receipts) == 2
    assert all(r["model"] is None for r in receipts)


def test_ancestor_diff_is_preserved_without_promoting_sibling_or_trusting_tamper(tmp_path):
    from algo_rsi.experiment.records import digest

    def event(number, parent):
        key = f"P{number:02d}"
        detail = {"diff": f"-old\n+method_{key}"}
        (tmp_path / f"{key}.json").write_text(json.dumps(detail))
        return {
            "id": key,
            "parent": parent,
            "phase": "finished",
            "detailHash": digest(detail),
            "verdict": "rejected",
        }

    rows = [event(1, "P00"), event(2, "P00"), event(3, "P02"), event(4, "P03")]
    (tmp_path / "P03.json").write_text('{"diff":"+invented"}')
    insights.annotate({"best": "P04", "events": rows}, tmp_path, project=True)
    assert [e["id"] for e in rows if "change" in e] == ["P02", "P04"]
    assert rows[1]["change"]["after"] == "method_P02"
