import {h,option} from './ui.js'

const outcomes = {
  passed: '正反例均符合预期',
  failed: '示例判定与预期不符',
  error: '业务判定未完成',
  incomplete: '已验证所给示例，请补充另一类示例',
  untested: '尚未自测',
  unavailable: '该任务暂不支持自测',
}

let reset = () => {}
let runChecks
let evidence=null
let running=false
export function testReport(){ return evidence }
export function testsRunning(){ return running }

export function resetTests(stale = false) {
  reset(stale)
}

export function testExamples(container) {
  const input=container.querySelector('[data-test-json]')
  if (input?.dataset.fixtureError) throw Error(input.dataset.fixtureError)
  return input?.value.trim()?parseExamples(input.value):input?.dataset.edited?[]:undefined
}

export async function testBeforePlan(container, examples, localChecks=false) {
  if (container.hidden) return
  if (!localChecks && (!examples?.some(row=>row?.score===null) ||
      !examples.some(row=>Number.isFinite(row?.score)))) return
  // Reused drafts keep the original fixtures on the server. Never import an old pass.
  const result=evidence??await runChecks(localChecks?[]:examples, true)
  if (['passed','unavailable'].includes(result?.status) && !result.selftestGate?.blocked) return
  container.querySelector('details').open=true
  throw Error(selftestGateMessage(result?.selftestGate))
}

export function selftestGateMessage(gate) {
  return gate?.message || ({
    failed:'评测器自测未通过。请修正并重新运行自测。',
    error:'评测器自测未完成。请修正并重新运行自测。',
    required:'新增评测器需要通过正反例自测。',
    stale:'实验输入或自测样例已变更，请重新自测。',
    incomplete:'请补齐正例和反例，再运行自测。',
  })[gate?.status] || '请核对评测器自测。'
}

export function testRowText(row) {
  const expected=row.expectedScore===null?'拒绝':row.expectedScore
  const actual=row.status==='error'?'运行错误':row.valid?row.score:'已拒绝'
  const verdict={passed:'符合预期',failed:'与预期不符',error:'未完成'}[row.status]
  return [row.name,`预期 ${expected}`,`实际 ${actual}`,verdict,row.feedback].filter(Boolean).join(' · ')
}

// Compare decimal values before JSON.stringify can round a fixture or change
// the Python type seen by the judge. Expected scores are compared numerically.
function decimalParts(literal) {
  const [,sign,whole,fraction='',exponent='0'] =
    literal.match(/^(-?)(\d*)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/)
  const digits = (whole+fraction).replace(/^0+/, '')
  if (!digits) return '0'
  const significant = digits.replace(/0+$/, '')
  const shift = Number(exponent) - fraction.length + digits.length - significant.length
  return sign+significant+'e'+shift
}

function checkNumber(literal, score=false) {
  const number = Number(literal)
  if (!Number.isFinite(number) || (Number.isInteger(number) && !Number.isSafeInteger(number)))
    throw Error('自测数字须为有限数值，整数须在安全范围内。')
  const canonical = String(number)
  if (decimalParts(literal) !== decimalParts(canonical))
    throw Error('自测数字精度过高，传给评测器会改变数值，请减少有效位。')
  if (!score && /[.eE]/.test(literal) && !/[.eE]/.test(canonical))
    throw Error('模拟输出的整数值小数（如 2.0）会被传成整数。验证非整数请用 2.5 等有小数部分的数。')
}

function checkNumbers(json, examples=false) {
  // The input has already passed JSON.parse. Skip quoted strings, including
  // escaped quotes and property names, while tracking the outer example shape.
  const tokens = /"(?:[^"\\]|\\.)*"|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|[\[\]{}:,]/g
  let depth = 0, previous, beforePrevious
  for (const [token] of json.matchAll(tokens)) {
    if (token === '[' || token === '{') depth++
    else if (token === ']' || token === '}') depth--
    else if (/^[-0-9]/.test(token)) {
      const score = examples && depth === 2 && previous === ':' &&
        JSON.parse(beforePrevious) === 'score'
      checkNumber(token,score)
    }
    beforePrevious = previous
    previous = token
  }
}

function parseExamples(raw) {
  const json = raw.trim() || '[]'
  let examples
  try {
    examples = JSON.parse(json)
  } catch {
    throw Error('请检查正反例 JSON 格式。')
  }
  if (!Array.isArray(examples)) throw Error('正反例 JSON 须为数组。')
  checkNumbers(json,true)
  return examples
}

function suggestionRow(row) {
  const rejects = row.score === null
  return `<div data-suggested-test>
    <label>示例名称<input data-test-name type="text" maxlength="64" value="${h(row.name)}"></label>
    <label>模拟求解输出<input data-test-outputs type="text" spellcheck="false" value="${h(JSON.stringify(row.outputs))}"></label>
    <label>预期结果<select data-test-result>${option('score','通过并得分',rejects?'reject':'score')}${option('reject','拒绝',rejects?'reject':'score')}</select></label>
    <label data-test-score-field ${rejects?'hidden':''}>预期目标函数值<input data-test-score type="number" step="any" value="${h(row.score)}" ${rejects?'disabled':''}></label>
    ${row.case==null?'':`<details data-fixture-case><summary>此示例的输入数据</summary>
      <label>合成输入<textarea data-test-case spellcheck="false" rows="3">${h(JSON.stringify(row.case,null,2))}</textarea></label>
    </details>`}
  </div>`
}

function readSuggestion(row) {
  const name = row.querySelector('[data-test-name]').value.trim()
  if (!name || name.length > 64) throw Error('请为每个示例填写 1–64 个字符的名称。')
  const raw = row.querySelector('[data-test-outputs]').value
  let outputs
  try {
    outputs = JSON.parse(raw)
  } catch {
    throw Error(name+'：模拟求解输出须为 JSON 数组。')
  }
  if (!Array.isArray(outputs) || !outputs.length) throw Error(name+'：请至少填写一次模拟输出。')
  checkNumbers(raw)
  const rejects = row.querySelector('[data-test-result]').value === 'reject'
  const field = row.querySelector('[data-test-score]')
  const score = rejects ? null : field.valueAsNumber
  if (!rejects) {
    if (!Number.isFinite(score)) throw Error(name+'：请填写有限的预期目标函数值。')
    checkNumber(field.value,true)
  }
  const example={name,outputs,score}
  const caseInput=row.querySelector('[data-test-case]')
  if (caseInput) {
    try {
      example.case=JSON.parse(caseInput.value)
    } catch {
      throw Error(name+'：合成输入格式错误。')
    }
    if (!example.case || typeof example.case!=='object' || Array.isArray(example.case))
      throw Error(name+'：合成输入须为一个对象。')
    checkNumbers(caseInput.value)
  }
  return example
}

export function offerTests(container, examples, previous = null, keepEditor = false) {
  const input = container.querySelector('[data-test-json]')
  const editor = container.querySelector('[data-test-suggestions]')
  if (typeof previous === 'string') input.value = previous
  if (!examples?.length) return
  const source = container.querySelector('[data-test-source]')
  source.open = false

  editor.hidden = false
  editor.innerHTML = `<h3>核对建议示例</h3>
    <p>根据已确认的规则核对预期目标函数值或拒绝条件。带合成输入的示例独立运行，其余使用评测集。</p>
    ${examples.map(suggestionRow).join('')}
    <button type="button" data-adopt-tests>${input.value.trim()?'添加到现有示例':'采用这些示例'}</button>
    <p data-adopt-status role="status"></p>`
  container.querySelector('details').open = true

  const updateScore = ({target}) => {
    if (!target.matches('[data-test-result]')) return
    const score = target.closest('[data-suggested-test]').querySelector('[data-test-score]')
    score.disabled = target.value === 'reject'
    score.closest('[data-test-score-field]').hidden = score.disabled
  }
  const adopt=editor.querySelector('[data-adopt-tests]')
  const notice=editor.querySelector('[data-adopt-status]')
  let base, adopted=false
  const syncExamples = () => {
    try {
      const existing=base??parseExamples(input.value)
      const suggested=[...editor.querySelectorAll('[data-suggested-test]')].map(readSuggestion)
      const combined=[...existing,...suggested]
      const names = combined.map(row=>row?.name?.trim?.())
      if (combined.length > 8) throw Error('最多可运行 8 个示例，请先编辑现有 JSON。')
      if (new Set(names).size !== names.length) throw Error('示例名称重复，请先修改。')
      base=existing
      delete input.dataset.fixtureError
      input.value = JSON.stringify(combined,null,2)
      input.dispatchEvent(new Event('input',{bubbles:true}))
      notice.textContent=''
      return true
    } catch (error) {
      notice.textContent = error.message
      if (adopted) {
        input.dataset.fixtureError=error.message
        resetTests(true)
      }
      return false
    }
  }
  editor.onchange=event=>{
    updateScore(event)
    if (adopted && event.target.matches('[data-test-result]')) syncExamples()
  }
  if (keepEditor) editor.oninput=({target})=>{
    if (adopted && !target.matches('[data-test-result]')) syncExamples()
  }
  adopt.onclick=()=>{
    if (!syncExamples()) return
    adopted=true
    editor.hidden=!keepEditor
    if (keepEditor) {
      adopt.hidden=true
      source.hidden=true
      notice.textContent='已采用。修改示例后需重新自测。'
    }
    container.querySelector('[data-run-tests]').focus()
  }
}

export function mountTests(container, files, run, changed = () => {}) {
  resetTests()
  running=false
  container.innerHTML = `
    <details>
      <summary>评测器自测</summary>
      <p>用指定输入和模拟求解输出检查评测器。填写预期目标函数值，或选择应拒绝的反例。</p>
      <section data-test-suggestions hidden></section>
      <details data-test-source>
        <summary>编辑正反例 JSON</summary>
        <label>正反例 JSON<textarea data-test-json rows="5" spellcheck="false"></textarea></label>
      </details>
      <button type="button" data-run-tests>运行自测</button>
      <p data-test-status role="status"></p>
      <ul hidden></ul>
    </details>`
  const input = container.querySelector('[data-test-json]')
  const source = container.querySelector('[data-test-source]')
  const button = container.querySelector('[data-run-tests]')
  const status = container.querySelector('[data-test-status]')
  const rows = container.querySelector('ul')
  input.placeholder = JSON.stringify([
    {name: '正例', outputs: [1], score: 1},
    {name: '反例', outputs: [-1], score: null},
  ], null, 2)
  input.value = files?.['rsi-checks.json'] ?? ''
  source.open = !input.value.trim()

  let revision = 0
  reset = (stale=false) => {
    const hadEvidence=!!evidence || status.dataset.stale==='true'
    evidence=null
    revision++
    status.dataset.stale=String(stale&&hadEvidence)
    status.textContent = stale&&hadEvidence?'示例或实验输入已变更，请重新自测。':outcomes.untested
    rows.replaceChildren()
    rows.hidden = true
    changed()
  }
  reset()
  input.addEventListener('input', ()=>{
    input.dataset.edited='true'
    reset(true)
  })
  const execute = async (examples, automatic=false) => {
    reset()
    const current = revision
    button.disabled = true
    running=true
    status.textContent = '正在运行评测器自测…'
    try {
      const result = await run(examples??testExamples(container)??[])
      if (current !== revision) {
        if (automatic) throw Error('实验输入已变更，请重新预检。')
        return
      }
      evidence=result
      const execution = {passed: '运行通过', failed: '运行失败', 'not-run': '未运行'}
      status.textContent = [execution[result.execution], result.message || outcomes[result.status]]
        .filter(Boolean).join(' · ')
      for (const row of result.rows) {
        const item = document.createElement('li')
        item.dataset.status = row.status
        item.textContent = testRowText(row)
        rows.append(item)
      }
      rows.hidden = !result.rows.length
      changed()
      if (result.status === 'failed' || result.status === 'error') source.open = true
      return result
    } catch (error) {
      if (current === revision) {
        status.textContent = error.message
        source.open = true
        changed()
      }
      if (automatic) {
        container.querySelector('details').open=true
        throw error
      }
    } finally {
      button.disabled = false
      if (button.isConnected!==false) running=false
    }
  }
  runChecks=execute
  button.addEventListener('click',()=>execute())
}
