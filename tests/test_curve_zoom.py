"""Check the full experiment timeline and branch controls without model calls."""

import subprocess
from pathlib import Path


def test_curve_and_tree():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {chart} from './web/curve.js'
        import {lineage} from './web/lineage.js'
        const baseline={score:230000,valid:true,metrics:{distance:230000}}
        const record={id:'B',baseline,study:{kind:'pyvrp',objective:'totalDistance'},
          config:{direction:'min'},elapsed:3600,createdAt:0,completedAt:3700000}
        const rows=[{id:'P00',best:'P00',evaluation:baseline},
          {id:'P01',parent:'P00',elapsed:63,best:'P00',evaluation:{valid:false}},
          {id:'P02',parent:'P00',elapsed:302,best:'P02',evaluation:{score:224111.5,valid:true}}]
        const html=chart(rows,rows[2],record)
        assert.match(html,/配送总距离 · 越低越好/)
        assert.match(html,/00:00 – 60:00/)
        assert.match(html,/M0 [\d.]+H83\.888[\d.]*V[\d.]+H1000/)
        assert.match(html,/224,111.5/)
        assert.match(html,/未计分/)
        assert.equal((html.match(/data-pick=/g)||[]).length,3)
        assert.match(html,/data-plot="overview"/)
        assert.doesNotMatch(html,/NaN|Infinity|undefined/)
        const newALNS=chart(rows,rows[2],{...record,id:'C',study:{...record.study,kind:'alns'}})
        assert.match(newALNS,/配送总距离 · 越低越好/)
        for(const kind of ['pyvrp','alns']) {
          const old=chart(rows.map(r=>({...r,elapsed:null})),rows[1],
            {...record,id:'old-'+kind,study:{kind},config:{direction:'max'}})
          assert.match(old,/平均逐例距离改善率（%） · 越高越好/)
          assert.match(old,/P00 – P02/)
          assert.match(old,/data-unit="%"/)
        }
        const live=chart(rows,rows[2],{...record,elapsed:60})
        assert.match(live,/00:00 – 05:02/)
        const initial=chart(rows.slice(0,1),rows[0],record)
        assert.match(initial,/00:00 – 60:00/)
        assert.doesNotMatch(initial,/NaN|Infinity|undefined/)
        const incomplete=chart([...rows,{id:'P03',phase:'incomplete'}],rows[2],record)
        assert.match(incomplete,/00:00 – 60:00/)
        assert.equal((incomplete.match(/data-pick=/g)||[]).length,3)
        const tree=lineage(rows,rows[2],'min')
        for (const action of ['in','out','fit','focus']) assert.ok(tree.includes('data-tree="'+action+'"'))
        """,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )
