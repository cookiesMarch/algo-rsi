"""Exercise the browser's first discussion preview with local project data."""

import json
import subprocess
from pathlib import Path

from algo_rsi.projects import intake
from algo_rsi.server import Workspace


def test_designer_first_preview_and_existing_judge_path(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    files = {
        "solver.py": "def solve(case):\n    return case['due']\n",
        "dev.json": '[{"due": 3, "capacity": 5}]',
        "test.json": '[{"due": 5, "capacity": 9}]',
    }
    config = intake.inspect(files)["config"] | {"targets": [], "test": "test.json"}
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    draft = app.write(
        "/api/assistant/prepare", {"unified": True, "files": files, "config": config}
    )
    existing_files = files | {
        "judge.py": "def evaluate(run, data):\n    return {'valid': True, 'score': 0, 'direction': 'min'}\n"
    }
    existing = intake.inspect(existing_files)
    fixtures = json.dumps([files, config, draft, existing], ensure_ascii=False)
    result = subprocess.run(
        ["node", "--input-type=module"],
        cwd=repo,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        timeout=10,
        input=f"const [files,config,draft,existing]={fixtures}\n"
        + r"""
        import assert from 'node:assert/strict'
        import {openAssistant} from './web/assistant.js'
        import {intakeSummary} from './web/intake.js'
        import {confirmation,prepared} from './web/preflight.js'

        const budget='单次求解 ≤ 3 秒 · 搜索总时限 30 秒 · 调用上限 2 次'
        const readout=intakeSummary(existing,{...config},budget).split('<details')[0]
        assert.match(readout,/选择已有评测器/)
        assert.match(readout,/搜索总时限 30 秒/)
        const reuse=intakeSummary(existing,{...existing.config,goal:'最小化成本',description:''})
        assert.match(reuse,/复用 <code>judge\.py:evaluate/)
        assert.match(reuse,/data-intake="description"/)
        assert.doesNotMatch(reuse,/data-intake="assist"/)

        const plan={
          config:{...existing.config,goal:'最小化延误',solverSeconds:3},
          experiment:{description:'单机排程',constraints:'容量不得超过 5'},
          baseline:{score:4,valid:true},strategy:{seconds:30,iterations:2},limit:2,
          selftestGate:{blocked:true,status:'failed'}
        }
        const preflight=prepared(plan,false)
        assert.doesNotMatch(preflight,/plan-definition|预检通过/)
        assert.doesNotMatch(preflight,/容量不得超过 5/)
        assert.doesNotMatch(preflight,/查看发送范围|搜索上限 30 秒 · 最多请求 2 次/)
        assert.match(preflight,/自测通过后才能启动[\s\S]*data-act="start" disabled/)
        assert.match(confirmation(plan),/容量不得超过 5/)

        const nodes=new Map()
        const events={}
        const panel={
          setAttribute(){}, scrollIntoView(){}, querySelector(){return {}},
          addEventListener(key,handler){events[key]=handler},
          querySelectorAll(key){
            return key.includes('"region"') && selected?[{value:selected}]:[]
          }
        }
        const page={prepend(){},addEventListener(){}}
        nodes.set('page',page)
        nodes.set('solverSeconds',{value:'3'})
        let selected, markup
        Object.defineProperty(panel,'innerHTML',{set(value){
          markup=value
          for (const key of nodes.keys()) if (key.startsWith('assistant-')) nodes.delete(key)
          for (const [,key] of value.matchAll(/id="([^"]+)"/g))
            nodes.set(key,{value:'',focus(){}})
          if (nodes.has('assistant-direction')) nodes.get('assistant-direction').value='min'
        }})
        globalThis.document={getElementById:key=>nodes.get(key),createElement:()=>panel}
        let preview
        globalThis.fetch=async (url,request)=>{
          if (url.endsWith('/prepare')) return {ok:true,json:async()=>draft}
          assert.match(url,/\/preview$/)
          preview=JSON.parse(request.body)
          return {ok:true,json:async()=>({payload:{message:preview.message}})}
        }
        const click=key=>events.click({target:{closest:()=>({
          id:'assistant-'+key,hasAttribute:()=>false
        })}})
        const settle=()=>new Promise(setImmediate)
        const input={files,config,limit:2,strategy:{seconds:30}}
        await openAssistant(input,null,()=>{})
        assert.match(markup,/首轮需求/)
        assert.match(markup,/参数优化、算法增强和自主发现/)
        assert.match(markup,/搜索总时限.*30 秒/)
        assert.doesNotMatch(markup,/name="region"[^>]* checked/)
        click('preview')
        await settle()
        assert.equal(preview,undefined)
        assert.match(nodes.get('assistant-error').textContent,/勾选一个可进化范围/)
        selected='solver.py#function:solve'
        nodes.get('assistant-message').value='希望减少延误；超过容量的结果必须拒绝。'
        click('preview')
        await settle()
        assert.match(markup,/本轮将发送给 Codex 的内容/)
        assert.match(markup,/id="assistant-send"[^>]*disabled/)
        assert.deepEqual(preview.definition.targets,[selected])
        assert.equal(preview.designTests,true)
        assert.equal(preview.consent,false)
        assert.equal(preview.sample,false)
        assert.deepEqual(preview.read,[])
        process.stdout.write(JSON.stringify(preview))
        """,
    )
    preview = app.write("/api/assistant/preview", json.loads(result.stdout))["payload"]
    assert "减少延误" in json.dumps(preview, ensure_ascii=False)
    assert "test.json" not in json.dumps(preview, ensure_ascii=False)
    assert app.assistant.calls == 0


def test_project_review_dependency_focus_and_inferred_scope_require_selection():
    repo = Path(__file__).resolve().parents[1]
    files = {
        "solver.py": "def solve(data):\n    return data\n",
        "judge.py": "def evaluate(run, data):\n    return run(data)\n",
        "dev.json": "[1]",
    }
    inspected = intake.inspect(files)
    assert inspected["config"]["evaluator"] and inspected["config"]["targets"]
    subprocess.run(
        ["node", "--input-type=module"],
        cwd=repo,
        check=True,
        text=True,
        timeout=10,
        input=f"const inspected={json.dumps(inspected, ensure_ascii=False)}\n"
        + r"""
        import assert from 'node:assert/strict'
        const trace=[]
        const nodes=new Map()
        const node=id=>({
          id, hidden:false, classList:{contains:()=>false},
          querySelector:()=>node('child'), querySelectorAll:()=>[],
          addEventListener(){}, insertAdjacentHTML(){}, setAttribute(){},
          scrollIntoView(options){trace.push(['scroll',id,options])},
          focus(options){trace.push(['focus',id,options])}
        })
        globalThis.document={
          body:node('body'), addEventListener(){},
          getElementById(key){return this.querySelector('#'+key)},
          querySelector(selector){
            if(!nodes.has(selector)) nodes.set(selector,node(selector.slice(1)))
            return nodes.get(selector)??null
          }
        }
        globalThis.location={search:'',pathname:'/projects'}
        globalThis.fetch=()=>new Promise(()=>{})
        globalThis.setInterval=()=>0
        const {focusReviewField,initialTargets,readGuards,datasetOptions,needsSourceReview,dependencyNotice}=await import('./web/projects.js')

        const intake={environment:{dependencies:['p==1','q==2']}}
        assert.equal(dependencyNotice({}),'')
        assert.equal(dependencyNotice({intake:{environment:{dependencies:[]}}}),'')
        assert.equal(dependencyNotice({intake}),'')
        assert.equal(dependencyNotice({intake,nativeSearch:{}}),'')
        assert.equal(dependencyNotice({intake:{environment:{error:'bad'}}}),'bad')
        focusReviewField('dependencies')
        assert.deepEqual(trace.map(entry=>entry[1]),['trusted','trusted'])

        trace.length=0
        focusReviewField('scope')
        assert.equal(nodes.get('#scope-options').open,true)
        assert.equal(trace[1][0],'focus')
        const guards={qty:'min',active:'max'}, searchGuards={qty:'min'}
        const config={...inspected.config,test:'withheld.json',guards,searchGuards}
        const locked={config,nativeSearch:{developmentCount:9},
          get files(){throw Error('The summary must not read any data file')}}
        assert.deepEqual(datasetOptions(locked),{
          development:[['dev.json','dev.json · 9 个实例']],test:[['withheld.json','withheld.json']]})
        for(const lock of [{fixedSeconds:200},{reused:true},{bound:true}])
          assert.deepEqual(datasetOptions({...lock,config:{development:'dev.json'}}),{
            development:[['dev.json','dev.json']],test:[['','无']]})
        const files=Object.fromEntries(['rsi.json','rsi-budget.json','rsi-checks.json','strategy.json',
          'sources.json','solver.py','dev.json','more/data.csv','withheld.json'].map(name=>[name,'']))
        const options=datasetOptions({config,files})
        assert.deepEqual(options.development.map(([value])=>value),['','dev.json','more/data.csv','withheld.json'])
        assert.deepEqual(options.test,[['','无'],...options.development.slice(1)])
        assert.equal(needsSourceReview(locked,config),false)
        assert.equal(needsSourceReview(locked,{...config,test:''}),false)
        for (const patch of [{entry:''},{development:''},{development:config.test},{entry:'judge.py:solve'}])
          assert.equal(needsSourceReview(locked,{...config,...patch}),true)
        const issueMeta={config,intake:{issues:[{field:'development'}]}}
        assert.equal(needsSourceReview(issueMeta,config),true)
        assert.equal(needsSourceReview(issueMeta,{...config,development:'new.csv'}),false)
        assert.deepEqual(readGuards(locked,true),{guards,searchGuards})
        assert.deepEqual(readGuards({config,fixedSeconds:200},true),{guards,searchGuards})
        const row=(input,search,test)=>({querySelector:key=>({
          value:{input,'[data-guard-stage=search]':search,'[data-guard-stage=test]':test}[key]})})
        const rows=[row('qty','min','max')]
        nodes.set('#guards',{...node('guards'),children:rows})
        focusReviewField('searchGuards')
        assert.notEqual(nodes.get('#advanced')?.open,true)
        assert.equal(nodes.get('#guard-settings').open,true)
        nodes.get('#guard-settings').open=false
        const edited=readGuards(inspected,true)
        assert.equal(edited.searchGuards.qty,'min')
        assert.equal(edited.guards.qty,'max')
        rows.push(row('qty','','min'))
        assert.throws(()=>readGuards(inspected,true),/重复/)
        assert.equal(nodes.get('#guard-settings').open,true)
        assert.notEqual(nodes.get('#advanced')?.open,true)
        assert.deepEqual(readGuards(locked,true),{guards,searchGuards})
        assert.deepEqual(initialTargets(inspected),[])
        assert.deepEqual(initialTargets({...inspected,config:{...inspected.config,evaluator:''}}),[])
        assert.deepEqual(initialTargets(inspected,true),inspected.config.targets)
        assert.deepEqual(initialTargets({...inspected,nativeSearch:{algorithmMode:'full'}}),inspected.config.targets)
        assert.deepEqual(initialTargets({...inspected,intake:{configured:['targets']}}),inspected.config.targets)
        """,
    )
