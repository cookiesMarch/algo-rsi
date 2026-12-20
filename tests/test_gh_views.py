"""GH400 display reads only the saved solutions, with guard stages kept distinct."""

import subprocess


def run_js(script):
    subprocess.run(
        ["node", "--input-type=module"],
        check=True,
        text=True,
        timeout=10,
        input=script,
    )


def test_vehicle_guard_intent_needs_an_explicit_stage():
    run_js("""
        import assert from 'node:assert/strict'
        import {vehicleWarning} from './web/project-views.js'
        const cfg={description:'配送',goal:'车次不得增加。',test:'test.json',guards:{vehicles:'min'}}
        assert.match(vehicleWarning(cfg),/仅独立复评/)
        assert.match(vehicleWarning({...cfg,goal:'车次不能增加',guards:{}}),/未设置/)
        assert.match(vehicleWarning({...cfg,test:''}),/未设置/)
        assert.equal(vehicleWarning({...cfg,searchGuards:{vehicles:'min'}}),'')
        assert.equal(vehicleWarning({...cfg,goal:'最短路程'}),'')
        assert.match(vehicleWarning({...cfg,goal:'两阶段车次均不得超过原版',
          guards:{},searchGuards:{vehicles:'min'}}),/独立复评未限制/)
        assert.match(vehicleWarning({...cfg,goal:'每例车次均不得超过该实例的原始贪心基线'}),/仅独立复评/)
        assert.match(vehicleWarning({...cfg,goal:'最短路程',description:'车辆数不得增加'}),/仅独立复评/)
    """)


def test_gh_routes_use_the_actual_dataset_and_version():
    run_js(r"""
        import assert from 'node:assert/strict'
        import {studyResults} from './web/gh-results.js'
        import {versions,outcome,ledger} from './web/project-views.js'
        const sample=(name,vehicles,stops)=>({name,vehicles,valid:true,distance:13.1,
            elapsed_ns:600000000,runtime_ns:950000000,routes:[stops],feedback:'验证通过'})
        const dev=sample('R1',1,[1,2,3]), test=sample('C1',1,[3,1,2])
        const ev=(instance,status='passed')=>({valid:status==='passed',score:status==='passed'?13.1:null,
            metrics:{vehicles:instance.vehicles,distance:13.1},artifacts:{instances:[instance],
            stages:[{phase:status==='guard'?'screen':'full',seconds:.3,count:1,status,
              reason:status==='guard'?'R1 车次 1 → 2 <拒绝>':''}]}})
        const chosen={id:'P02',phase:'finished',parent:'P00',verdict:'invalid_candidate',
            evaluation:ev(sample('R1',2,[2,3,1]),'guard')}
        const record={id:'demo',status:'completed',study:{kind:'greedy',seconds:1,
            workers:3,stages:[1,3,6],seed:42},baseline:ev(dev),
            config:{test:'test.json',direction:'min',searchGuards:{vehicles:'min'},guards:{vehicles:'min'}},
            events:[{id:'P01',phase:'finished',parent:'P00',evaluation:ev(sample('R1',1,[3,2,1]))},chosen],
            best:'P01',selected:'P00',frozen:'P01',testReport:{baseline:ev(test),
              candidate:ev(sample('C1',1,[3,2,1])),passed:false}}
        const html=outcome(record,versions(record),chosen,{})
        const summary=ledger(record,versions(record),chosen,true,false,false)
        assert.match(summary,/每例.*时间窗/s)
        for (const text of ['车次 1 → 2 &lt;拒绝&gt;','硬约束淘汰','P01','R1',
                 '0.6 秒','0.95 秒','2 → 3 → 1','下载当次解']) assert.ok(html.includes(text),text)
        assert.doesNotMatch(html,/NaN|undefined|<拒绝>/)
        const saved=page=>JSON.parse(decodeURIComponent(page.match(/application\/json[^,]*,([^"]*)/)[1]))
        const devFile=saved(html)
        assert.equal(devFile.version,'P02')
        assert.deepEqual(devFile.instance,chosen.evaluation.artifacts.instances[0])
        const result=(r,state)=>studyResults(r,versions(r),chosen,state)
        const held=result(record,{dataset:'holdout'})
        assert.match(held,/独立测试集/)
        assert.doesNotMatch(held,/P02/)
        assert.deepEqual(saved(held).instance,test)
        assert.equal(saved(held).version,'P00')
        const alternate=saved(result(record,{dataset:'holdout',version:'P01'}))
        assert.equal(alternate.version,'P01')
        assert.equal(alternate.instance.name,'C1')
        const sealed=result({...record,frozen:null,testReport:null},{dataset:'holdout'})
        assert.doesNotMatch(sealed,/C1|3 → 1 → 2/)
        assert.equal(result({...record,study:null},{}),'')
        const partial=result(record,{name:'other'})
        assert.match(partial,/R1/)
        const missing=result({...record,baseline:ev({...dev,routes:[]})},{version:'P00'})
        assert.doesNotMatch(missing,/application\/json/)
    """)


def test_partial_stage_scores_do_not_appear_as_final_results():
    run_js(r"""
        import assert from 'node:assert/strict'
        import {studyBaseline} from './web/gh-results.js'
        import {versions,outcome,ledger} from './web/project-views.js'
        const study={kind:'greedy',workers:3,seconds:3,seed:42,stages:[1,3,6],maxPercent:[110,105]}
        const cases=['R1','C2','RC1','C1','R2','RC2'].map(name=>({
          name,vehicles:1,distance:10,valid:true,routes:[[1,2]],elapsed_ns:5000,runtime_ns:10000
        }))
        const baseline={valid:true,score:60,metrics:{vehicles:6,distance:60},artifacts:{instances:cases}}
        const summary=studyBaseline({study,baseline})
        for (const text of ['RC2','110%','105%','&lt;0.001 秒']) assert.ok(summary.includes(text))
        const run=(status,more={})=>{
          const partial={id:'P01',phase:'finished',parent:'P00',verdict:'invalid_candidate',
            evaluation:{valid:false,score:null,metrics:{distance:11.5,vehicles:2},
              artifacts:{instances:[{...cases[0],vehicles:2}],complete:false,
              stages:[{status,phase:'screen',count:1,seconds:.05,reason:'筛查未过'}]},...more}}
          const record={study,config:{direction:'min'},events:[partial],best:'P00',status:'completed',baseline}
          return outcome(record,versions(record),partial,{})
        }
        const html=run('guard',{searchGuard:{observedScore:11.5,failures:[
              {instance:'R1',name:'vehicles',baseline:1,value:2}]}})
        assert.match(html,/R1 车次 1 → 2/)
        assert.match(html,/6 例对照/)
        assert.doesNotMatch(html,/11\.5/)
        assert.match(run('performance'),/性能筛退/)
        assert.match(run('invalid'),/评测无效/)
    """)


def test_gh1000_total_distance_and_historical_percentage_use_separate_scales():
    run_js("""
        import assert from 'node:assert/strict'
        import {datasetResults} from './web/exploration.js'
        import {studySummary} from './web/gh-results.js'
        const ev=(score,meanGainPct)=>({valid:true,score,artifacts:{comparison:{meanGainPct}}})
        const study={kind:'pyvrp',objective:'totalDistance',seconds:5,workers:6,seed:42}
        const record={config:{direction:'min'},study,baseline:ev(1000,0),frozen:'P02',
          testReport:{baseline:ev(2000,0),candidate:ev(1800,8)}}
        const winner={id:'P02',evaluation:ev(950,7)}
        const render=(r,w)=>datasetResults(r,w,'开发最佳','独立复评未验证')
        const result=render(record,winner)
        for (const text of ['配送总距离','1,000','950','2,000','1,800','+5.00%','+10.00%',
          '辅助 · 平均逐例距离改善率 +7.00%','辅助 · 平均逐例距离改善率 +8.00%',
          '泛化差距 −5.00 个百分点','冻结版 P02']) assert.ok(result.includes(text),text)
        assert.match(studySummary(record),/越低越好.*每例车次/)
        const sealed=render({...record,frozen:null},winner)
        assert.match(sealed,/独立复评未验证/)
        assert.doesNotMatch(sealed,/1,800|泛化差距/)
        const old={...record,study:{kind:'pyvrp'},config:{direction:'max'},baseline:ev(0,0),
          testReport:{baseline:ev(0,0),candidate:ev(8,8)}}
        const history=render(old,{...winner,evaluation:ev(7,7)})
        assert.match(history,/历史口径/)
        assert.match(history,/泛化差距 −1.00 个百分点/)
        assert.doesNotMatch(history,/配送总距离|基线为零|辅助/)
    """)
