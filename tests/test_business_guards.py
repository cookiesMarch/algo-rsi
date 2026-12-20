"""The designer and preflight must describe the same effective metric protections."""

import subprocess
from pathlib import Path


def render(script):
    subprocess.run(
        ["node", "--input-type=module"],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
        text=True,
        input="""
        import assert from 'node:assert/strict'
        import {businessGuards,guardGroups} from './web/ui.js'
        import {intakeSummary} from './web/intake.js'
        import {rules,confirmation,prepared} from './web/preflight.js'
        const config={entry:'s.py:solve',evaluator:'j.py:evaluate',goal:'目标',description:'说明',
          direction:'min',development:'dev.json',test:'test.json',targets:['s.py#module']}
        const names=['z','a','b','c','d','e']
        const mapped=Object.fromEntries(names.map((key,i)=>[key,{scope:'instance',index:i+1,
          count:6,group:'trips',label:'车次',source:'评测器'}]))
        const meta={config,inspectionConfig:config,guardDefinitions:mapped}
        const guards=Object.fromEntries(names.map(k=>[k,'min']))
        const full={...config,guards,searchGuards:{...guards}}
        const visible=html=>html.split('<details')[0]
        """
        + script,
    )


def test_same_rule_before_and_after_preflight():
    render("""
        const html=businessGuards(full,meta)
        const mapping=businessGuards(full,meta,{view:'warnings'})
        assert.equal(mapping,'')
        assert.doesNotMatch(intakeSummary(meta,full),/保护指标映射/)
        assert.match(html,/保护指标映射/)
        assert.equal(guardGroups(full,meta).length,1)
        assert.match(visible(html),/搜索与独立复评均要求逐例车次不得超过原始算法/)
        assert.match(visible(html),/6 例/)
        assert.match(visible(html),/评测集.*测试集/)
        for(const name of names) assert.ok(html.includes('<code>'+name+'</code>'))
        assert.match(html,/评测器/)
        assert.ok(rules(full,meta).includes(html))
        const plan={...meta,config:full,limit:4,strategy:{iterations:4,islands:2,archive:3},
          baseline:{score:1,valid:true,metrics:{}}}
        for(const view of [confirmation,prepared]) assert.ok(view(plan).includes(html))
        assert.ok(intakeSummary(meta,full).includes(visible(html)))
        assert.equal(businessGuards(config,meta),'')
    """)


def test_partial_groups_mixed_directions_and_stage_exceptions():
    render("""
        const {z,...searchGuards}=guards
        const cfg={...full,searchGuards:{...searchGuards,e:'max'}}
        assert.equal(guardGroups(cfg,meta).length,3)
        const html=visible(businessGuards(cfg,meta))
        assert.doesNotMatch(html,/逐例车次/)
        assert.match(html,/实例 2、3、4、5/)
        assert.match(html,/仅独立复评.*实例 1、6/)
        assert.match(html,/仅搜索.*实例 6.*不得低于/)
        const different={...mapped,e:{...mapped.e,group:'other'}}
        assert.equal(guardGroups(full,{guardDefinitions:different}).length,2)
        const duplicate={...mapped,e:{...mapped.e,index:2}}
        assert.doesNotMatch(visible(businessGuards(full,{guardDefinitions:duplicate})),/逐例车次/)
        assert.doesNotMatch(visible(businessGuards({...full,evaluator:'elsewhere.py:f'},meta)),/车次/)
    """)


def test_only_holdout_and_no_holdout():
    render("""
        for(const [key,label] of [['lost','缺货总件数'],['peak_error','单点最大绝对误差']]){
          const meta={guardDefinitions:{[key]:{label,group:key,scope:'metric',source:'j.py'}}}
          const cfg={...config,guards:{[key]:'min'}}
          const text=visible(businessGuards(cfg,meta))
          assert.ok(text.includes(label))
          assert.match(text,/仅独立复评生效/)
          assert.match(text,/搜索阶段不限制/)
          const noTest={...cfg,test:''}
          assert.match(visible(businessGuards(noTest,meta)),/未生效/)
          assert.match(visible(businessGuards(noTest,meta,{view:'warnings'})),/未生效/)
          assert.doesNotMatch(visible(businessGuards(noTest,meta)),/仅独立复评生效/)
        }
    """)


def test_no_inferred_index_or_markup_from_keys_or_metadata():
    render("""
        const cfg={...config,searchGuards:{vehicles1:'min',vehicles2:'min',constructor:'max','<img>':'max'}}
        const text=businessGuards(cfg,meta)
        assert.doesNotMatch(text,/逐例|<img>|undefined/)
        assert.match(visible(text),/vehicles1.*vehicles2.*constructor.*&lt;img&gt;/)
        assert.match(visible(text),/待确认/)
        const warnings=businessGuards(cfg,meta,{view:'warnings'})
        assert.match(warnings,/待确认/)
        assert.doesNotMatch(warnings,/保护指标映射/)
        const dirty=businessGuards(full,{guardDefinitions:{...mapped,z:{...mapped.z,label:'<x>',source:'<y>'}}})
        assert.doesNotMatch(dirty,/<x>|<y>/)
        assert.match(dirty,/&lt;x&gt;.*&lt;y&gt;/s)
    """)
