"""Use the self-test controls without launching a proposal model."""

import subprocess
from pathlib import Path


def test_suggested_examples_are_edited_and_explicitly_adopted():
    subprocess.run(
        ["node", "--input-type=module"],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
        text=True,
        input=r"""
        import assert from 'node:assert/strict'
        import {mountTests,offerTests,resetTests,testBeforePlan,testExamples,testReport} from './web/selftest.js'

        const makeNode=()=>({
          dataset:{},events:{},children:[],
          addEventListener(type,callback){this.events[type]=callback},
          dispatchEvent(event){return this.events[event.type]?.(event)},
          replaceChildren(){this.children=[]},
          append(node){this.children.push(node)},
          focus(){this.focused=true}
        })
        const nodes=Object.fromEntries(['details','[data-test-json]','[data-test-source]',
          '[data-run-tests]','[data-test-status]','[data-test-suggestions]','ul'].map(key=>[key,makeNode()]))
        const container={querySelector:key=>nodes[key]}
        global.document={createElement:makeNode}

        const input=nodes['[data-test-json]']
        const button=nodes['[data-run-tests]']
        const editor=nodes['[data-test-suggestions]']
        const adopt=makeNode(), notice=makeNode()
        editor.querySelector=key=>key==='[data-adopt-tests]'?adopt:notice
        const suggestion=(name,outputs,result,valueAsNumber,sample)=>{
          const fields={
            '[data-test-name]':{value:name},'[data-test-outputs]':{value:outputs},
            '[data-test-result]':{value:result},'[data-test-score]':{valueAsNumber,value:String(valueAsNumber)},
            '[data-test-case]':sample===undefined?null:{value:JSON.stringify(sample)}
          }
          return {fields,querySelector:key=>fields[key]}
        }
        let suggestions=[suggestion('正例','[1]','score',4),suggestion('反例','[-1]','reject',NaN)]
        editor.querySelectorAll=()=>suggestions

        const saved=[{name:'项目原例',outputs:[0],score:0}]
        const calls=[]
        let wait=null
        const result={status:'failed',execution:'passed',rows:[
          {name:'正例',expectedScore:4,valid:true,score:0,status:'failed'},
          {name:'反例',expectedScore:null,valid:false,score:null,status:'passed'}]}
        mountTests(container,{'rsi-checks.json':JSON.stringify(saved)},async examples=>{
          calls.push(examples)
          if(wait) await new Promise(resolve=>wait.resolve=resolve)
          return result
        })
        offerTests(container,[{name:'<正例>',outputs:[1],score:1},{name:'反例',outputs:[-1],score:null}])
        assert.equal(nodes.details.open,true)
        assert.match(editor.innerHTML,/添加到现有示例/)
        assert.match(editor.innerHTML,/&lt;正例&gt;/)
        assert.deepEqual(JSON.parse(input.value),saved)
        assert.equal(calls.length,0)

        suggestions.push(suggestion('项目原例','[2]','score',2))
        adopt.onclick()
        assert.match(notice.textContent,/名称重复/)
        assert.deepEqual(JSON.parse(input.value),saved)
        suggestions.pop()
        for (const [raw,message] of [
          ['[2.0]',/验证非整数请用 2.5/],['[2e0]',/会被传成整数/],
          ['[1e309]',/有限数值/],['[9007199254740993]',/安全范围/],
          ['[0.1234567890123456789]',/精度过高/],['[1e-9999]',/精度过高/]
        ]) {
          const good=suggestions[0]
          suggestions[0]=suggestion('正例',raw,'score',4)
          adopt.onclick()
          assert.match(notice.textContent,message)
          assert.deepEqual(JSON.parse(input.value),saved)
          suggestions[0]=good
        }
        adopt.onclick()
        const merged=[...saved,{name:'正例',outputs:[1],score:4},{name:'反例',outputs:[-1],score:null}]
        assert.deepEqual(JSON.parse(input.value),merged)
        assert.equal(editor.hidden,true)
        assert.equal(button.focused,true)
        assert.equal(calls.length,0)

        await button.events.click()
        assert.deepEqual(calls,[merged])
        assert.equal(testReport(),result)
        assert.equal(nodes['[data-test-source]'].open,true)
        assert.match(nodes.ul.children[0].textContent,/预期 4 · 实际 0 · 与预期不符/)
        assert.match(nodes.ul.children[1].textContent,/预期 拒绝 · 实际 已拒绝 · 符合预期/)

        const status=nodes['[data-test-status]']
        for (const [literal,message] of [
          ['2.0',/会被传成整数/],['1e309',/有限数值/],
          ['9007199254740993',/安全范围/],['0.1234567890123456789',/精度过高/]
        ]) {
          input.value=`[{"name":"控制","outputs":[{"score":${literal}}],"score":7}]`
          await button.events.click()
          assert.match(status.textContent,message)
          assert.equal(calls.length,1)
        }

        input.value='[{"name":"包含 \\"1e309\\"","outputs":[2.5, 1e-1, "2.0", "9007199254740993"],"score":2.0}]'
        await button.events.click()
        assert.deepEqual(calls.at(-1),[
          {name:'包含 "1e309"',outputs:[2.5,0.1,'2.0','9007199254740993'],score:2}
        ])

        wait={}
        const pending=button.events.click()
        resetTests()
        wait.resolve()
        await pending
        assert.equal(testReport(),null)
        assert.equal(nodes.ul.hidden,true)

        wait=null
        const sample={jobs:[{weight:2}]}
        suggestions=[suggestion('合成正例','[1]','score',4,sample),
          suggestion('合成反例','[null]','reject',NaN,sample)]
        offerTests(container,[{name:'合成正例',outputs:[1],score:4,case:sample},
          {name:'合成反例',outputs:[null],score:null,case:sample}], '', true)
        assert.match(editor.innerHTML,/此示例的输入数据/)
        adopt.onclick()
        assert.equal(editor.hidden,false)
        assert.equal(adopt.hidden,true)
        assert.equal(nodes['[data-test-source]'].hidden,true)
        assert.deepEqual(testExamples(container),[
          {name:'合成正例',outputs:[1],score:4,case:sample},
          {name:'合成反例',outputs:[null],score:null,case:sample}
        ])
        await button.events.click()
        assert.equal(testReport(),result)

        const score=suggestions[0].fields['[data-test-score]']
        score.value='40'
        score.valueAsNumber=40
        editor.oninput({target:{matches:()=>false}})
        assert.equal(testExamples(container)[0].score,40)
        assert.equal(testReport(),null)
        assert.match(status.textContent,/重新自测/)
        score.value=''
        score.valueAsNumber=NaN
        editor.oninput({target:{matches:()=>false}})
        assert.throws(()=>testExamples(container),/预期目标函数值/)

        nodes['[data-test-json]']=makeNode()
        mountTests(container,{},async()=>result)
        const unfilled=nodes['[data-test-json]']
        assert.equal(testExamples(container),undefined)
        unfilled.value='[]'
        unfilled.events.input()
        assert.deepEqual(testExamples(container),[])
        unfilled.value=''
        unfilled.events.input()
        assert.deepEqual(testExamples(container),[])

        let autoCalls=0, autoResult=result
        nodes.details.open=false
        mountTests(container,{},async()=>{autoCalls++; return autoResult})
        const pair=[{name:'正例',outputs:[1],score:4},{name:'反例',outputs:[-1],score:null}]
        await testBeforePlan(container,pair.slice(0,1))
        container.hidden=true
        await testBeforePlan(container,pair)
        container.hidden=false
        assert.equal(autoCalls,0)
        await assert.rejects(testBeforePlan(container,pair))
        await assert.rejects(testBeforePlan(container,pair))
        assert.equal(autoCalls,1)
        assert.equal(nodes.details.open,true)
        assert.match(nodes.ul.children[0].textContent,/预期 4 · 实际 0/)
        autoResult={...result,status:'passed'}
        resetTests(true)
        await testBeforePlan(container,pair)
        await testBeforePlan(container,pair)
        assert.equal(autoCalls,2)
        // A busy workspace has no test outcome. A new click after it clears may retry.
        mountTests(container,{},async()=>{
          if (++autoCalls===3) throw Error('busy')
          return autoResult
        })
        await assert.rejects(testBeforePlan(container,pair),/busy/)
        await testBeforePlan(container,pair)
        assert.equal(autoCalls,4)
        const local=[]
        mountTests(container,{},async data=>{local.push(data); return autoResult})
        await testBeforePlan(container,undefined,true)
        await testBeforePlan(container,undefined,true)
        assert.deepEqual(local,[[]])
        resetTests(true)
        autoResult=result
        await assert.rejects(testBeforePlan(container,undefined,true))
        assert.deepEqual(local,[[],[]])
        """,
    )
