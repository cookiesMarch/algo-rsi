"""Render saved research memory in the established experiment report."""

from test_budget_views import render


def test_research_memory_links_measured_versions_and_leaves_old_reports_alone():
    render(r"""
        const {exploration}=await import('./web/exploration.js')
        const {versions}=await import('./web/project-views.js')
        const {researchJournal}=await import('./web/research.js')
        const e=(score,value)=>({valid:true,score,metrics:{value}})
        const events=[
          {id:'P01',parent:'P00',phase:'finished',hasVersion:true,evaluation:e(91,11)},
          {id:'P02',parent:'P01',phase:'finished',hasVersion:false,reason:'<guard>',
            research:{claim:{mechanism:'候选筛选规则',expected:'降低耗时'},
              observation:{valid:false,verdict:'invalid_candidate'}}},
          {id:'P03',parent:'P01',phase:'finished',hasVersion:true,evaluation:e(80,12),
            hypothesis:'减少重复计算',
            research:{claim:{observation:'<img src=x onerror=alert(1)>',
              mechanism:'<script>x</script>',expected:'提高吞吐'},
              observation:{valid:true,score:80}}}
        ]
        const base={id:'case',status:'completed',config:{direction:'min'},best:'P03',events,
          baseline:e(100,10),displayObjective:{metric:'value',label:'目标值',direction:'max',digits:2}}
        const original=JSON.stringify(base)
        const showReport=(record,technical=null)=>{
          const rows=versions(record)
          const html=exploration(record,rows,rows.at(-1),'进化树','结果',technical)
          assert.equal([...html.matchAll(/data-explore=/g)].length,4)
          assert.ok(html.indexOf('data-panel="tree"')<html.indexOf('id="curve"'))
          return html.split('data-panel="overview"')[1].split('data-panel="tree"')[0]
        }
        const memory=showReport(base)
        assert.doesNotMatch(memory,/研究记忆|最近一次未计分|下一步验证|候选筛选规则|P02/)
        assert.match(memory,/P01 → P03 · 查看 Diff.*目标值 11\.00 → 12\.00/)
        assert.match(memory,/减少重复计算/)
        assert.match(memory,/提高吞吐/)
        assert.match(memory,/&lt;img src=x onerror=alert\(1\)&gt;/)
        assert.match(memory,/&lt;script&gt;x&lt;\/script&gt;/)
        assert.doesNotMatch(memory,/<img|<script|<guard>|91 → 80/)
        const saved=researchJournal(versions(base))
        assert.deepEqual(saved.map(({id,parent})=>[id,parent]),[['P02','P01'],['P03','P01']])
        assert.equal(saved[1].research.claim.expected,'提高吞吐')
        assert.equal(JSON.stringify(base),original)

        const technical={report:{title:'算法研究',summary:'总结',stages:[],recommendations:[]}}
        const gh={...base,displayObjective:undefined,study:{kind:'alns',algorithmMode:'full',
          objective:'totalDistance'},technicalOverview:technical}
        assert.match(showReport(gh,technical),/配送总距离 91 → 80/)
        const legacy={...base,events:events.map(({research,...row})=>row)}
        assert.doesNotMatch(showReport(legacy),/提高吞吐|研究记忆/)
        assert.deepEqual(researchJournal(versions(legacy)),[])
    """)
