"""Verify whole-project quality controls, consent and lineage without model calls."""

from test_budget_views import render


def test_project_search_modes_and_budget_changes_are_explicit():
    render(r"""
        const nodes={}
        const events={}
        const field=id=>nodes['#'+id]
        global.document={querySelector:key=>nodes[key]}
        const root=nodes['#strategy']={dataset:{qualitySearch:'',followNewBest:''},
          addEventListener:(type,listener)=>events[type]=listener,
          dispatchEvent:ev=>events[ev.type](ev),
          querySelectorAll:()=>[]}
        for (const id of [...Object.keys(search.presets.quick),'limit','attempt-hint','proportions',
          'preview','advanced','searchMode','search-mode-help','followNewBest','followup-help',
          'budget-advice','apply-budget-advice','solverSeconds']) {
          nodes['#'+id]={id,value:'',checked:false,get valueAsNumber(){return Number(this.value)},
            validity:{valid:true},classList:{toggle(){}},focus(){this.focused=true}}
        }
        field('limit').value=2
        field('searchMode').value='classic'
        configure(search)
        const [basic,advanced]=root.innerHTML.split('id="advanced"')
        assert.doesNotMatch(basic,/id="searchMode"/)
        assert.match(advanced,/id="searchMode"/)
        assert.match(advanced,/OpenEvolve 原生采样/)
        assert.match(advanced,/自适应搜索/)
        assert.equal(Object.hasOwn(strategyInput(),'qualitySearch'),false)
        const settings={limit:60,maxCalls:100,maxIterations:100,
          strategy:{...search.presets.deep,iterations:40,patience:0,migrationInterval:10,
            target:15,seconds:900}}
        field('solverSeconds').value=5
        events['strategy:project']({detail:{settings}})
        const original=strategyInput()
        assert.equal(original.migrationInterval,10)
        assert.match(field('budget-advice').textContent,/5 岛、种群 41、精英 10、每 4 代迁移 10%/)
        field('followNewBest').checked=true
        assert.equal(strategyInput().followNewBest,true)
        for (const mode of ['native','quality','adaptive']) {
          field('searchMode').value=mode
          events.input({target:field('searchMode')})
          const extras=mode==='quality'?{qualitySearch:true}:{qualitySearch:true,searchMode:mode}
          assert.deepEqual(strategyInput(),{...original,...extras})
          assert.equal(field('followNewBest').disabled,true)
        }
        assert.match(field('search-mode-help').textContent,/近期开发集反馈.*剩余预算/)
        assert.doesNotMatch(field('search-mode-help').textContent,/每 20 次/)
        events.click({target:{id:'apply-budget-advice',closest:()=>null}})
        const applied={...original,qualitySearch:true,searchMode:'adaptive',
          population:41,archive:10,migrationInterval:4}
        assert.deepEqual(strategyInput(),applied)
        assert.equal(field('limit').value,60)
        assert.equal(field('solverSeconds').value,5)
        assert.equal(field('islands').focused,true)
        assert.equal(field('apply-budget-advice').hidden,true)
        events['strategy:project']({detail:{settings:{...settings,strategy:applied}}})
        assert.deepEqual(strategyInput(),applied)
        assert.match(summary({strategy:applied,limit:60}),/自适应搜索/)
        events['strategy:project']({detail:{settings:{...settings,limit:2}}})
        assert.equal(field('searchMode').value,'classic')
        assert.match(field('budget-advice').textContent,/1 岛、种群 3、精英 1、关闭迁移/)
        assert.equal(field('apply-budget-advice').hidden,false)
        assert.equal(strategyInput().islands,5)
        events['strategy:project']({detail:{}})
        assert.equal(field('searchMode').value,'adaptive')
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
        const plan={...legacy,strategy,qualityContext:{version:1,referenceLimit:4},
          promptPreview:'<first request>',preview:{'solver.py#x':'<code>'}}
        for (const html of [planPage(plan),confirmation(plan)]) {
          assert.match(html,/质量搜索 · 含新最佳跟进/)
          assert.match(html,/最多 4 份参考版本的授权选区改动/)
          assert.match(html,/独立测试集、原始评测反馈及未授权代码留在本机/)
          assert.match(html,/首轮发送预览/)
          assert.match(html,/&lt;first request&gt;/)
          assert.doesNotMatch(html,/<first request>|评测反馈前 240 字/)
        }
        for (const [searchMode,label] of [['native','OpenEvolve 原生采样'],['adaptive','自适应搜索']]) {
          const qualityContext=searchMode==='adaptive'
            ?{version:3,referenceLimit:4,referenceFormat:'mechanisms'}:plan.qualityContext
          const selected={...plan,strategy:{...strategy,searchMode},qualityContext}
          assert.match(planPage(selected),/data-act="authorize" >/)
          assert.match(planPage({...selected,qualityContext:{...qualityContext,version:2}}),
            /data-act="authorize" disabled/)
          if (searchMode==='adaptive') {
            const full={...selected,study:{algorithmMode:'full',stages:[6]}}
            assert.match(prepared(full,false,''),/data-act="authorize" >/)
            const phased={...full,qualityContext:{...qualityContext,version:4}}
            assert.match(prepared(phased,false,''),/data-act="authorize" >/)
            const autonomous={...phased,qualityContext:{...phased.qualityContext,version:5}}
            assert.match(prepared(autonomous,false,''),/data-act="authorize" >/)
            for (const patch of [{version:6},{referenceFormat:null},{referenceLimit:5}]) {
              assert.match(prepared({...phased,qualityContext:{...phased.qualityContext,...patch}},false,''),
                /data-act="authorize" disabled/)
            }
            assert.match(prepared({...phased,promptPreview:''},false,''),/data-act="authorize" disabled/)
            for (const strategy of [legacy.strategy,{...selected.strategy,searchMode:'native'}]) {
              assert.match(prepared({...phased,strategy},false,''),/data-act="authorize" disabled/)
            }
            assert.match(planPage({...selected,qualityContext:plan.qualityContext}),
              /data-act="authorize" disabled/)
            assert.match(planPage({...selected,qualityContext:{...qualityContext,referenceFormat:null}}),
              /data-act="authorize" disabled/)
          }
          for (const show of [planPage,confirmation]) {
            assert.ok(show(selected).includes(label))
            assert.match(show(selected),/首轮发送预览/)
            assert.doesNotMatch(show(selected),/含新最佳跟进/)
          }
        }
        assert.match(planPage({...plan,qualityContext:null}),/data-act="authorize" disabled/)
        assert.match(planPage({...plan,promptPreview:null}),/data-act="authorize" disabled/)
        assert.match(planPage(legacy),/data-act="authorize" >/)
        assert.doesNotMatch(confirmation(legacy),/质量搜索|首轮发送预览/)
        assert.match(confirmation({...legacy,proposalContext:{}}),/指标名、实测值与限值/)
        const study={...plan,study:{kind:'batch',objective:'totalDistance',seconds:5,workers:6,stages:[2,6]}}
        for (const html of [planPage(study),confirmation(study)]) {
          assert.match(html,/车次、距离、筛选阶段、状态/)
          assert.doesNotMatch(html,/评测反馈前 240 字|指标名、实测值与限值/)
        }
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
        const adaptive={...native,parentSelection:'adaptive',selectionEvidence:{arm:'diverse'},
          references:[{...native.references[0],omittedGroups:1,omittedUnits:4,omittedHunks:2}]}
        const adaptiveHtml=researchDetail(record,adaptive)
        assert.match(adaptiveHtml,/自适应选择 · 探索不同分支/)
        assert.match(adaptiveHtml,/<details><summary>参考内容省略明细/)
        assert.match(adaptiveHtml,/1 组改动、4 个代码单元、2 个差异片段/)
    """)
