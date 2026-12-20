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
        import {configure,configureSolve,solveConfig,summary,progress,strategyInput} from './web/strategy.js'
        import {confirmation} from './web/preflight.js'
        """
        + "const search="
        + json.dumps(search)
        + "\n"
        + script,
    )


def test_budget_drives_iterations_and_population_without_hidden_preset_limits():
    render(r"""
        const nodes={}
        global.document={querySelector:key=>nodes[key]}
        const events={}
        const root=nodes['#strategy']={
          addEventListener:(type,listener)=>events[type]=listener,
          dispatchEvent:ev=>events[ev.type](),
          querySelectorAll:()=>[]
        }
        for(const name of [...Object.keys(search.presets.quick),'limit','attempt-hint','proportions']){
          nodes['#'+name]={id:name,value:'',get valueAsNumber(){return Number(this.value)},classList:{toggle(){}}}
        }
        nodes['#limit'].value=2
        configure(search)
        const [basic,advanced]=root.innerHTML.split('id="advanced"')
        for (const id of ['seconds','limit','target','patience']) assert.ok(basic.includes('id="'+id+'"'))
        assert.doesNotMatch(root.innerHTML,/data-preset|搜索强度|搜索方式/)
        assert.ok(advanced.includes('id="iterations"'))
        assert.match(basic,/停止条件.*任一满足即停/)
        assert.match(basic,/模型调用上限（含失败）/)
        assert.doesNotMatch(advanced,/data-preset|停止条件|id="target"|id="patience"/)
        assert.doesNotMatch(basic,/solverSeconds|id="iterations"/)
        assert.doesNotMatch(nodes['#attempt-hint'].textContent,/单次求解/)
        nodes['#seconds'].value=360
        nodes['#target'].value=0
        nodes['#solverSeconds']={get valueAsNumber(){return Number(this.value)}}
        configureSolve(null,1)
        assert.equal(nodes['#limit'].value,2)
        assert.equal(nodes['#solverSeconds'].value,1)
        assert.equal(nodes['#solverSeconds'].readOnly,false)
        assert.deepEqual(strategyInput(),{...search.presets.quick,iterations:2,patience:0,migrationInterval:2,
          islands:1,population:3,archive:1,migrationRate:0,seconds:360,target:0})
        assert.match(nodes['#attempt-hint'].textContent,/最多 2 轮有效迭代/)
        assert.doesNotMatch(nodes['#attempt-hint'].textContent,/50 轮/)
        nodes['#limit'].value=10
        nodes['#target'].value=''
        events.input({target:nodes['#limit']})
        configureSolve(null,3)
        assert.deepEqual(strategyInput(),{...search.presets.standard,iterations:10,patience:0,
          islands:2,population:11,archive:3,migrationInterval:2,seconds:360,target:null})
        assert.match(nodes['#attempt-hint'].textContent,/最多 10 轮/)
        assert.doesNotMatch(nodes['#attempt-hint'].textContent,/单次求解/)
        for (const limit of [11,51,201,search.maxCalls]) {
          nodes['#limit'].value=limit
          events.input({target:nodes['#limit']})
          assert.equal(strategyInput().iterations,limit)
          assert.equal(strategyInput().patience,0)
          assert.equal(strategyInput().population,limit+1)
        }
        nodes['#patience'].value=1
        events.input({target:nodes['#patience']})
        nodes['#iterations'].value=4
        events.input({target:nodes['#iterations']})
        nodes['#limit'].value=2
        events.input({target:nodes['#limit']})
        assert.equal(strategyInput().iterations,4)
        assert.equal(strategyInput().patience,1)
        assert.match(nodes['#attempt-hint'].textContent,/单独设置 4 轮.*最多 2 轮/)
        assert.match(nodes['#attempt-hint'].textContent,/连续 1 轮有效迭代未改善即停/)
        nodes['#iterations'].value=''
        nodes['#patience'].value=''
        events.input({target:nodes['#iterations']})
        assert.equal(strategyInput().iterations,2)
        assert.equal(strategyInput().patience,0)
        configureSolve(5)
        assert.equal(nodes['#solverSeconds'].value,5)
        assert.equal(nodes['#solverSeconds'].readOnly,true)
        configureSolve()
        assert.equal(nodes['#solverSeconds'].value,3)
        assert.deepEqual(solveConfig({config:{}}),{})
        nodes['#solverSeconds'].value=2
        assert.deepEqual(solveConfig({config:{}}),{solverSeconds:2})
        nodes['#solverSeconds'].value=4
        nodes['#advanced']={}
        assert.throws(()=>solveConfig({config:{}}),/单次求解时间/)
        assert.equal(nodes['#advanced'].open,true)
        assert.equal(nodes['#solverSeconds'].readOnly,false)
    """)


def test_estimate_and_real_stops_are_visible_before_authorization():
    render(r"""
        const strategy={...search.presets.standard,seconds:6,target:0}
        const plan={config:{direction:'min',solverSeconds:2},strategy,limit:8,
          baseline:{score:3,valid:true},preflight:{durationMs:2200}}
        const html=confirmation(plan)
        for(const text of ['总预算 6 秒','调用上限 8 次','单次求解 ≤ 2 秒','目标 50 轮',
          '最多 8 轮','估计可启动 3 轮','未计模型耗时','目标值 ≤ 0','当前上限内不会触发连续未改善早停','到时完成当前轮后停止']){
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
          dataset:{qualitySearch:''},
          addEventListener:(type,listener)=>events[type]=listener,
          dispatchEvent:ev=>events[ev.type](ev),
          querySelectorAll:()=>[]
        }
        for(const name of [...Object.keys(search.presets.quick),'limit','attempt-hint','proportions']){
          nodes['#'+name]={id:name,value:'',get valueAsNumber(){return Number(this.value)},
            classList:{toggle(){}}}
        }
        const operator=nodes['#target-operator']={textContent:''}
        nodes['#limit'].value=2
        configure(search)
        const [basic,advanced]=nodes['#strategy'].innerHTML.split('id="advanced"')
        assert.doesNotMatch(basic,/solverSeconds/)
        assert.doesNotMatch(advanced,/id="preview"|solve-settings|单次求解时限|最早第/)
        assert.match(advanced,/id="iteration-setting"[^]*id="iterations"[^]*单次求解时间（秒）[^]*id="solverSeconds"/)
        nodes['#solverSeconds']={get valueAsNumber(){return Number(this.value)}}
        nodes['#seconds'].value=120
        configureSolve(200)
        assert.equal(nodes['#solverSeconds'].readOnly,true)
        assert.equal(nodes['#solverSeconds'].value,200)
        assert.deepEqual(solveConfig({fixedSeconds:200,config:{}}),{})
        assert.match(nodes['#attempt-hint'].textContent,/总时长不足/)
        nodes['#advanced']={}
        for(const cap of [5,200]) {
          configureSolve(cap,2,cap)
          assert.equal(nodes['#solverSeconds'].readOnly,false)
          const meta={fixedSeconds:cap,maxSolverSeconds:cap,config:{}}
          nodes['#solverSeconds'].value=2
          assert.deepEqual(solveConfig(meta),{solverSeconds:2})
          nodes['#solverSeconds'].value=cap+1
          assert.throws(()=>solveConfig(meta),/单次求解时间/)
        }
        configureSolve(5)
        assert.doesNotMatch(nodes['#attempt-hint'].textContent,/总时长不足/)
        events['strategy:project']({detail:{settings:{objective:'totalDistance',limit:2000,maxCalls:2000,
          maxIterations:600,strategy:{...search.presets.standard,iterations:80,seconds:3600,patience:12}}}})
        assert.equal(nodes['#limit'].max,2000)
        assert.equal(nodes['#limit'].value,2000)
        assert.equal(nodes['#iterations'].max,600)
        assert.equal(strategyInput().iterations,600)
        assert.equal(strategyInput().patience,0)
        assert.equal(strategyInput().seconds,3600)
        events['strategy:direction']({detail:{direction:'min'}})
        assert.equal(operator.textContent,'≤')
        assert.doesNotMatch(nodes['#strategy'].innerHTML,/目标配送总距离/)
        assert.match(nodes['#attempt-hint'].textContent,/受有效迭代硬上限限制.*最多 600 轮.*搜索时限/)
        events['strategy:project']({detail:{}})
        assert.equal(nodes['#limit'].max,search.maxCalls)
        assert.equal(nodes['#limit'].value,2)
        assert.equal(strategyInput().iterations,2)
        events['strategy:direction']({detail:{direction:'max'}})
        assert.equal(operator.textContent,'≥')
        events['strategy:direction']({detail:{direction:null}})
        assert.equal(operator.textContent,'')
    """)


def test_historical_followup_is_still_visible():
    render(r"""
        const strategy={...search.presets.quick,followNewBest:true}
        assert.match(summary({strategy,limit:4}),/刷新最佳后优先跟进/)
    """)
