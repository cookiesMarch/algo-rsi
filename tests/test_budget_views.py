"""Exercise the shared strategy UI using the real preset values and no model."""

import json
import subprocess
from pathlib import Path

from algo_rsi.custom.strategy import BOUNDS, PRESETS
from algo_rsi.limits import MAX_SEARCH_CALLS


def render(script):
    search = {"presets": PRESETS, "bounds": BOUNDS, "maxCalls": MAX_SEARCH_CALLS}
    subprocess.run(
        ["node", "--input-type=module"],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
        text=True,
        input="""
        import assert from 'node:assert/strict'
        import {configure,configureSolve,summary,progress,strategyInput} from './web/strategy.js'
        import {confirmation} from './web/preflight.js'
        """
        + "const search="
        + json.dumps(search)
        + "\n"
        + script,
    )


def test_preset_keeps_time_target_and_authorization():
    render(r"""
        // Only the input values and the preset toggle are needed, not layout.
        const nodes={}
        global.document={querySelector:key=>nodes[key]}
        const events={}
        const root=nodes['#strategy']={
          addEventListener:(type,listener)=>events[type]=listener,
          dispatchEvent:ev=>events[ev.type](),
          querySelectorAll:()=>[]
        }
        for(const name of [...Object.keys(search.presets.quick),'limit','attempt-hint','proportions','preview']){
          nodes['#'+name]={id:name,value:'',get valueAsNumber(){return Number(this.value)},classList:{toggle(){}}}
        }
        nodes['#limit'].value=2
        configure(search)
        const [basic,advanced]=root.innerHTML.split('id="advanced"')
        for (const id of ['seconds','limit']) assert.ok(basic.includes('id="'+id+'"'))
        assert.match(advanced,/data-preset="standard">常规探索/)
        assert.match(advanced,/data-preset="research">长期研究/)
        assert.ok(advanced.includes('id="iterations"'))
        assert.ok(advanced.includes('id="target"'))
        assert.doesNotMatch(basic,/data-preset|id="target"/)
        assert.doesNotMatch(basic,/solverSeconds|id="iterations"/)
        assert.doesNotMatch(nodes['#attempt-hint'].textContent,/单次求解/)
        nodes['#seconds'].value=360
        nodes['#target'].value=0
        nodes['#solve-settings']={}
        nodes['#solverSeconds']={}
        configureSolve(null,1)
        events.click({target:{closest:()=>({dataset:{preset:'standard'}})}})
        assert.equal(nodes['#limit'].value,2)
        assert.equal(nodes['#solverSeconds'].value,1)
        assert.deepEqual(strategyInput(),{...search.presets.standard,iterations:2,patience:1,
          islands:2,migrationRate:0,seconds:360,target:0})
        assert.match(nodes['#attempt-hint'].textContent,/最多 2 轮.*失败也计次/)
        assert.doesNotMatch(nodes['#attempt-hint'].textContent,/50 轮/)
        nodes['#limit'].value=10
        nodes['#target'].value=''
        events.input({target:nodes['#limit']})
        configureSolve(null,3)
        assert.deepEqual(strategyInput(),{...search.presets.standard,iterations:10,patience:6,
          islands:3,migrationInterval:3,seconds:360,target:null})
        assert.match(nodes['#attempt-hint'].textContent,/最多 10 轮.*连续 6 轮/)
        assert.doesNotMatch(nodes['#attempt-hint'].textContent,/单次求解/)
        assert.match(nodes['#preview'].textContent,/3 岛.*最早第 7 次尝试可触发迁移/)
        nodes['#patience'].value=0
        events.input({target:nodes['#patience']})
        nodes['#iterations'].value=4
        events.input({target:nodes['#iterations']})
        nodes['#limit'].value=2
        events.input({target:nodes['#limit']})
        assert.equal(strategyInput().iterations,4)
        assert.equal(strategyInput().patience,0)
        assert.match(nodes['#attempt-hint'].textContent,/目标 4 轮.*最多 2 轮/)
        configureSolve(5)
        assert.equal(nodes['#solverSeconds'].value,5)
        assert.equal(nodes['#solve-settings'].hidden,false)
        configureSolve()
        assert.equal(nodes['#solverSeconds'].value,'')
        assert.equal(nodes['#solve-settings'].hidden,true)
    """)


def test_estimate_and_real_stops_are_visible_before_authorization():
    render(r"""
        const strategy={...search.presets.standard,seconds:6,target:0}
        const plan={config:{direction:'min',solverSeconds:2},strategy,limit:8,
          baseline:{score:3,valid:true},preflight:{durationMs:2200}}
        const html=confirmation(plan)
        for(const text of ['总预算 6 秒','调用上限 8 次','单次求解 ≤ 2 秒','目标 50 轮',
          '最多 8 轮','估计可启动 3 轮','未计模型耗时','得分 ≤ 0','当前上限内不会触发连续未改善早停','到时完成当前轮后停止']){
          assert.ok(html.includes(text),text)
        }
        assert.doesNotMatch(html,/连续 12 轮未改善即早停/)
        const tiny=summary(plan,{...plan,preflight:{durationMs:9000}})
        assert.match(tiny,/估计可启动 1 轮/)
        const costUnknown=summary(plan,{...plan,preflight:{durationMs:0}})
        assert.doesNotMatch(costUnknown,/估计可启动|Infinity|NaN/)
        const fixed=summary(plan,{...plan,trustedBenchmark:true,
          baseline:{score:3,artifacts:{benchmark:{seconds:5}}}})
        assert.match(fixed,/单次求解 ≤ 5 秒/)
        const reached=summary(plan,{...plan,config:{direction:'max'}})
        assert.match(reached,/基线已达标.*≥ 0.*0 轮/)
        assert.doesNotMatch(reached,/估计可启动/)
    """)


def test_file_no_time_limit_and_stop_receipts():
    render(r"""
        const inputs={direction:'max',strategy:search.presets.quick,limit:15}
        const summaryHtml=summary(inputs,{inputs,baseline:{score:0},preflight:{durationMs:12}})
        assert.match(summaryHtml,/总时长不限.*调用上限 15 次/)
        assert.match(summaryHtml,/最多 10 轮/)
        assert.doesNotMatch(summaryHtml,/单次求解|估计可启动|NaN|undefined/)
        const rows=[{id:'P00'},{id:'P01',evaluation:{valid:true}},{id:'P02',verdict:'timeout'}]
        const record={inputs:{...inputs,limit:2},stopReason:'calls',elapsed:3.25}
        assert.match(progress(record,rows),/有效迭代 1 \/ 10[^]*达到调用上限，1 次未形成有效迭代[^]*搜索耗时 3.25 秒/)
        assert.doesNotMatch(progress({...record,mode:'offline'},rows),/调用上限/)
        assert.match(progress({...record,stopReason:'manual'},rows),/手动停止/)
        assert.match(progress({...record,stopReason:'quota'},rows),/模型额度不足/)
        assert.match(progress({...record,stopReason:'target'},rows.slice(0,1)),/基线已达标/)
    """)


def test_registered_distance_study_budget_resets_when_switching_to_ordinary_project():
    render(r"""
        const nodes={}
        global.document={querySelector:key=>nodes[key]}
        const events={}
        nodes['#strategy']={
          addEventListener:(type,listener)=>events[type]=listener,
          dispatchEvent:ev=>events[ev.type](ev),
          querySelectorAll:()=>[]
        }
        for(const name of [...Object.keys(search.presets.quick),'limit','attempt-hint','proportions','preview']){
          nodes['#'+name]={id:name,value:'',get valueAsNumber(){return Number(this.value)},
            classList:{toggle(){}}}
        }
        const label=nodes['#target'].parentElement={firstChild:{}}
        nodes['#limit'].value=2
        configure(search)
        events['strategy:project']({detail:{settings:{objective:'totalDistance',limit:2000,maxCalls:2000,
          maxIterations:600,strategy:{...search.presets.standard,iterations:600,seconds:3600,patience:0}}}})
        assert.equal(nodes['#limit'].max,2000)
        assert.equal(nodes['#limit'].value,2000)
        assert.equal(nodes['#iterations'].max,600)
        assert.equal(strategyInput().iterations,600)
        assert.equal(strategyInput().seconds,3600)
        assert.equal(label.firstChild.textContent,'目标配送总距离')
        assert.match(nodes['#attempt-hint'].textContent,/最多 600 轮.*失败也计次.*搜索时限/)
        events['strategy:project']({detail:{}})
        assert.equal(nodes['#limit'].max,search.maxCalls)
        assert.equal(nodes['#limit'].value,2)
        assert.equal(strategyInput().iterations,2)
        assert.equal(label.firstChild.textContent,'目标分数')
    """)


def test_repository_best_followup_is_explicit_and_visible_before_start():
    render(r"""
        const nodes={}
        global.document={querySelector:key=>nodes[key]}
        const events={}
        const root=nodes['#strategy']={
          dataset:{followNewBest:''},
          addEventListener:(type,listener)=>events[type]=listener,
          dispatchEvent:ev=>events[ev.type](ev),
          querySelectorAll:()=>[]
        }
        for (const id of [...Object.keys(search.presets.quick),'limit','attempt-hint','proportions','preview']) {
          nodes['#'+id]={id,value:'',get valueAsNumber(){return Number(this.value)},
            classList:{toggle(){}}}
        }
        const toggle=nodes['#followNewBest']={checked:false}
        nodes['#limit'].value=4
        configure(search)
        const [basic,advanced]=root.innerHTML.split('id="advanced"')
        assert.doesNotMatch(basic,/followNewBest/)
        assert.match(advanced,/type="checkbox" id="followNewBest"/)
        assert.equal(Object.hasOwn(strategyInput(),'followNewBest'),false)
        toggle.checked=true
        assert.equal(strategyInput().followNewBest,true)
        assert.match(summary({strategy:strategyInput(),limit:4}),/刷新最佳后优先跟进/)
        events['strategy:project']({detail:{editing:true}})
        assert.equal(toggle.checked,true)
        events['strategy:project']({detail:{}})
        assert.equal(toggle.checked,false)
        const native={objective:'totalDistance',limit:10,maxCalls:20,maxIterations:20,
          strategy:{...search.presets.standard,iterations:10,seconds:120,patience:0}}
        events['strategy:project']({detail:{settings:native}})
        assert.equal(nodes['#limit'].value,10)
        toggle.checked=true
        nodes['#limit'].value=9
        events['strategy:project']({detail:{settings:structuredClone(native),editing:true}})
        assert.equal(toggle.checked,true)
        assert.equal(nodes['#limit'].value,9)
        events['strategy:project']({detail:{editing:true}})
        assert.equal(toggle.checked,false)
        assert.equal(nodes['#limit'].value,2)
    """)
