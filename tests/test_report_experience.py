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
        assert.match(html,/1 次未计分/)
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
          const picks=html=>[...html.matchAll(/data-pick="(.*?)" data-technical-diff/g)].map(m=>m[1])
          const html=view('local')
          assert.deepEqual(picks(html),['v1','v2','v5','v6'])
          assert.match(html,/退化 12/)
          assert.match(html,/v1 → v2 · 查看 Diff.*改善 18/)
          assert.match(html,/<h3>[^<]*试验 2<\/h3>/)
          assert.match(html,/假设.*预期 &lt;更快&gt;/)
          assert.match(html,/src.py:change2/)
          assert.doesNotMatch(html,/算法实现调整|<更快>|sibling/)
          assert.deepEqual(picks(view('ready')),['v1','v3','v4','v6'])
        }
        """
    )
