"""Check circle layout, exact benchmark status, and the gallery entry."""

import subprocess


def test_frozen_local_benchmark_overrides_historical_metrics_and_stop_target():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {bksComparison,chart,displayObjective,signedPackingGap} from './web/curve.js'
        import {bksSummary,datasetResults,versionSolution} from './web/exploration.js'
        const objective={metric:'cost',label:'运行成本',direction:'min',unit:' 元',reference:500}
        const evaluation=(value)=>({valid:true,score:1,metrics:{cost:value,bks:500,signedGapPct:42}})
        const base={id:'generic',baseline:evaluation(-4),config:{direction:'max'},displayObjective:objective,strategy:{target:123}}
        const local=(value)=>({...base,localBks:{value,source:'manual'}})
        const result=(r,value)=>bksComparison(r,evaluation(value))
        assert.equal(result(local(-8),-4).gap,50)
        assert.equal(result(local(-8),-4).status,'未达到 BKS')
        assert.equal(result(local(-8),-9).gap,-12.5)
        assert.equal(result(local(-8),-9).status,'超过 BKS')
        assert.equal(result(local(-8),-8).status,'达到 BKS')
        assert.equal(result(local(0),-4).gap,null)
        assert.equal(result(local(0),-4).difference,-4)
        assert.match(bksSummary(local(0),evaluation(-4)),/BKS 0 元（手动录入） · 超过 BKS · 差距 -4 元/)
        assert.equal(result(local(1),1+Number.EPSILON).status,'未达到 BKS')
        assert.equal(bksComparison(local(0),{...evaluation(-4),searchGuard:{}}),null)
        assert.equal(bksSummary({...base,localBks:{value:3,source:'<script>'}},evaluation(3)),'')
        assert.equal(displayObjective({...base,localBks:null}).reference,null)
        assert.equal(displayObjective(base).reference,500)
        for(const [source,label] of [['project','项目配置'],['evaluator','评测器']])
          assert.match(bksSummary({...base,localBks:{value:2,source}},evaluation(2)),new RegExp(label))

        const make=(r)=>({valid:true,score:2*r,direction:'max',metrics:{radiusSum:2*r,bks:1,signedGapPct:100*(1-2*r)},
          artifacts:{circles:[[.25,.375,r],[.75,.375,r]],internal:'private'}})
        const circle={...base,displayObjective:undefined,baseline:make(.125),best:'P01',localBks:{value:.625,source:'project'}}
        const p00={id:'P00',evaluation:circle.baseline}
        const winner={id:'P01',evaluation:make(.25),elapsed:1,verdict:'promoted'}
        const rows=[p00,winner]
        const original=JSON.stringify({circle,rows})
        const plot=chart(rows,winner,circle)
        assert.match(plot,/BKS 0\.625000/)
        assert.match(plot,/stroke-dasharray="5 4"/)
        assert.doesNotMatch(plot,/BKS 1|123/)
        assert.equal(bksComparison(circle,winner.evaluation).gap,20)
        assert.match(datasetResults(circle,winner,'实验最佳',''),/BKS 0\.625（项目配置） · 未达到 BKS · 差距 20/)
        const download=r=>{
          const view=versionSolution(r,winner)
          const data=JSON.parse(decodeURIComponent(view.match(/data:application\/json;charset=utf-8,([^"]+)/)[1]))
          return {view,data}
        }
        assert.deepEqual(download(circle).data.localBks,circle.localBks)
        const cleared={...circle,localBks:null}
        const clearPlot=chart(rows,winner,cleared)
        assert.doesNotMatch(clearPlot,/BKS|stroke-dasharray="5 4"/)
        assert.doesNotMatch(datasetResults(cleared,winner,'',''),/BKS/)
        const {view,data}=download(cleared)
        assert.doesNotMatch(view,/BKS/)
        assert.deepEqual(data.evaluation.metrics,{radiusSum:.5})
        assert.equal(Object.hasOwn(data,'localBks'),false)
        assert.equal(signedPackingGap(cleared),false)
        assert.equal(JSON.stringify({circle,rows}),original)
        """,
        text=True,
        check=True,
        timeout=10,
    )


def test_reference_free_circle_layout_uses_the_score_and_filters_the_download():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {chart,displayObjective,packingLayout,signedPackingGap} from './web/curve.js'
        import {datasetHighlights,datasetResults,versionSolution} from './web/exploration.js'
        const e=(circles)=>{
          const radiusSum=circles.reduce((sum,row)=>sum+row[2],0)
          return {valid:true,direction:'max',score:radiusSum,
            metrics:{radiusSum},artifacts:{circles,protectedInput:'PRIVATE INPUT'}}
        }
        const initial=e([[.2,.25,.125],[.75,.75,.125]])
        const final=e([[.25,.375,.25],[.75,.375,.25]])
        const record={id:'safe',baseline:initial,config:{direction:'max'},strategy:{target:.625},best:'P01'}
        const rows=[{id:'P00',evaluation:initial},{id:'P01',elapsed:1,verdict:'promoted',evaluation:final}]
        const [p00,winner]=rows
        const objective=displayObjective(record)
        assert.equal(objective.read(winner),.5)
        assert.equal(objective.reference,null)
        assert.equal(signedPackingGap(record),false)
        assert.match(chart(rows,winner,record),/半径总和 0\.500000/)
        assert.match(datasetHighlights(record,winner),/半径总和/)
        assert.match(datasetResults(record,winner,'实验最佳',''),/半径总和 <b>0\.500000000<\/b>/)
        for(const html of [chart(rows,winner,record),datasetHighlights(record,winner),datasetResults(record,winner,'','')])
          assert.doesNotMatch(html,/BKS|参考值|0\.625/)
        const page=versionSolution(record,winner)
        assert.match(page,/单位正方形内的 2 个圆/)
        const url=page.match(/data:application\/json;charset=utf-8,([^"]+)/)[1]
        const payload=JSON.parse(decodeURIComponent(url))
        assert.deepEqual(payload.evaluation.artifacts,{circles:final.artifacts.circles})
        const preflight=versionSolution({...record,id:undefined},p00)
        assert.match(preflight,/下载布局 JSON/)
        assert.doesNotMatch(preflight,/半径总和|BKS/)
        for(const broken of [e([[.25,.25,.25],[.25,.25,.25]]),e([[.2,.25,.25],[.75,.25,.25]]),
          e([[.2,.25,.125]]),{...final,score:.9},{...final,searchGuard:{}},{...final,valid:false}]) {
          assert.equal(packingLayout(record,broken),null)
          assert.doesNotMatch(versionSolution(record,{id:'P02',evaluation:broken}),/download=/)
        }
        const delivery={id:'P00',evaluation:{valid:true,score:158,direction:'min',feedback:'ok',
          metrics:{vehicles:2,distance:58,waiting:0},artifacts:{routes:[[0],[1]]}}}
        for(const extra of [{},{localBks:null}]){
          const html=versionSolution({id:'old',routePoints:[[0,1],[1,2]],...extra},delivery)
          const link=html.match(/data:application\/json;charset=utf-8,([^"]+)/)[1]
          assert.deepEqual(JSON.parse(decodeURIComponent(link)).evaluation,delivery.evaluation)
        }
        const generic={id:'other',config:{direction:'min'},displayObjective:{metric:'cost',label:'成本',direction:'min',unit:' 元'}}
        const genericResult=versionSolution(generic,{id:'P00',evaluation:{valid:true,score:5,
          metrics:{cost:5},artifacts:{protectedInput:'PRIVATE INPUT'}}})
        assert.match(genericResult,/成本 5 元/)
        assert.doesNotMatch(genericResult,/PRIVATE INPUT|download=/)
        """,
        text=True,
        check=True,
        timeout=10,
    )


def test_circle_header_stays_on_best_while_details_and_download_follow_selection():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {exploration,datasetHighlights,datasetResults,versionSolution} from './web/exploration.js'
        import {outcome} from './web/project-views.js'
        import {sourcesList} from './web/project-views.js'

        const bks=2.635983084919
        const evaluation=(x,radiusSum,score=100*(bks-radiusSum)/bks)=>({
          valid:true,score,metrics:{radiusSum,bks},
          artifacts:{circles:Array.from({length:26},(_,i)=>[i?.15+i*.025:x,.25,i?(radiusSum-.01)/25:.01])}
        })
        const baseline=evaluation(.02,.26,100*(bks-.26)/bks)
        const best=evaluation(.03,2.6359826)
        const other=evaluation(.04,2.6359824)
        const invalid=evaluation(.05,2.6359833,-.000008)
        invalid.artifacts.circles[0][0]='"><script>'
        const failedEvaluation={...invalid,valid:false}
        const rows=[
          {id:'P00',evaluation:baseline},
          {id:'P01',parent:'P00',verdict:'promoted',evaluation:best},
          {id:'P02',parent:'P00',evaluation:other},
          {id:'P03',parent:'P00',evaluation:failedEvaluation},
        ]
        const record={id:'circle',status:'stopped',best:'P01',selected:'P00',
          config:{direction:'min',title:'装填'},baseline,elapsed:25,events:rows.slice(1)}
        for(const row of rows) row.hasVersion=true
        const render=(row,r=record)=>outcome(r,rows,row,{sha:'abc',diff:'-old\\n+new'})
        const header=html=>html.split('<details id="curve"')[0]
        const details=html=>html.split('class="version-inspector"')[1]
        const results=html=>html.split('data-panel="results"')[1].split('class="version-inspector"')[0]
        const html=render(rows[1])
        assert.match(header(html),/基线 P00/)
        assert.match(header(html),/开发最佳 P01/)
        assert.match(header(html),/cx="0.02" cy="0.75"/)
        assert.match(header(html),/cx="0.03" cy="0.75"/)
        assert.match(header(html),/0.260000/)
        assert.match(header(html),/2.635983/)
        assert.match(header(html),/有效迭代/)
        assert.doesNotMatch(header(html),/选中版本|查看开发最佳|泛化|复核|未达标|0.0000%/)
        assert.match(results(html),/2.635983084919/)
        assert.match(results(html),/2.635982600/)
        assert.match(results(html),/0.000018396%/)
        assert.match(results(html),/与 BKS 按六位小数显示一致，未达标/)
        assert.match(results(html),/原记录保留 P00/)
        assert.match(results(html),/结论仅适用于本次固定实例/)
        assert.equal([...html.matchAll(/data-explore=/g)].length,4)
        for(const status of ['running','stopped','completed']) {
          const r={...record,status}
          const start=render(rows[1],r)
          for(const row of rows) {
            const chosen=render(row,r)
            assert.equal(header(chosen),header(start))
            assert.equal(results(chosen),results(start))
            assert.match(results(chosen),/pick=P01">下载实验最佳 P01/)
            if(!row.evaluation.valid) continue
            const detail=details(chosen)
            assert.ok(detail.includes('下载版本 '+row.id))
            assert.ok(detail.includes(row.id+' · 单位正方形内的 26 个圆'))
            const url=detail.match(/data:application\/json;charset=utf-8,([^"]+)/)[1]
            const solution=JSON.parse(decodeURIComponent(url))
            assert.equal(solution.version,row.id)
            assert.deepEqual(solution.evaluation,row.evaluation)
          }
        }
        const noGain=header(render(rows[1],{...record,best:'P00'}))
        assert.match(noGain,/尚无改善/)
        assert.equal([...noGain.matchAll(/class="packing-layout"/g)].length,1)
        const malformed={id:'P04',evaluation:invalid}
        const malformedView=versionSolution(record,malformed)
        assert.match(malformedView,/无已验证的布局/)
        assert.doesNotMatch(malformedView,/<script>|2.635983300|download=/)
        assert.equal(datasetHighlights(record,malformed),'')
        const missingRows={...record,baseline:{...baseline,artifacts:{circles:Array(26).fill(null)}}}
        assert.doesNotMatch(datasetResults(missingRows,rows[1],'实验最佳','未验证'),/开发集 1 例/)
        const benchmark=ev=>datasetResults(record,{id:'P01',evaluation:ev},'实验最佳','未验证')
        const boundary=0.00002218978578984219
        assert.match(benchmark(evaluation(.04,2.6359825,boundary)),/与 BKS 按六位小数显示一致，未达标/)
        assert.doesNotMatch(benchmark(evaluation(.04,2.6359825,boundary+1e-19)),/按六位小数显示一致/)
        assert.match(benchmark(evaluation(.04,bks,0)),/达到 BKS/)
        assert.match(benchmark(evaluation(.04,bks+1e-9)),/超过 BKS/)
        const failed=details(render(rows[3]))
        assert.match(failed,/无已验证的布局/)
        assert.doesNotMatch(failed,/<script>|class="packing-layout"|下载本版布局/)
        for (const artifacts of [{},{circles:{length:26}},{circles:[]}]) {
          const ordinary={...record,baseline:{...baseline,artifacts}}
          assert.doesNotMatch(exploration(ordinary,rows,rows[1],''),/packing-comparison/)
          assert.match(datasetHighlights(ordinary,rows[1]),/开发集改善率/)
          assert.doesNotMatch(datasetResults(ordinary,rows[1],'实验最佳','未验证'),/开发集 1 例/)
        }

        const index={sources:[
          {id:'vrptw',demo:true,title:'VRPTW'},{id:'circle',demo:true,title:'圆形装填'}
        ]}
        assert.doesNotMatch(sourcesList(index.sources),/circle|vrptw/)
        """,
        text=True,
        check=True,
        timeout=10,
    )


def test_business_objective_and_method_story_follow_measured_ancestry():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {chart,mountCurve} from './web/curve.js'
        import {exploration,programList,solutionReview} from './web/exploration.js'
        import {evolution} from './web/custom-results.js'
        import {baselineReport} from './web/preflight.js'
        import {summary} from './web/strategy.js'
        const e=(radiusSum,score)=>({valid:true,score:radiusSum==null?score:100*(3-radiusSum)/3,
          metrics:{radiusSum,bks:3},
          artifacts:{circles:Array.from({length:26},(_,i)=>[.15+(i%6)*.13,.15+Math.floor(i/6)*.13,radiusSum/26])}})
        const baseline=e(1,200/3)
        baseline.artifacts.circles=Array.from({length:26},(_,i)=>[.1+(i%6)*.14,.1+Math.floor(i/6)*.14,1/26])
        const rows=[{id:'P00',best:'P00',evaluation:baseline},
          {id:'P01',parent:'P00',best:'P01',elapsed:3,evaluation:e(2,33.33),hypothesis:'旁支'},
          {id:'P02',parent:'P00',best:'P01',elapsed:4,evaluation:e(1.9,36.66),
            hypothesis:'已有候选重复；改为保留候选集，先去重，可在缓存中复用。',change:{before:'',after:'def grouping(): pass'}},
          {id:'P03',parent:'P02',best:'P03',elapsed:8,evaluation:e(2.75,8.33),
            hypothesis:'引入缓存，并减少开销。',change:{before:'f(steps=90)',after:'f(steps=60)'}},
          {id:'P04',parent:'P03',best:'P03',elapsed:9,evaluation:e(undefined,10)},
          {id:'P05',parent:'P03',best:'P03',elapsed:10,evaluation:{...e(6,-100),valid:false}}]
        const record={id:'stopped',status:'stopped',best:'P03',selected:'P00',
          baseline,config:{direction:'min',environment:{solverSeconds:200}},
          strategy:{qualitySearch:true,iterations:10,seconds:600},limit:5,
          solutionReview:{version:'P03',metric:'radiusSum',saved:2.75,recheck:2.75,rerun:2.67}}
        const original=JSON.stringify({record,rows})
        const html=chart(rows,rows[3],record)
        assert.match(html,/半径总和 · 越高越好/)
        assert.match(html,/BKS 3.000000/)
        assert.match(html,/P03 · 00:08 · 半径总和 2.750000/)
        assert.match(html,/P04 · 00:09 · 缺少半径总和/)
        assert.match(html,/P05 · 00:10 · 无效/)
        assert.doesNotMatch(html,/66\.66|33\.33|8\.33|半径总和 6\.000000|undefined|NaN/)
        const path=html.match(/<path d="([^"]+)"/)[1]
        assert.match(path,/^M0 .+H300V.+H800V.+H1000$/)
        assert.doesNotMatch(path,/H400V|H900V/)
        const events={}
        const root={addEventListener:(type,handler)=>events[type]=handler,querySelector:()=>null}
        mountCurve({querySelector:()=>root},rows,rows[3],record)
        const zoom=key=>events.keydown({key,target:{matches:()=>true},preventDefault(){}})
        zoom('+')
        assert.match(root.innerHTML,/P01 · 00:03 · 半径总和 2.000000/)
        assert.doesNotMatch(root.innerHTML,/P00 · 00:00|P03 · 00:08/)
        zoom('Escape')
        assert.match(root.innerHTML,/P03 · 00:08 · 半径总和 2.750000/)
        assert.match(evolution(record,rows,rows[3]),/进化树，半径总和越高越好/)
        assert.match(programList(record,rows,rows[3]),/2.750000/)
        const report=r=>exploration(r,rows,rows[3],'','结果').split('class="method-story"')[1].split('data-panel="tree"')[0]
        const text=report(record)
        assert.match(text,/模型观察 · 已有候选重复/)
        assert.match(text,/提案思路 · 改为保留候选集，先去重/)
        assert.match(text,/预期 · 可在缓存中复用/)
        assert.doesNotMatch(text,/预期 · [；：]|Diff 涉及定义|单项改动的贡献/)
        assert.match(text,/P00[\s\S]+P02[\s\S]+P03/)
        assert.match(text,/1.900000 → 2.750000/)
        assert.match(text,/data-pick="P02" data-technical-diff/)
        assert.match(text,/steps<\/code> 从 90 调至 60/)
        assert.doesNotMatch(text,/限时重跑/)
        assert.doesNotMatch(solutionReview(record,rows[3]),/复核/)
        assert.match(solutionReview(record,rows[3]),/重跑得到 <b>2.67/)
        assert.doesNotMatch(text,/P01|旁支|P04|P05|提案预期并/)
        for(const edit of [{version:'P01'},{saved:2.5},{metric:'other'},{rerun:null}])
          assert.doesNotMatch(solutionReview({...record,solutionReview:{...record.solutionReview,...edit}},rows[3]),/重跑得到/)
        for(const edit of [
          {metrics:{bks:3}}, {metrics:{radiusSum:1}}, {metrics:{radiusSum:NaN,bks:3}},
          {artifacts:{circles:[]}}, {artifacts:{circles:Array(26).fill(null)}},
          {artifacts:{circles:Array(26).fill([.1,.2,.01])}}, {direction:'max'}, {score:7}
        ]) {
          const trial={...record,baseline:{...baseline,...edit}}
          const baseRow={id:'P00',best:'P00',evaluation:trial.baseline}
          const fallback=chart([baseRow],baseRow,trial)
          assert.match(fallback,/开发集得分 · 越低越好/)
          assert.doesNotMatch(fallback,/半径总和|BKS/)
        }
        assert.match(chart(rows,rows[3],{...record,config:{direction:'max'}}),/开发集得分 · 越高越好/)
        const arbitrary={...record,displayObjective:{metric:'mass',label:'质量',unit:'kg',direction:'max'}}
        assert.equal(chart(rows,rows[3],arbitrary),'')
        const mass={id:'M',evaluation:{valid:true,score:-9,metrics:{mass:7}}}
        assert.match(chart([mass],mass,arbitrary),/质量 7kg/)
        assert.match(baselineReport(record),/单次求解时限[\s\S]*200 秒/)
        assert.match(summary(record,record),/单次求解 ≤ 200 秒[\s\S]+310 秒/)
        assert.doesNotMatch(summary(record,{...record,config:{}}),/310 秒/)
        assert.equal(JSON.stringify({record,rows}),original)
        """,
        text=True,
        check=True,
        timeout=10,
    )


def test_blind_max_and_historical_gap_render_the_same_outcome_without_mixing_scores():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {chart,displayObjective,packingGap} from './web/curve.js'
        import {baselineReport,targetResult} from './web/preflight.js'
        import {delivery} from './web/custom-results.js'
        import {outcome,versions} from './web/project-views.js'
        import {baselineAside,datasetResults,versionSolution} from './web/exploration.js'
        const ev=(direction,radiusSum,gap=100*(1-radiusSum))=>({
          valid:true,direction,score:direction==='max'?radiusSum:gap,
          metrics:{radiusSum,bks:1,...direction==='max'?{signedGapPct:gap}:{}},
          artifacts:{circles:Array.from({length:26},(_,i)=>[.1+(i%6)*.15,.1+Math.floor(i/6)*.15,radiusSum/26])}
        })
        const fixture=direction=>({
          id:'same',status:'completed',best:'P01',selected:'P00',
          baseline:ev(direction,.5),config:{direction,goal:'扩大半径总和'},
          strategy:{target:direction==='max'?.7:30,iterations:2,seconds:600},
          events:[{id:'P01',phase:'finished',verdict:'promoted',best:'P01',parent:'P00',
            evaluation:ev(direction,.75),hasVersion:true}]
        })
        const old=fixture('min'),blind=fixture('max')
        const render=r=>outcome(r,versions(r),r.events[0],{})
        const headline=r=>delivery(r,versions(r),'P00','','lead')
        assert.equal(headline(old),headline(blind))
        assert.match(headline(blind),/0.750000[\s\S]*\+50.00%[\s\S]*25.0000%/)
        assert.match(render(blind),/目标半径总和 ≥ 0.7/)
        assert.match(render(old),/BKS 差距（%） ≤ 30/)
        assert.match(render(blind),/已达标/)
        assert.match(render(blind),/未达到 BKS/)
        assert.match(versionSolution(blind,blind.events[0]),/距 BKS 25.000000000%/)
        assert.match(baselineAside(blind),/核对预算与授权[\s\S]+调整实验定义/)
        assert.doesNotMatch(baselineAside(blind),/0.500000|BKS/)
        assert.match(baselineReport(blind),/基线半径总和[\s\S]*距 BKS（%）/)
        assert.match(targetResult({...blind,strategy:{target:.9}},blind.events[0]),/未达标/)
        const result=(r,g)=>datasetResults(r,{id:'P01',evaluation:ev(r.config.direction,1,g)},'','')
        for(const r of [old,blind]) {
          assert.match(result(r,0),/ · 达到 BKS/)
          assert.match(result(r,1e-16),/与 BKS 按六位小数显示一致，未达标/)
          assert.match(result(r,-1e-16),/超过 BKS/)
        }
        const atLimit=(r,target,gap)=>targetResult({...r,strategy:{target}},
          {id:'P01',evaluation:ev(r.config.direction,1,gap)})
        assert.match(atLimit(blind,1,1e-16),/未达标，差 1e-16%/)
        assert.match(atLimit(blind,1,0),/已达标/)
        assert.match(atLimit(blind,1,-1e-16),/已达标/)
        assert.match(atLimit(blind,.99,1e-16),/已达标/)
        assert.match(atLimit(blind,1.01,-1e-16),/未达标，差 0.01</)
        assert.match(atLimit(old,0,1e-16),/未达标，差 1e-16</)
        const good=blind.baseline
        for(const change of [{score:.6},{direction:'min'},
          {metrics:{radiusSum:.5,bks:1}},{metrics:{...good.metrics,signedGapPct:.5}},
          {metrics:{...good.metrics,signedGapPct:NaN}},{artifacts:{circles:[]}}]){
          const broken={...good,...change}
          const trial={...blind,baseline:broken}
          assert.equal(displayObjective(trial).metric,null)
          assert.equal(packingGap(blind,broken),null)
          assert.equal(targetResult(blind,{id:'P01',evaluation:broken}),'')
          assert.doesNotMatch(versionSolution(blind,{id:'P01',evaluation:broken}),/距 BKS|download=/)
        }
        const plot=r=>chart(versions(r),r.events[0],r)
        assert.equal(plot(old),plot(blind))
        """,
        text=True,
        check=True,
        timeout=10,
    )


def test_reviewed_solution_badge_only_follows_the_verified_best():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {candidateCheck} from './web/preflight.js'
        const evaluation={valid:true,metrics:{value:4},
          artifacts:{feasibility:{checked:true,passed:true}}}
        const solutionReview={version:'P07',metric:'value',saved:4,recheck:4,rerun:3}
        const r={status:'completed',config:{},best:'P07',solutionReview}
        const render=(record=r,result=evaluation,id='P07')=>candidateCheck(record,{id,evaluation:result})
        assert.match(render(),/可行解/)
        assert.doesNotMatch(render(),/复核/)
        assert.match(render({...r,status:'stopped'}),/可行解/)
        for(const change of [{version:'P08'},{metric:'missing'},{recheck:3},{saved:5},{rerun:null}])
          assert.doesNotMatch(render({...r,solutionReview:{...solutionReview,...change}}),/>可行解</)
        for(const change of [{solutionReview:null},{status:'running'},{best:'P06'}])
          assert.doesNotMatch(render({...r,...change}),/>可行解</)
        assert.doesNotMatch(render(r,evaluation,'P06'),/>可行解</)
        for(const change of [{valid:false},{metrics:{value:3}},{artifacts:{}},{searchGuard:{}}])
          assert.doesNotMatch(render(r,{...evaluation,...change}),/>可行解</)
        """,
        text=True,
        check=True,
    )
