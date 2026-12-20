"""Render the actual workbench modules without network or model calls."""

import subprocess
from pathlib import Path


def node(script):
    subprocess.run(
        ["node", "--input-type=module"],
        input='import assert from "node:assert/strict"\n' + script,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=15,
    )


def test_folder_filter_limits_and_preview():
    node(r"""
        import {readFolder, fileTree, choices} from './web/project-views.js'
        function file(path, size=1, data=Buffer.from('a')) {
          return {webkitRelativePath:'root/'+path, size, arrayBuffer:async()=>data}
        }
        const ignored=['.git/conf.py','venv/lib/util.py','mod/__pycache__/a.py',
          '.env','.env.json','config/.env.local.py','node_modules/solve.py','build/solver.py',
          'dist/log.json','icon.png','data.xlsx','backup.py.bak','env/run.py','app/.venv/lib.py']
        const items=['pkg/solve.py','test.csv','dev.json','judge.py','uv.lock','setup.cfg','project.toml',
          'README.md','a.yaml','b.yml','c.ini','requirements.txt']
        const folder=await readFolder([...items,...ignored].map(path=>file(path)))
        assert.deepEqual(Object.keys(folder.files),items)
        assert.equal(folder.skipped,ignored.length)
        assert.equal(folder.root,'root')
        const html=fileTree(folder.files)
        assert.match(html,/<summary>pkg<\/summary>/)
        assert.match(html,/data-file="pkg\/solve.py"/)
        assert.doesNotMatch(html,/\.git|venv/)
        const targets=['judge.py#module','pkg/solve.py#module','pkg/solve.py#function:run','pkg/solve.py#block:x']
        const visible=name=>choices({targets},name,'judge.py:evaluate',new Set(targets.slice(2)))
        assert.doesNotMatch(visible('judge.py'),/<input/)
        assert.equal(visible('pkg/solve.py').match(/checked/g).length,2)
        assert.match(visible('pkg/solve.py'),/整个模块/)
        for (const path of ['../run.py','pkg/../../test.json','secrets.json','pkg\\\\x.py','x:alt.py']) {
          await assert.rejects(readFolder([file(path)]))
        }
        await assert.rejects(readFolder([file('bad.py',1,Buffer.of(0xff))]),/UTF-8/)
        const big=Buffer.alloc(1048577, 97)
        const large=await readFolder([file('pkg/x.py',big.length,big)])
        assert.equal(large.files['pkg/x.py'].length,big.length)
        await assert.rejects(readFolder([file('dev.json',big.length)]),/1 MiB/)
        await assert.rejects(readFolder(Array.from({length:257},(_,i)=>file(i+'.py'))),/256/)
        await assert.rejects(readFolder(Array.from({length:5},(_,i)=>file(i+'.py',1048576))),/4 MiB/)
    """)


def test_lineage_records_only_actual_edges_and_direction():
    node(r"""
        import {lineage} from './web/lineage.js'
        const row=(id,parent,score)=>({id,parent,best:id,evaluation:{valid:true,score}})
        const rows=[row('P00',null,-3),row('P01','P00',7),
          {...row('P02','P00',-3),best:'P01',island:2,migrant:true,fromIsland:1},
          {id:'P03',parent:'P01',verdict:'invalid_candidate',evaluation:{valid:false,score:99}},
          {id:'P04',parent:'missing',verdict:'timeout'}]
        const min=lineage(rows,rows[1],'min'), max=lineage(rows,rows[1],'max')
        const color=(html,id)=>html.split('data-pick="'+id+'"')[1].split('</g>')[0].match(/r="10" fill="([^"]+)"/)[1]
        assert.equal(color(min,'P00'),color(min,'P02'))
        assert.equal(color(min,'P00'),color(max,'P01'))
        assert.notEqual(color(min,'P00'),color(min,'P01'))
        assert.equal((min.match(/data-pick=/g)||[]).length,5)
        assert.equal((min.match(/class="best"/g)||[]).length,2)
        assert.equal((min.match(/stroke-dasharray/g)||[]).length,1)
        assert.match(min,/P00 → P02 · 迁移/)
        assert.match(min,/P01 → P03/)
        assert.doesNotMatch(min,/→ P04|P01 → P02|99/)
        assert.match(min,/aria-pressed="true" aria-label="P01 /)
        assert.match(min,/无效/)
        assert.match(min,/失败/)
        const chain=[rows[0]]
        for (let i=1;i<=1000;i++) chain.push(row('N'+i,chain.at(-1).id,i))
        const large=lineage(chain,chain.at(-1),'max')
        assert.equal((large.match(/data-pick=/g)||[]).length,1001)
        assert.doesNotMatch(large,/NaN|undefined/)
    """)


def test_old_single_file_tree_and_project_history():
    node(r"""
        import {historyList, exampleList, catalogPage} from './web/workbench.js'
        import {report, statuses} from './web/custom-results.js'
        const sources=[{demo:true,title:'例子',description:'Demo',id:'demo'},{demo:false,title:'本地',id:'hidden'}]
        const uploads={records:[],projectRecords:[{id:'abc',mode:'offline',title:'回放',status:'completed'}]}
        assert.equal(catalogPage(''),null)
        assert.equal(catalogPage('#new'),null)
        assert.equal(catalogPage('#examples'),'examples')
        assert.equal(catalogPage('#history'),'history')
        assert.equal(catalogPage('#run/'+'a'.repeat(32)),'history')
        const old = historyList({records:[{id:'a'.repeat(32),goal:'旧记录'}]}, {}, statuses)
        assert.ok(old.includes('#run/'+'a'.repeat(32)))
        assert.match(exampleList({},sources),/projects\?source=demo/)
        assert.doesNotMatch(exampleList({},sources),/hidden/)
        const html=historyList(uploads,{},statuses)
        assert.match(html,/离线回放/)
        assert.match(html,/projects\?run=abc/)
        const record={inputs:{goal:'goal',direction:'min',algorithm:'base'},baseline:{valid:true,score:5},
          status:'completed',count:1,best:'P00',events:[{id:'P01',phase:'started',parent:'P00'},
          {id:'P01',phase:'finished',parent:'P00',best:'P00',source:'new <algorithm>',diff:'+new',
           evaluation:{valid:true,score:6},verdict:'rejected'}]}
        const output=report(record,'P01')
        assert.match(output,/P00 → P01/)
        assert.match(output,/下载 P01/)
        assert.match(output,/new &lt;algorithm&gt;/)
        assert.doesNotMatch(output,/迁移亲本/)
    """)


def test_version_linkage_and_failure_do_not_offer_fake_code():
    node(r"""
        import {versions,outcome,ledger,confirmation} from './web/project-views.js'
        const config={title:'<title>',description:'<desc>',goal:'goal',direction:'min',test:'private.json',guards:{a:'min'}}
        const baseline={valid:true,score:4,metrics:{a:1}}
        const evaluation={valid:true,score:3,metrics:{a:2},feedback:'<feedback>'}
        const record={id:'run',config,mode:'offline',best:'P01',selected:'P00',baseline,limit:3,status:'completed',
          strategy:{iterations:3,islands:2,archive:1},stopReason:'calls',reason:'已用完模型调用预算',
          events:[{id:'P01',phase:'finished',island:2,parent:'P00',migrant:true,fromIsland:1,best:'P01',
            evaluation,hasVersion:true,verdict:'promoted',hypothesis:'<hypothesis>'},
            {id:'P02',phase:'finished',parent:'P01',hasVersion:false,verdict:'timeout',reason:'超时'}],
          testReport:{passed:false,baseline,candidate:evaluation,reason:'保护指标退化'}}
        const rows=versions(record)
        const html=outcome(record,rows,rows[1],{sources:{'main.py':'<code>'},diff:'+<code>',sha:'ab'})
        assert.match(html,/迁移亲本，岛 1 → 岛 2/)
        assert.match(html,/下载版本 P01/)
        assert.match(html,/download\?id=run&amp;pick=P01/)
        assert.match(html,/下载推荐版本 P00/)
        assert.match(html,/保护指标退化/)
        assert.match(html,/&lt;hypothesis&gt;/)
        assert.match(html,/&lt;feedback&gt;/)
        assert.doesNotMatch(html,/<title><title>|<code>|<hypothesis>|<feedback>|undefined/)
        const fail=outcome(record,rows,rows[2],{sources:{},receipt:{status:'timeout'}})
        assert.match(fail,/超时/)
        assert.match(fail,/提案回执/)
        assert.doesNotMatch(fail,/下载版本 P02|download[^"]*pick=P02/)
        const offline=ledger(record,rows,rows[1],true)
        assert.match(html,/离线回放 · 未调用模型/)
        assert.match(offline,/受控提案/)
        const bad={...rows[2],verdict:'invalid_response',reason:'模型回复不符合提案格式'}
        const rejected=outcome(record,rows,bad,{sources:{},receipt:{status:'invalid_response'}})
        assert.doesNotMatch(html+offline+rejected,/调用上限|模型调用预算|模型回复/)
        const actual=ledger({...record,mode:'codex'},rows,rows[1],true)
        assert.match(actual,/已用完模型调用预算/)
        assert.match(actual,/模型请求/)
        const text=confirmation({config,baseline,limit:7,preview:{'main.py#block:x':'<send>'},
          files:{'private.json':'__testdata__','judge.py':'__judge__'}})
        assert.match(text,/7 次/)
        assert.match(text,/main.py#block:x/)
        assert.match(text,/&lt;send&gt;/)
        assert.doesNotMatch(text,/__testdata__|__judge__|<desc>/)
    """)
