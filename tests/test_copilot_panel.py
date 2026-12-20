"""Copilot's local goal prompts and protection against stale form writes."""

import subprocess
from pathlib import Path


def run_node(script):
    subprocess.run(
        ["node", "--input-type=module"],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
        input=script,
        text=True,
    )


def test_goal_prompts_only_use_confirmed_details():
    run_node("""
        import assert from 'node:assert/strict'
        import {objectiveDraft} from './web/assistant.js'

        assert.match(objectiveDraft('quality','5','最小化运输成本'),/实验设置的单次求解时限.*运输成本/)
        assert.match(objectiveDraft('time','成本 ≤ 7','记为超时'),/成本 ≤ 7.*记为超时/)
        assert.match(objectiveDraft('gap','10，来自参考解','越低越好，差值除以 10'),/10，来自参考解.*越低越好/)
        assert.match(objectiveDraft('convergence','1s, 3s, 5s','最小化曲线下面积'),/1s, 3s, 5s.*下面积/)
        assert.throws(()=>objectiveDraft('gap','','缺参考值'),/两项/)
        assert.throws(()=>objectiveDraft('convergence',' ','最小化'),/两项/)
        assert.throws(()=>objectiveDraft('quality','0','损失'),/正数/)
    """)


def test_copilot_refresh_and_inflight_apply_use_live_form():
    run_node("""
        import assert from 'node:assert/strict'
        import {openAssistant,showIntake,closeCopilot} from './web/assistant.js'

        const nodes=new Map()
        const element=()=>({
          attrs:{}, events:{}, focus(){}, scrollIntoView(){},
          addEventListener(key, fn){this.events[key]=fn},
          setAttribute(key, value){this.attrs[key]=value}
        })
        const trigger=element(), page=element(), panel=element()
        nodes.set('open-assistant',trigger)
        nodes.set('page',page)
        page.prepend=child=>{assert.equal(child,panel); nodes.set(child.id,child)}
        let markup=''
        Object.defineProperty(panel,'innerHTML',{set(value){
          markup=value
          for(const key of nodes.keys()) if(key.startsWith('assistant-')) nodes.delete(key)
          for(const [,key] of value.matchAll(/id="([^"]+)"/g))
            nodes.set(key,{...element(),value:'defined',hidden:true,disabled:false})
        }})
        const target='solve.py#function:solve'
        panel.querySelector=key=>key==='.assistant-content'?{}:null
        panel.querySelectorAll=key=>key.includes('"region"')?[{value:target}]:[]
        panel.contains=()=>false
        globalThis.document={getElementById:key=>nodes.get(key), createElement:tag=>{
          assert.equal(tag,'aside')
          return panel
        }}

        let saved, releaseApply
        let form={files:{},config:{title:'Demo',goal:'first',entry:'solve.py:solve',targets:[target]}}
        const endpoints=[]
        globalThis.fetch=async (url, request)=>{
          const endpoint=url.split('/').at(-1)
          endpoints.push(endpoint)
          const body=JSON.parse(request.body)
          if(endpoint==='apply') await new Promise(resolve=>{releaseApply=resolve})
          else if(endpoint==='preview') {
            assert.equal(body.consent,false)
            return {ok:true,json:async()=>({payload:{message:'review this'}})}
          } else assert.equal(endpoint,'prepare')
          return {ok:true,json:async()=>endpoint==='apply'?{submitted:body}:{
            session:'demo',turn:0,history:[],definition:{...body.config,direction:'min'},
            knowledge:{evaluator:'def evaluate(...)',guards:{},targets:[target],facts:[],
              questions:[{text:`澄清 ${body.config.goal}`,options:[]}],sources:{}},
            context:{}
          }}
        }
        const read=()=>form, apply=value=>{saved=value}
        const click=(id, action)=>panel.events.click({target:{closest:()=>({
          id,hasAttribute:name=>name==='data-intake' && !!action, dataset:{intake:action}
        })}})
        const settle=()=>new Promise(setImmediate)

        await openAssistant(form,null,apply,read)
        assert.equal(trigger.attrs['aria-expanded'],'true')
        assert.match(markup,/first/)
        assert.doesNotMatch(markup,/固定时限下的解质量/)
        nodes.set('solverSeconds',{value:'5',disabled:true})
        form={...form,config:{...form.config,goal:'synced'},strategy:{seconds:21},limit:2}
        page.events.input({target:{}})
        await settle()
        assert.match(nodes.get('assistant-live').innerHTML,/21 秒/)
        assert.match(nodes.get('assistant-live').innerHTML,/2 次/)
        assert.match(nodes.get('assistant-live').innerHTML,/5 秒/)
        await new Promise(resolve=>setTimeout(resolve,350))
        assert.match(markup,/澄清 synced/)
        assert.match(markup,/固定时限下的解质量/)
        assert.equal(nodes.get('assistant-stale').hidden,true)
        endpoints.length=0
        nodes.get('assistant-objective-mode').value='quality'
        panel.events.change({target:nodes.get('assistant-objective-mode')})
        assert.match(nodes.get('assistant-objective-fields').innerHTML,/5.*秒.*项目固定/)
        assert.doesNotMatch(nodes.get('assistant-objective-fields').innerHTML,/type="number"/)
        nodes.set('assistant-objective-second',{value:'成本'})
        nodes.get('assistant-goal').value='local draft'
        click('assistant-apply')
        assert.deepEqual(endpoints,['apply'])
        form={...form,config:{...form.config,goal:'second'}}
        page.events.input({target:{}})
        await settle()
        assert.equal(nodes.get('assistant-stale').hidden,false)
        assert.equal(nodes.get('assistant-apply').disabled,true)
        assert.match(nodes.get('assistant-live').innerHTML,/second/)
        assert.equal(nodes.get('assistant-goal').value,'local draft')
        releaseApply()
        await new Promise(resolve=>setTimeout(resolve,350))
        assert.equal(saved,undefined)
        click('assistant-apply')
        assert.deepEqual(endpoints,['apply'])
        click('assistant-refresh')
        await settle()
        assert.match(markup,/second/)
        assert.equal(nodes.get('assistant-stale').hidden,true)
        click('assistant-apply')
        assert.deepEqual(endpoints,['apply','prepare','apply'])
        releaseApply()
        await settle()
        assert.equal(saved.submitted.session,'demo')
        assert.equal(trigger.attrs['aria-expanded'],'false')

        await openAssistant(form,null,apply,read)
        click('assistant-discuss')
        click('assistant-preview')
        await settle()
        assert.match(markup,/review this/)
        nodes.get('assistant-consent').checked=true
        closeCopilot()
        await openAssistant(form,null,apply,read)
        assert.equal(nodes.get('assistant-consent').checked ?? false,false)
        click('assistant-send')
        await settle()
        assert.equal(endpoints.at(-1),'preview')
        nodes.get('assistant-consent').checked=true
        form={...form,config:{...form.config,goal:'third'}}
        click('assistant-send')
        assert.equal(nodes.get('assistant-consent').checked,false)
        assert.equal(endpoints.at(-1),'preview')

        let intake
        showIntake('<button data-intake="retry">复检</button>',key=>{intake=key})
        assert.match(markup,/导入检查/)
        click('', 'retry')
        assert.equal(intake,'retry')
        closeCopilot()
        assert.equal(panel.hidden,true)
    """)
