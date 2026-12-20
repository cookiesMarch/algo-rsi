"""The verified starter budgets use the same strategy form as other imports."""

import subprocess
from pathlib import Path


def test_verified_starter_budgets_prefill_and_allow_edits():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {readFileSync} from 'node:fs'
        import {configure,strategyInput,summary} from './web/strategy.js'

        const load=name=>JSON.parse(readFileSync('examples/budgets/'+name+'.json','utf8'))
        const budgets=['circle','vrptw'].map(load)
        const bounds=Object.fromEntries([...Object.keys(budgets[0].strategy),'iterations'].map(k=>[k,[0,3600]]))
        const fields={}, events={}
        const field=id=>fields['#'+id]
        globalThis.document={querySelector:key=>fields[key]}
        fields['#strategy']={dataset:{qualitySearch:''},addEventListener:(type,listener)=>events[type]=listener}
        for (const id of [...Object.keys(bounds),'limit','attempt-hint','proportions','preview','advanced','solverSeconds']) {
          fields['#'+id]={id,value:'',get valueAsNumber(){return this.value===''?NaN:Number(this.value)},
            classList:{toggle(){}}}
        }
        const open=(settings,editing=false)=>events['strategy:project']({detail:{settings,editing}})
        const edit=(id,value)=>{
          field(id).value=value
          events.input({target:field(id)})
        }
        configure({bounds,maxCalls:1000})

        for (const budget of budgets) {
          const settings={...budget,quickstart:true,maxCalls:100,maxIterations:100}
          open(settings)
          assert.deepEqual(strategyInput(),{...budget.strategy,iterations:budget.limit})
          assert.equal(field('limit').valueAsNumber,budget.limit)
          assert.equal(field('limit').max,100)
          events['strategy:solve']({})
          assert.deepEqual(strategyInput(),{...budget.strategy,iterations:budget.limit})
          assert.equal(field('iterations').value,'')
          const plan={config:{direction:budget.limit===60?'max':'min'},baseline:{score:1},limit:budget.limit,
            strategy:strategyInput(),originalStrategy:budget.strategy}
          assert.doesNotMatch(summary(plan,plan),/undefined|有效迭代上限 .* →/)
          edit('limit',budget.limit+10)
          assert.deepEqual(strategyInput(),{...budget.strategy,iterations:budget.limit+10})
          edit('limit',4)
          edit('seconds',601)
          edit('population',17)
          assert.deepEqual(strategyInput(),{...budget.strategy,seconds:601,population:17,iterations:4})
          assert.equal(field('attempt-hint').hidden,true)
          open(structuredClone(settings),true)
          assert.equal(field('limit').valueAsNumber,4)
          assert.equal(strategyInput().population,17)
        }

        const historical={...budgets[1].strategy,iterations:40,seconds:0,target:0,seed:0,migrationRate:0,
          qualitySearch:false,followNewBest:false}
        delete historical.searchMode
        open({limit:5,strategy:historical,reused:true,imported:true})
        assert.deepEqual(strategyInput(),historical)
        assert.equal(field('limit').valueAsNumber,5)
        edit('limit',50)
        assert.equal(strategyInput().iterations,40)
        assert.equal(field('attempt-hint').hidden,false)
        assert.match(field('attempt-hint').textContent,/单独设置 40 轮/)
        edit('iterations','')
        assert.equal(strategyInput().iterations,50)

        open({limit:5,strategy:{seconds:0,qualitySearch:false},imported:true})
        assert.equal(strategyInput().qualitySearch,false)
        assert.equal(strategyInput().seconds,0)
        assert.equal(strategyInput().iterations,5)
        assert.equal(field('seconds').min,0)

        edit('limit',7)
        edit('population',22)
        open(null,true)
        assert.equal(field('limit').valueAsNumber,7)
        assert.equal(strategyInput().population,22)
        assert.equal(strategyInput().qualitySearch,false)
        open({strategy:{seconds:90},imported:true})
        assert.equal(field('limit').valueAsNumber,2)
        open({limit:60,strategy:{...budgets[1].strategy,seconds:900}})
        assert.equal(field('limit').valueAsNumber,60)
        assert.equal(strategyInput().iterations,60)
        assert.equal(strategyInput().seconds,900)
        open(null)
        assert.equal(field('limit').valueAsNumber,2)
        assert.equal(strategyInput().target,null)
        assert.equal(strategyInput().iterations,2)
        """,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )
