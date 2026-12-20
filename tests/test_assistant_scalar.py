"""Check the local rule template against independently calculated fixtures."""

import json
import subprocess
from pathlib import Path

from algo_rsi.projects import generated


def test_scalar_template_and_expected_results():
    result = subprocess.run(
        ["node", "--input-type=module"],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        text=True,
        capture_output=True,
        timeout=10,
        input=r"""
        import assert from 'node:assert/strict'
        import {scalarDevelopment,scalarPlan,scalarCode,scalarReview} from './web/assistant.js'
        const cases=[{lo:1.2,hi:5,target:3,'bad[0]':4},{lo:-1.9,hi:2,target:7,'bad[0]':4}]
        const input={files:{'dev.json':JSON.stringify(cases),'private.json':'private'},
          config:{development:'dev.json',test:'private.json',evaluator:''}}
        const data=scalarDevelopment(input)
        assert.deepEqual(data.fields,['lo','hi','target'])
        assert.equal(scalarDevelopment({...input,upload:true}),null)
        assert.equal(scalarDevelopment({...input,config:{...input.config,evaluator:'judge.py:evaluate'}}),null)
        const rules={kind:'integer',lower:'lo',upper:'hi',target:'target'}
        const plan=scalarPlan(data,rules)
        const empty=scalarReview({direction:'min'},plan)
        assert.equal(empty.inferred,true)
        assert.match(empty.description,/整数.*lo.*hi.*target/)
        assert.deepEqual(empty.changes,[])
        const edited={description:'自定义问题',goal:'已有目标',constraints:'已有硬约束',direction:'max'}
        assert.deepEqual(scalarReview(edited,plan),{description:edited.description,inferred:false,changes:[
          {label:'优化目标',previous:edited.goal},
          {label:'硬约束',previous:edited.constraints},
          {label:'评分方向',previous:'越高越好'},
        ]})
        assert.deepEqual(plan.checks.map(({outputs,score})=>[outputs,score]),[[[2,-1],9],[[null],null]])
        assert.throws(()=>scalarPlan(data,{...rules,lower:'not-a-field'}),/请选择/)
        assert.throws(()=>scalarPlan(data,{...rules,lower:'hi',upper:'lo'}),/第 1 例/)
        assert.throws(()=>scalarCode({...rules,target:'bad[0]'}),/字段名/)
        process.stdout.write(JSON.stringify({cases,fixtures:plan.checks,integer:scalarCode(plan),
          number:scalarCode({...plan,kind:'number'})}))
        """,
    )
    output = json.loads(result.stdout)
    for kind in ("integer", "number"):
        namespace = {}
        code = output[kind]
        # The fixture supplies only the fixed template and literal field names.
        exec(generated.compose(code["checker"], code["evaluator"], "min"), namespace)  # noqa: S102
        for example in output["fixtures"]:
            values = iter(example["outputs"])
            score = example["score"]
            observed = namespace["evaluate"](
                lambda _, values=values: next(values), output["cases"]
            )
            assert observed["valid"] is (score is not None)
            assert observed["score"] == score
        assert not namespace["feasible"](output["cases"][0], True)
        assert not namespace["feasible"](output["cases"][0], 7)
        assert namespace["feasible"](output["cases"][0], 1.5) is (kind == "number")
