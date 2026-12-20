"""Verify whole-project quality controls, consent and lineage without model calls."""

from test_budget_views import render


def test_adaptive_project_import_and_reuse_preserve_budget_and_user_edits():
    render(r"""
        const nodes={}
        const events={}
        const field=id=>nodes['#'+id]
        global.document={querySelector:key=>nodes[key]}
        const root=nodes['#strategy']={dataset:{qualitySearch:''},
          addEventListener:(type,listener)=>events[type]=listener,
          dispatchEvent:ev=>events[ev.type](ev),
          querySelectorAll:()=>[]}
        for (const id of [...Object.keys(search.presets.quick),'limit','attempt-hint','proportions',
          'preview','advanced','solverSeconds']) {
          nodes['#'+id]={id,value:'',get valueAsNumber(){return Number(this.value)},classList:{toggle(){}}}
        }
        const edit=(id,value)=>{
          field(id).value=value
          events.input({target:field(id)})
        }
        const importProject=(settings,editing=false)=>events['strategy:project']({detail:{settings,editing}})
        field('limit').value=2
        configure(search)
        assert.doesNotMatch(root.innerHTML,/搜索方式|followNewBest|采用预算建议|apply-budget-advice|搜索强度|data-preset/)
        assert.equal(strategyInput().qualitySearch,true)
        assert.equal(strategyInput().searchMode,'adaptive')

        // Registered sources and matched folder uploads both supply nativeSearch.
        const {readFileSync}=await import('node:fs')
        const original=JSON.parse(readFileSync('examples/gh1000-e/strategy.json','utf8'))
        const settings={...original,maxCalls:100,maxIterations:100}
        const snapshot=structuredClone(settings)
        field('solverSeconds').value=5
        importProject(settings)
        const applied={...original.strategy,qualitySearch:true,searchMode:'adaptive',
          islands:5,population:41,archive:10,migrationInterval:4,migrationRate:10}
        const registered={...applied,iterations:60,islands:6,population:61,archive:15,migrationInterval:5}
        assert.deepEqual(strategyInput(),registered)
        assert.equal(field('limit').value,60)
        assert.equal(field('solverSeconds').value,5)
        const plan={config:{direction:'min'},baseline:{score:100},strategy:registered,limit:60,
          originalStrategy:settings.strategy}
        assert.match(confirmation(plan),/超时未完成的提案不参与选优/)
        assert.match(confirmation(plan),/经典搜索.*自适应搜索/)
        assert.match(confirmation(plan),/有效迭代上限 40 → 60/)
        assert.match(confirmation(plan),/最多 60 轮有效迭代，不超过实际请求次数/)
        edit('limit',40)
        assert.deepEqual(strategyInput(),applied)
        assert.match(confirmation({...plan,strategy:applied,limit:40}),/5 岛.*种群 41.*精英 10.*每 4 代迁移 10%/)

        edit('limit',2)
        assert.deepEqual(strategyInput(),{...applied,iterations:2,islands:1,population:3,archive:1,
          migrationRate:0,migrationInterval:2})
        edit('limit',60)
        assert.deepEqual(strategyInput(),registered)
        edit('population',3)
        assert.equal(strategyInput().islands,3)
        assert.equal(strategyInput().archive,3)
        edit('islands',4)
        assert.throws(()=>strategyInput(),/种群容量不能小于岛屿数或精英容量/)
        assert.equal(field('islands').value,4)
        assert.equal(field('population').value,3)
        assert.equal(field('advanced').open,true)
        edit('population',75)
        edit('archive',16)
        edit('islands',3)
        edit('migrationInterval',9)
        edit('migrationRate',7)
        edit('seed',350)
        edit('seconds',600)
        edit('target',55)
        edit('limit',30)
        importProject(structuredClone(settings),true)
        assert.deepEqual(strategyInput(),{...original.strategy,iterations:30,seconds:600,target:55,
          qualitySearch:true,searchMode:'adaptive',population:75,archive:16,islands:3,
          migrationInterval:9,migrationRate:7,seed:350})
        assert.equal(field('limit').value,30)
        assert.deepEqual(settings,snapshot)

        // A reused draft requires a new limit, never an inherited authorization.
        for (const legacy of [{followNewBest:true},{qualitySearch:true},
          {qualitySearch:true,searchMode:'native'},{}]) {
          importProject({strategy:{...original.strategy,iterations:5,patience:3,...legacy},reused:true})
          assert.equal(field('limit').value,'')
          edit('limit',40)
          assert.deepEqual(strategyInput(),{...original.strategy,iterations:5,patience:3,
            ...(Object.keys(legacy).length?legacy:{qualitySearch:true,searchMode:'adaptive'})})
        }
        importProject({...settings,limit:null})
        assert.equal(field('limit').value,'')
        edit('limit',40)
        assert.deepEqual(strategyInput(),applied)
        importProject(null)
        assert.equal(strategyInput().searchMode,'adaptive')
        assert.equal(strategyInput().iterations,2)
    """)


def test_quality_search_authorization_and_actual_lineage():
    render(r"""
        const {prepared}=await import('./web/preflight.js')
        const {planPage,versions,outcome}=await import('./web/project-views.js')
        const config={entry:'solver.py:solve',goal:'降低误差',description:'受控样例',
          development:'dev.json',targets:['solver.py#x'],direction:'min'}
        const strategy={...search.presets.quick,qualitySearch:true}
        const baseline={valid:true,score:12,metrics:{}}
        const legacy={config,baseline,limit:4,strategy:search.presets.quick}
        const plan={...legacy,ticket:"t",token:"k",provider:"codex",strategy,qualityContext:{version:1,referenceLimit:4},
          promptPreview:'<first request>',preview:{'solver.py#x':'<code>'}}
        const grant=confirmation(plan)
        assert.match(grant,/质量搜索 · 含新最佳跟进/)
        assert.match(grant,/最多 4 份参考版本的授权选区改动/)
        assert.match(grant,/独立测试集、原始评测反馈及未授权代码留在本机/)
        assert.match(grant,/首轮发送预览/)
        assert.doesNotMatch(grant,/<first request>|评测反馈前 240 字/)
        assert.equal(grant.split('&lt;first request&gt;').length,2)
        assert.match(planPage(plan),/<details class="launch-preview">[\s\S]*首轮发送预览[\s\S]*&lt;first request&gt;/)
        for (const [searchMode,label] of [['native','OpenEvolve 原生采样'],['adaptive','自适应搜索']]) {
          const qualityContext=searchMode==='adaptive'
            ?{version:3,referenceLimit:4,referenceFormat:'mechanisms'}:plan.qualityContext
          const selected={...plan,strategy:{...strategy,searchMode},qualityContext}
          assert.match(planPage(selected),/data-act="start">/)
          assert.match(planPage({...selected,qualityContext:{...qualityContext,version:2}}),
            /data-act="start" disabled/)
          if (searchMode==='adaptive') {
            const full={...selected,study:{algorithmMode:'full',stages:[6]}}
            assert.match(prepared(full,false,''),/data-act="start">/)
            const phased={...full,qualityContext:{...qualityContext,version:4}}
            assert.match(prepared(phased,false,''),/data-act="start">/)
            const autonomous={...phased,qualityContext:{...phased.qualityContext,version:5}}
            assert.match(prepared(autonomous,false,''),/data-act="start">/)
            for (const patch of [{version:6},{referenceFormat:null},{referenceLimit:5}]) {
              assert.match(prepared({...phased,qualityContext:{...phased.qualityContext,...patch}},false,''),
                /data-act="start" disabled/)
            }
            assert.match(prepared({...phased,promptPreview:''},false,''),/data-act="start" disabled/)
            for (const strategy of [legacy.strategy,{...selected.strategy,searchMode:'native'}]) {
              assert.match(prepared({...phased,strategy},false,''),/data-act="start" disabled/)
            }
            assert.match(planPage({...selected,qualityContext:plan.qualityContext}),
              /data-act="start" disabled/)
            assert.match(planPage({...selected,qualityContext:{...qualityContext,referenceFormat:null}}),
              /data-act="start" disabled/)
          }
          const confirmationHtml=confirmation(selected)
          assert.ok(confirmationHtml.includes(label))
          assert.match(confirmationHtml,/首轮发送预览/)
          assert.doesNotMatch(confirmationHtml,/含新最佳跟进/)
        }
        assert.match(planPage({...plan,qualityContext:null}),/data-act="start" disabled/)
        assert.match(planPage({...plan,promptPreview:null}),/data-act="start" disabled/)
        assert.match(planPage(legacy),/data-act="start" disabled/)
        assert.doesNotMatch(confirmation(legacy),/质量搜索|首轮发送预览/)
        assert.match(confirmation({...legacy,proposalContext:{}}),/指标名、实测值与限值/)
        const study={...plan,study:{kind:'batch',objective:'totalDistance',seconds:5,workers:6,stages:[2,6]}}
        const studyGrant=confirmation(study)
        assert.match(studyGrant,/车次、距离、筛选阶段、状态/)
        assert.doesNotMatch(studyGrant,/评测反馈前 240 字|指标名、实测值与限值/)
        assert.match(confirmation(plan),/违规标记和观测分数/)
        assert.doesNotMatch(confirmation(plan),/筛选阶段、状态/)
        const best={id:'P02',parent:'P01',phase:'finished',island:2,verdict:'promoted',
          evaluation:{valid:true,score:10},parentSelection:'stagnationNovelty',
          selectionEvidence:{parentUses:1,attemptsSinceBest:8,noveltyAfter:6},
          references:[{id:'P00',role:'crossIsland',island:1},{id:'P01',role:'behavior',island:2}]}
        const record={...plan,id:'quality',status:'completed',mode:'offline',
          best:'P02',selected:'P02',events:[{...best,id:'P01',parent:'P00'},best]}
        const rows=versions(record)
        const report=outcome(record,rows,rows.at(-1),{receipt:{prompt:'<actual request>'}})
        for (const evidence of ['停滞时尝试较少使用的其他版本','亲本此前使用 1 次','距上次刷新 8 次尝试',
          '参考程序','跨岛程序 · 岛 1','结构差异参考 · 岛 2','&lt;actual request&gt;']) assert.ok(report.includes(evidence),evidence)
        assert.doesNotMatch(report,/<actual request>|结构与行为参考/)
        for (const instances of [42,{},[null]]) {
          const custom={...rows.at(-1),evaluation:{...best.evaluation,artifacts:{instances}}}
          const detail=outcome(record,[...rows.slice(0,-1),custom],custom)
          assert.match(detail,/结构差异参考/)
          assert.doesNotMatch(detail,/算法自报/)
        }
        const {researchDetail}=await import('./web/research.js')
        assert.match(researchDetail({...record,study:{algorithmMode:'full'}},best),/结构与行为参考/)
        const native={...best,parentSelection:'native',references:[{id:'P00',role:'native',island:1}]}
        const nativeHtml=researchDetail(record,native)
        assert.match(nativeHtml,/OpenEvolve 原生采样/)
        assert.match(nativeHtml,/OpenEvolve 原生参考/)
        assert.doesNotMatch(nativeHtml,/参考内容省略明细/)
        const exchanged={...native,selectionEvidence:{exchangeReference:'P10'},references:[{id:'P10',role:'native'}]}
        assert.match(researchDetail(record,exchanged),/跨分支补充参考/)
        assert.doesNotMatch(researchDetail(record,{...exchanged,references:[{id:'P10',promptWithheld:true}]}),/跨分支补充参考/)
        const adaptive={...native,parentSelection:'adaptive',selectionEvidence:{arm:'diverse'},
          references:[{...native.references[0],omittedGroups:1,omittedUnits:4,omittedHunks:2}]}
        const adaptiveHtml=researchDetail(record,adaptive)
        assert.match(adaptiveHtml,/自适应选择 · 探索不同分支/)
        assert.match(adaptiveHtml,/<details><summary>参考内容省略明细/)
        assert.match(adaptiveHtml,/1 组改动、4 个代码单元、2 个差异片段/)
    """)
