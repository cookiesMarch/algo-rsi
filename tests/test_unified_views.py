"""Exercise both entry points against the same display contracts."""

import subprocess
from pathlib import Path


def render(script):
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import * as files from './web/custom-results.js'
        import * as project from './web/project-views.js'
        const base={id:'exp',limit:4,preflight:{durationMs:12},
          baseline:{valid:true,score:7,scores:[7],metrics:{distance:7}},
          strategy:{iterations:4,target:0,islands:2,archive:3}}
        const cfg={goal:'<goal>',description:'Safe task',direction:'min'}
        const single={...base,count:1,testCount:1,inputs:{...cfg,limit:4,
          strategy:base.strategy,algorithm:'<send>',evaluator:'never-send',
          testText:'never-send',format:'json'}}
        const repo={...base,ticket:"t",token:"k",provider:"codex",promptPreview:'hello',strategy:{...base.strategy,seconds:90},config:{...cfg,title:'Example',entry:'solver.py:solve',
          test:'holdout.json',development:'cases.json',evaluator:'judge.py:evaluate',
          guards:{lost:'min'}},files:{'holdout.json':'never-send','judge.py':'never-send'},
          preview:{'solver.py#function:solve':'<send>'}}
        const event={id:'P01',best:'P01',parent:'P00',verdict:'promoted',
          hasVersion:true,source:'winner',phase:'finished',evaluation:{valid:true,score:1}}
        const done={status:'completed',events:[event],best:'P01',selected:'P00',
          selectedSource:'base',bestSource:'winner',reason:'已达到有效迭代上限',stopReason:'iterations'}
        """ + script,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )


def test_both_previews_stop_before_authorization():
    render(r"""
        for(const [view,input,action] of [[files,single,'confirm'],[project,repo,'start']]){
          const page=view.planPage(input)
          if(view===files) assert.match(page,/预检通过/)
          else assert.doesNotMatch(page,/预检通过/)
          assert.match(page,/基线报告/)
          assert.match(page,/可行性未验证/)
          if(view===files) assert.match(page,/data-act="edit"/)
          assert.ok(page.includes('data-act="'+action+'"'))
          assert.doesNotMatch(page,/undefined/)
          if(view===files) assert.doesNotMatch(page,/data-act="start"/)
          else assert.doesNotMatch(page,/data-act="edit"|id="consent"|data-act="start" disabled/)
          assert.match(view.planPage(input,true),/disabled/)
          const dialog=view.confirmation(input)
          assert.match(dialog,/4 次/)
          assert.match(dialog,/&lt;send&gt;/)
          assert.doesNotMatch(dialog,/never-send|<goal>|undefined/)
        }
        assert.doesNotMatch(project.planPage(repo),/查看发送范围|solver.py#function:solve/)
        assert.match(project.planPage(repo),/lost 不增加/)
    """)


def test_diagnostic_baseline_never_authorizes_failed_or_stale_selftests():
    render(r"""
        import {authorized,authorization} from './web/workbench.js'
        const row={name:'合成正例',expectedScore:70,valid:true,score:7,status:'failed'}
        for(const status of ['failed','required','stale','error','running']){
          const plan={...repo,selftestGate:{blocked:true,status},selftest:{status:'failed',rows:[row]}}
          const page=project.planPage(plan)
          assert.match(page,/基线报告/)
          assert.match(page,/评测器自测 · 待处理/)
          assert.match(page,/data-act="start" disabled/)
          assert.equal(authorized(plan),false)
          assert.throws(()=>authorization(plan),/评测器自测/)
          if(status==='failed') assert.match(page,/预期 70 · 实际 7/)
          else assert.doesNotMatch(page,/预期 70 · 实际 7/)
        }
        assert.match(project.planPage({...repo,selftestGate:{blocked:false,status:'passed'}}),
          /评测器自测 · 通过[\s\S]*data-act="start">/)
    """)


def test_development_winner_and_delivery_are_independent():
    render(r"""
        const r={...repo,...done,mode:'offline',testReport:{passed:false,reason:'退化'}}
        const rows=project.versions(r)
        const p=project.outcome(r,rows,rows[0],{sha:'base'})
        const f=files.report({...single,...done,generalization:{passed:false,reason:'regression'}},'P00')
        for(const html of [p,f]){
          assert.match(html,/开发最佳 P01/)
          assert.match(html,/未达标，差 1/)
          assert.match(html,/保留基线 P00/)
          assert.match(html,/独立复评未通过/)
          assert.match(html,/有效迭代上限/)
          assert.match(html,/id="curve"/)
          assert.doesNotMatch(html,/id="curve" open/)
          assert.equal(html.split('保留基线 P00').length,2)
          assert.equal((html.match(/data-pick="P00"[^>]*aria-pressed="true"/g)||[]).length,2)
          assert.doesNotMatch(html,/undefined|NaN/)
        }
        assert.match(p,/离线回放/)
        assert.match(p,/pick=P01"[^>]*>下载开发最佳 P01/)
        assert.match(p,/pick=P00"[^>]*>下载推荐版本 P00/)
        assert.match(f,/data-act="best"/)
        assert.match(f,/data-act="selected"/)
        const interrupted=files.report({...single,...done,status:'interrupted'},'P01')
        assert.doesNotMatch(interrupted,/data-act="selected"|推荐 P01/)
        const supplement=files.report({...single,...done,supplement:{assessment:{passed:true,reason:'passed'}}},'P01')
        assert.match(supplement,/事后复评/)
        assert.doesNotMatch(supplement,/独立复评通过|推荐 P01/)
    """)


def test_success_no_holdout_and_incomplete_run():
    render(r"""
        const winner={...event,evaluation:{valid:true,score:10,artifacts:{
          feasibility:{checked:true,passed:true}}}}
        const trial={...single,...done,inputs:{...single.inputs,direction:'max'},
          events:[winner],userRules:true,frozen:'P01',selected:'P01',
          selectedSource:'winner',generalization:{passed:true,reason:'passed'}}
        const accepted=files.report(trial,'P01')
        assert.match(accepted,/独立复评通过/)
        assert.match(accepted,/按用户规则通过/)
        assert.doesNotMatch(accepted,/可行性已验证/)
        assert.match(accepted,/开发目标分 ≥ 0/)
        assert.match(accepted,/下载推荐版本 P01/)
        assert.equal(files.recommendation(trial).source,'winner')
        const absent=files.report({...trial,testCount:0,frozen:null,selected:'P00',
          selectedSource:'base',generalization:{reason:'not_provided'}},'P01')
        assert.match(absent,/泛化未验证/)
        assert.match(absent,/下载实验最佳 P01/)
        assert.doesNotMatch(absent,/下载推荐版本|保留基线/)
        const r={...repo,...done,status:'interrupted',
          events:[{id:'P01',phase:'started',parent:'P00'}],best:'P00'}
        const rows=project.versions(r)
        const html=project.outcome(r,rows,rows[1],null)
        assert.match(html,/运行中断/)
        assert.doesNotMatch(html,/下载推荐版本|下载版本 P01|pick=P01"/)
    """)


def test_bundled_runs_retain_distinct_decisions():
    render(r"""
        import {readFileSync} from 'node:fs'
        const load=path=>JSON.parse(readFileSync('evidence/'+path+'.json','utf8'))
        const dir='projects/63f752bca03c453db3e0aac6a1aa9a8a/'
        const run={...load(dir+'record'),trustedBenchmark:true}
        const rows=project.versions(run)
        const html=project.outcome(run,rows,rows[1],load(dir+'P01'))
        assert.match(html,/实验最佳 P02/)
        assert.match(html,/未达标，差 21\.6/)
        assert.match(html,/下载实验最佳 P02/)
        assert.match(html,/泛化未验证/)
        assert.doesNotMatch(html,/下载推荐版本 P00/)
        assert.match(html,/下载版本 P01/)
        const archive=files.report({...load('custom/record'),
          supplement:load('custom/independent')},'P02')
        assert.match(archive,/事后复评/)
        assert.match(archive,/下载开发最佳 P01/)
        assert.doesNotMatch(archive,/下载推荐版本|独立复评通过/)
    """)



def test_live_search_time_uses_only_recorded_event_values():
    render(r"""
        const run={...repo,...done,status:'running',elapsed:null,events:[
          {...event,elapsed:14}, {...event,id:'P02',elapsed:18.2},
          {...event,id:'P03',phase:'started',elapsed:null}]}
        const ledger=r=>{
          const rows=project.versions(r)
          return project.ledger(r,rows,rows[0],true)
        }
        assert.match(ledger(run),/已记录用时<\/dt><dd>18.2 秒/)
        assert.match(ledger({...run,elapsed:20}),/搜索耗时<\/dt><dd>20 秒/)
        assert.match(ledger({...run,events:[]}),/搜索耗时<\/dt><dd>—/)
        assert.match(ledger({...run,status:'completed',elapsed:22}),/搜索耗时<\/dt><dd>22 秒/)
        assert.doesNotMatch(ledger({...run,status:'completed'}),/已记录用时/)
    """)


def test_ordinary_project_lead_shows_a_short_escaped_goal():
    render(r"""
        const detail='配送'.repeat(40)+'完整末尾'
        const run={...repo,...done,config:{...repo.config,goal:'<目标>\n'+detail}}
        const rows=project.versions(run)
        const html=project.outcome(run,rows,rows[0])
        assert.match(html,/&lt;目标&gt; 配送.*…<\/p>/)
        assert.doesNotMatch(html,/<目标>|完整末尾/)
        assert.equal(html.split('&lt;目标&gt;').length,2)
        assert.doesNotMatch(files.report({...single,...done},'P00'),/&lt;goal&gt;/)
    """)
