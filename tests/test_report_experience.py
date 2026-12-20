"""Check the report's direct comparisons and saved-result delivery."""

import subprocess


def run_node(script):
    subprocess.run(
        ["node", "--input-type=module"], input=script, text=True, check=True, timeout=10
    )


def test_technical_path_only_measures_against_the_actual_parent():
    run_node(
        r"""
        import assert from 'node:assert/strict'
        import {technicalOverview} from './web/research.js'
        const rows=[
          {id:'P00',evaluation:{valid:true,score:10}},
          {id:'P01',parent:'P00',phase:'finished',evaluation:{valid:false},reason:'时限'},
          {id:'P02',parent:'P01',phase:'finished',evaluation:{valid:true,score:14}},
          {id:'P03',parent:'P00',phase:'finished',evaluation:{valid:true,score:13}},
        ]
        const record={best:'P02',config:{direction:'max'},technicalOverview:{
          status:'local',report:{title:'路径',summary:'记录',recommendations:[],stages:[
            {title:'试验',mechanism:'机制',versions:['P02','P03']}
          ]}
        }}
        const html=technicalOverview(record,rows,'主分')
        const path=html.match(/class="journey winning-path"[^>]*>(.*?)<\/p>/s)[1]
        assert.deepEqual([...path.matchAll(/data-pick="(.*?)"/g)].map(m=>m[1]),['P00','P01','P02'])
        assert.match(html,/P01 → P02 · 查看 Diff/)
        assert.doesNotMatch(html,/P00 → P03 · 查看 Diff|改善 4|主分 10 → 14/)
        assert.doesNotMatch(html,/未计分|其他探索/)
        """
    )


def test_result_download_uses_saved_winner_and_frozen_evidence():
    run_node(
        r"""
        import assert from 'node:assert/strict'
        import {delivery} from './web/custom-results.js'
        import {mountExploration} from './web/exploration.js'
        const baseline={valid:true,score:10}
        const winner={id:'P02',evaluation:{valid:true,score:8}}
        const inspected={id:'P03',evaluation:{valid:true,score:12}}
        const rows=[{id:'P00',evaluation:baseline},winner,inspected]
        const record={id:'report',status:'completed',best:'P02',frozen:'P02',selected:'P00',
          baseline,config:{direction:'min',test:'holdout.json'},testReport:{
            baseline:{valid:true,score:11},candidate:{valid:true,score:12},
            passed:false,reason:'主分未改善 <复评>'
          }}
        const code='<a download>下载推荐版本 P00</a>'
        const html=delivery(record,rows,record.selected,code,'results')
        assert.match(html,/冻结版 P02/)
        assert.match(html,/主分未改善 &lt;复评&gt;/)
        assert.match(html,/下载推荐版本 P00/)
        assert.match(html,/data-report-download="P00"/)
        assert.doesNotMatch(html,/P03/)

        const list={addEventListener(){}}
        let click, saved
        const group={
          querySelector:selector=>selector==='[data-panel="programs"]'?list:null,
          querySelectorAll:()=>[],
          addEventListener:(name,handler)=>{if (name==='click') click=handler}
        }
        globalThis.document={createElement:()=>({click(){saved=this}})}
        const article={querySelector:selector=>selector==='.explore'?group:null}
        mountExploration(article,record,rows,inspected)
        click({target:{closest:selector=>selector==='[data-report-download]'?
          {dataset:{reportDownload:'P00'}}:null}})
        const data=await (await fetch(saved.href)).json()
        assert.equal(saved.download,'report-results.json')
        assert.deepEqual(data.development.best,{version:'P02',evaluation:winner.evaluation})
        assert.deepEqual(data.holdout,record.testReport)
        assert.equal(data.frozen,'P02')
        assert.equal(data.selected,'P00')
        """
    )


def test_local_overview_keeps_decisive_steps_on_best_path_and_respects_ai_cards():
    run_node(
        r"""
        import assert from 'node:assert/strict'
        import {technicalOverview} from './web/research.js'
        for (const direction of ['min','max']) {
          const rows=[0,-12,6,9,8,13,14].map((gain,i)=>({
            id:'v'+i,parent:i?'v'+(i-1):null,
            evaluation:{valid:true,score:100+(direction==='min'?-gain:gain)},
            hypothesis:'试验 '+i+'，预期 <更快>。',changedComponents:['src.py:change'+i],
          }))
          rows.push({...rows[2],id:'sibling',evaluation:{valid:true,score:1000}})
          const report={title:'报告',summary:'摘要',recommendations:[],
            stages:['v1','v3','v4','v6'].map(id=>({title:'算法实现调整',versions:[id]}))}
          const view=status=>technicalOverview({best:'v6',config:{direction},
            technicalOverview:{status,report}},rows,'评分').split('沿途实测')[0]
          const picks=html=>[...html.split('class="technical-stages"')[1].matchAll(/data-pick="(.*?)" data-technical-diff/g)].map(m=>m[1])
          const html=view('local')
          assert.match(html,/<h2>开发最佳的算法演进<\/h2>/)
          assert.doesNotMatch(html,/报告|摘要|开发最佳如何形成/)
          assert.deepEqual(picks(html),['v1','v2','v3','v4','v5','v6'])
          assert.equal(html.match(/<li>/g).length,4)
          assert.match(html,/退化 12/)
          assert.match(html,/v1 → v2 · 查看 Diff.*改善 18/)
          assert.match(html,/<h3>试验 2<\/h3>/)
          assert.match(html,/预期 · &lt;更快&gt;。/)
          assert.doesNotMatch(html,/提案假设 · /)
          assert.match(html,/src.py:change2/)
          assert.doesNotMatch(html,/算法实现调整|<更快>|sibling/)
          assert.deepEqual(picks(view('ready')),['v1','v3','v4','v6'])
        }
        """
    )


def test_overview_and_version_list_share_raw_objective_and_parent_change():
    run_node(
        r"""
        import assert from 'node:assert/strict'
        import {exploration,programList} from './web/exploration.js'
        const rows=[
          {id:'P00',verdict:'baseline',evaluation:{valid:true,score:80,metrics:{quality:2}}},
          {id:'P01',parent:'P00',verdict:'rejected',phase:'finished',
            hypothesis:'这个机制也许有帮助',changedComponents:['solver.py:solve'],
            evaluation:{valid:true,score:90,metrics:{quality:1}}},
          {id:'P02',parent:'P01',verdict:'promoted',phase:'finished',
            change:{before:'rate = 1',after:'rate = 2'},
            evaluation:{valid:true,score:70,metrics:{quality:3}},
            research:{claim:{mechanism:'待验证机制'},observation:{valid:true}}},
          {id:'P03',parent:'P01',verdict:'duplicate',phase:'finished',hasVersion:false,
            hypothesis:'旁支想法',evaluation:{valid:false}},
        ]
        const record={id:'same',best:'P02',status:'stopped',config:{direction:'min'},
          displayObjective:{metric:'quality',label:'质量',direction:'max'}}
        const overview=exploration(record,rows,rows[3],'树','最终结果')
        const story=overview.split('<div data-panel="overview">')[1].split('data-panel="tree"')[0]
        assert.match(story,/质量 2 → 3（\+50\.00%）/)
        assert.match(story,/质量 1 → 3[\s\S]*改善 2/)
        assert.match(story,/质量 2 → 1[\s\S]*退化 1/)
        assert.match(story,/id="story-P02"[\s\S]*data-story-step="P02"/)
        assert.match(story,/<code>rate<\/code> 从 1 调至 2/)
        assert.match(story,/待验证机制/)
        assert.doesNotMatch(story,/旁支想法|质量 80 → 70|改动摘录|其他探索与失败/)
        assert.doesNotMatch(overview,/id="curve" open/)
        const list=programList(record,rows,rows[3])
        const row=(id)=>list.match(new RegExp(`data-row="${id}".+?</tr>`, "s"))[0]
        assert.match(row('P02'),/P01<\/small> 改善 2[\s\S]*<code>rate<\/code> 从 1 调至 2[\s\S]*刷新最佳/)
        assert.match(row('P03'),/重复提案/)
        assert.doesNotMatch(row('P01'),/这个机制也许有帮助/)
        """
    )
