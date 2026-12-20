"""Render E3 exploration tasks and verify the scope of user consent."""

from test_budget_views import render


def test_adaptive_task_labels_are_readable_and_keep_legacy_labels():
    render(r"""
        const {researchDetail}=await import('./web/research.js')
        const record={strategy:{qualitySearch:true,searchMode:'adaptive'}}
        const tasks=[
          ['deepen','深入现有机制'],['innovation','算子与结构创新'],
          ['combination','分支组合'],['independent','独立设计']
        ]
        for (const [explorationType,label] of tasks) {
          const html=researchDetail(record,{explorationType})
          assert.ok(html.includes(label))
          assert.ok(!html.includes(explorationType))
        }
        const historic={strategy:{qualitySearch:true}}
        assert.match(researchDetail(historic,{explorationType:'operator'}),/算子改写/)
        assert.match(researchDetail(historic,{explorationType:'combination'}),/分支组合/)
    """)


def test_adaptive_consent_describes_scope_without_expanding_legacy_consent():
    render(r"""
        const strategy={...search.presets.quick,qualitySearch:true}
        const plan={
          config:{entry:'solver.py:solve',targets:['solver.py#x'],direction:'min'},
          baseline:{valid:true,score:42},limit:4,
          promptPreview:'<frozen request>',strategy,
          qualityContext:{version:1,referenceLimit:4}
        }
        const adaptive=confirmation({
          ...plan,strategy:{...strategy,searchMode:'adaptive'},
          qualityContext:{version:3,referenceLimit:4,referenceFormat:'mechanisms'}
        })
        for (const text of ['独立设计可重写授权范围内的算法','接口、资源和硬约束',
          '只引用本实验既往获准的开发集评测、重复和失败摘要',
          '固定评测器、原始数据、独立测试集、原始评测反馈及未授权代码留在本机']) assert.ok(adaptive.includes(text),text)
        assert.doesNotMatch(adaptive,/frozen request/)
        assert.doesNotMatch(confirmation(plan),/独立设计|搜索记忆/)
        assert.doesNotMatch(confirmation({...plan,strategy:{...strategy,searchMode:'native'}}),
          /独立设计|搜索记忆/)
    """)


def test_phased_search_discloses_budget_and_only_displays_recorded_decisions():
    render(r"""
        const {planPage,versions,outcome}=await import('./web/project-views.js')
        const plan={
          ticket:"t",token:"k",provider:"codex",preview:{'f.py#x':'code'},config:{entry:'f.py:solve',description:'示例',targets:['f.py#x'],direction:'min'},
          baseline:{valid:true,score:42},limit:4,promptPreview:'<request>',
          strategy:{...search.presets.quick,qualitySearch:true,searchMode:'adaptive'},
          qualityContext:{version:4,referenceLimit:4,referenceFormat:'mechanisms'}
        }
        const old={...plan,qualityContext:{...plan.qualityContext,version:3}}
        for (const view of [confirmation,summary]) {
          assert.match(view(plan),/广泛探索、深入优化、突破停滞和精细收敛/)
          assert.match(view(plan),/调用上限 4 次/)
          assert.doesNotMatch(view(plan),/每 20 次/)
          assert.match(view(old),/每 20 次/)
          assert.doesNotMatch(view(old),/精细收敛/)
        }
        assert.match(planPage(plan),/data-act="start">/)
        const inspect=(base,phaseDecision)=>{
          const record={...base,id:'example',mode:'codex',status:'completed',best:'P01',
            selected:'P01',events:[{id:'P01',parent:'P00',phase:'finished',verdict:'promoted',
              explorationType:'independent',phaseDecision,evaluation:{valid:true,score:40}}]}
          const rows=versions(record)
          return outcome(record,rows,rows[1]).split('class="research-detail"')[1].split('</details>')[0]
        }
        const decision={phase:'breakthrough',task:'independent',remaining:3,
          reason:'stall',weights:[15,30,20,35]}
        assert.match(inspect(plan,decision),/独立设计.*突破停滞.*近期未见明显改善.*预计剩余 3 次请求（含本轮）/s)
        for (const html of [inspect(old,decision),inspect(plan,null),
          inspect(plan,{...decision,phase:'<unknown>'})]) {
          assert.doesNotMatch(html,/突破停滞|预计剩余|<unknown>/)
        }
    """)
