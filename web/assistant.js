import {h,icon,option} from './ui.js'

const $=name=>document.getElementById('assistant-'+name)
let panel, state, busy=false, intakeAction, opening=0, syncTimer
let preparing=Promise.resolve()
const solveControl=()=>{
  const control=document.getElementById('solverSeconds')
  return control?.value?control:null
}

const objectiveModes={
  quality:{label:'固定时限下的解质量',second:'用什么指标衡量解质量？',direction:'质量指标的方向由评分规则决定。'},
  time:{label:'达到指定质量的时间',first:'哪项质量指标？达标线和比较方向？',second:'未达标时如何计分？',direction:'达标用时通常越短越好。'},
  gap:{label:'相对参考解的 GAP',first:'参考值是什么？来自哪里？',second:'原质量指标越低还是越高更好？GAP 如何计算？',direction:'计算 GAP 必须有参考值。若主分为相对差距，通常越小越好。'},
  convergence:{label:'收敛速度',first:'在哪些时间或迭代点观察质量？',second:'如何把轨迹转成主分？',direction:'评测器必须能获取求解轨迹，才可衡量收敛速度。'}
}

export function objectiveDraft(mode,first,second) {
  if (!Object.hasOwn(objectiveModes,mode) || !first.trim() || !second.trim())
    throw Error('请确认这两项评分口径')
  if (mode==='quality' && (!Number.isFinite(Number(first)) || Number(first)<=0))
    throw Error('单次求解限时须为正数')
  return {
    quality:()=>`在实验设置的单次求解时限内，按以下指标比较解质量：${second.trim()}`,
    time:()=>`比较达到质量标准的用时。达标标准：${first.trim()}。未达标计分：${second.trim()}`,
    gap:()=>`比较相对参考解的 GAP。参考值及来源：${first.trim()}。方向及公式：${second.trim()}`,
    convergence:()=>`比较收敛速度。轨迹观察点：${first.trim()}。主分计算：${second.trim()}`
  }[mode]()
}

export function scalarDevelopment(input) {
  const path=input.config.development
  if (input.upload || input.config.evaluator || !path?.toLowerCase().endsWith('.json')) return null
  if ([input.config.guards,input.config.searchGuards].some(guards=>Object.keys(guards??{}).some(key=>key!=='cases'))) return null
  try {
    const data=JSON.parse(input.files[path].replace(/^\uFEFF/,''))
    const cases=Array.isArray(data)?data:[data]
    if (!cases.length || cases.length>64 || !cases.every(row=>row && typeof row==='object' && !Array.isArray(row))) return null
    // Only these literal, top-level member names can enter the generated Python.
    const fields=Object.keys(cases[0]).filter(key=>/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(key) &&
      cases.every(row=>Object.hasOwn(row,key) && Number.isFinite(row[key]) && Math.abs(row[key])<=Number.MAX_SAFE_INTEGER))
    return fields.length?{cases,fields}:null
  } catch {
    return null
  }
}

export function scalarPlan({cases,fields},{kind,lower,upper,target}) {
  if (!['integer','number'].includes(kind) || ![lower,upper,target].every(key=>fields.includes(key)))
    throw Error('请选择输出类型、上下界字段和目标字段')
  const integer=kind==='integer'
  const outputs=cases.map((row,index)=>{
    const low=integer?Math.ceil(row[lower]):row[lower], high=integer?Math.floor(row[upper]):row[upper]
    if (low>high) throw Error(`开发集第 ${index+1} 例没有满足上下界的${integer?'整数':'数值'}`)
    return low
  })
  const score=outputs.reduce((total,output,i)=>total+Math.abs(output-cases[i][target]),0)
  if (!Number.isFinite(score) || (Number.isInteger(score) && !Number.isSafeInteger(score)))
    throw Error('示例总分超出支持范围，请自备评测器')
  const checks=[{name:'正例 · 每例取有效下界',outputs,score},{name:'反例 · 第 1 例返回空值',outputs:[null],score:null}]
  return {kind,lower,upper,target,checks,
    description:`为每个实例选择一个${integer?'整数':'有限数值'}，在 ${lower} 与 ${upper} 给定的范围内尽量接近 ${target}。`,
    goal:`最小化各实例的绝对误差之和，每例计 |求解结果 − ${target}|。`,
    constraints:`每例返回一个${integer?'整数':'有限数值'}，且 ${lower} ≤ 求解结果 ≤ ${upper}。任一例不满足则拒绝该版本。`}
}

export function scalarReview(definition,rule) {
  const changes=[['goal','优化目标'],['constraints','硬约束']].filter(([key])=>
    definition[key] && definition[key]!==rule[key]).map(([key,label])=>({label,previous:definition[key]}))
  if (definition.direction==='max') changes.push({label:'评分方向',previous:'越高越好'})
  return {description:definition.description||rule.description, inferred:!definition.description,changes}
}

export function scalarCode({kind,lower,upper,target}) {
  if (!['integer','number'].includes(kind)) throw Error('请选择输出类型')
  const key=name=>{
    if (!/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(name)) throw Error('字段名不受支持')
    return JSON.stringify(name)
  }
  const type=kind==='integer'?'type(result) is int':'(type(result) is int or (type(result) is float and isfinite(result)))'
  return {checker:`def feasible(case, result):\n${kind==='number'?'    from math import isfinite\n':''}    return ${type} and case[${key(lower)}] <= result <= case[${key(upper)}]\n`,
    evaluator:`def score(case, result):\n    return abs(result - case[${key(target)}])\n`}
}

async function request(path,body) {
  let response
  try {
    response=await fetch('/api/assistant/'+path,{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    })
  } catch {
    throw Error('连接中断，请核对本次请求状态。未自动重试。')
  }
  const result=await response.json()
  if (!response.ok) throw Error(result.error || '助手请求失败')
  return result
}

export function uploadDraft({algorithm,data,testData,evaluator},settings) {
  if (!algorithm?.text || !data?.text) throw Error('请先选择算法代码和开发集。助手可以生成评测函数。')
  const development='dev.'+data.format, test=testData?'test.'+testData.format:''
  const files={'algorithm.py':algorithm.text,[development]:data.text}
  if (test) files[test]=testData.text
  if (evaluator?.text) files['evaluator.py']=evaluator.text
  const {title='自定义实验',description='',goal='',direction='min',strategy,limit,baseline}=settings
  const config={title,description,goal,direction,entry:'algorithm.py:solve',
    evaluator:evaluator?.text?'evaluator.py:evaluate':'',development,test,
    targets:['algorithm.py#function:solve'],guards:{}}
  return {files,config,upload:true,strategy,limit,baseline,checkMode:settings.checkMode}
}

export function loadDraft(ticket) {
  return request('draft',{ticket})
}

function button(key,label,kind='secondary',disabled=false) {
  return `<button type="button" id="assistant-${key}" class="${kind}" ${disabled?'disabled':''}>${label}</button>`
}


const policies={reuse:'复用已有评测器',supplement:'追加可行性检查',generate:'替换评测器'}
const labels={fact:'事实',inference:'推断',conflict:'冲突'}
const line=(key,value)=>`<span>${h(key)} <b>${h(value)}</b></span>`
const check=(attr,label)=>`<label class="assistant-check"><input type="checkbox" ${attr}>${label}</label>`
const inputs=name=>[...panel.querySelectorAll(`input[name="${name}"]:checked`)].map(el=>el.value)
const localActions=()=>button('apply','确认回填')+button('trial','确认并预检','primary')

function overview({config,strategy,limit,baseline,seconds},data) {
  const info=[
    config.description && line('问题',config.description),
    config.goal && line('目标',config.goal),
    line('评测',config.evaluator || '待定义'),
    line('开发集',config.development+(data?.count?' · '+data.count+' 例':'')),
    strategy && line('搜索总时限',strategy.seconds?strategy.seconds+' 秒':'不限'),
    limit && line('调用上限',limit+' 次'),
    seconds && line('单次求解',seconds+' 秒'),
  ]
  const details=[
    line('求解',config.entry),
    config.test && line('独立测试集',config.test+' · 仅本机'),
    strategy?.iterations && line('迭代',strategy.iterations+' 轮'),
    strategy?.target!=null && line('达标分',(config.direction==='min'?'≤ ':'≥ ')+strategy.target),
    ...Object.entries(config.searchGuards??{}).map(([name,d])=>line('搜索',name+(d==='min'?' 不增加':' 不减少'))),
    ...Object.entries(config.guards??{}).map(([name,d])=>line('独立复评',name+(d==='min'?' 不增加':' 不减少'))),
    baseline && line('已测基线',baseline.score),
    ...Object.entries(baseline?.metrics ?? {}).map(([name,v])=>line(name,v))
  ]
  return `<div id="assistant-overview">${info.filter(Boolean).join('')}
    <details><summary>当前设置</summary>${details.filter(Boolean).join('')}</details></div>`
}

function evidence() {
  const facts=state.knowledge.facts
  const conflicts=facts.filter(f=>f.kind==='conflict')
  const others=facts.filter(f=>f.kind!=='conflict')
  const show=rows=>rows.map(({kind,text,source})=>`<div class="assistant-evidence">
    <b>${h(labels[kind])}</b><div>${h(text)}<small>${h(source)}</small></div></div>`).join('')
  return (conflicts.length?`<div class="assistant-caution">${show(conflicts)}请核对下方定义，确认后以修改内容为准。</div>`:'')+
    (others.length?`<details id="assistant-evidence"><summary>事实、推断与来源 · ${others.length}</summary>${show(others)}</details>`:'')
}

function suggestions() {
  return state.knowledge.questions.slice(0,2).map(({text,options},i)=>`
    <div class="assistant-question"><div>${h(text)}</div>
      ${options.map((opt,j)=>button('answer-'+i+'-'+j,h(opt))).join('')}</div>`).join('')
}

function conversation() {
  if (!state.history.length) return ''
  return `<div class="assistant-log" role="log">${state.history.map(({message,answer,questions})=>
    `<div><p>${h(message || '生成评测代码')}</p>
    <p>${h(answer)}</p>${questions.length?`<ol>${questions.slice(0,2).map(q=>`<li>${h(q)}</li>`).join('')}</ol>`:''}</div>`
  ).join('')}</div>`
}

function scope() {
  const {targets}=state.definition
  const choices=new Set([...targets,...state.config.targets,...state.knowledge.targets])
  return `<details id="assistant-scope" ${targets.length?'':'open'}><summary>可进化范围 · <span id="assistant-count">${targets.length}</span> 处${targets.length===1?' · '+h(targets[0]):''}</summary>
    <small>参数优化、算法增强和自主发现是改进意图。勾选的代码块、函数或模块内，模型可修改整个选区。</small>
    ${[...choices].map(key=>check(`name="region" value="${h(key)}" ${targets.includes(key)?'checked':''}`,
      h(key))).join('')}</details>`
}

// This summary describes code only. Trial results are kept on the baseline page.
function checkSummary() {
  const info=state.knowledge.feasibility
  if (!info || !state.knowledge.evaluator) return ''
  const {rules,kind}=info
  const known=info.state==='recognized'
  const missing=info.state==='missing'
  const title=known ? (kind==='inline'?'已识别内置检查':'已有独立检查函数') :
    missing?'未配置检查':'检查覆盖待确认'
  const labels=[...new Set(rules.map(r=>r.label))]
  const outline=known && kind==='inline' ? labels.join('、') : ''
  const caution=known ? '' : missing?'确认是否需要约束。也可以在下方追加检查。':'请核对可能遗漏的条件。有缺失时可追加检查，原评分不变。'
  const rows=rules.map(rule=>`<div class="assistant-rule">
    <b>${h(rule.label)}</b> <small>${rule.static?"仅静态识别 · ":""}${h(rule.source)}:${h(rule.line)}</small>
    <code>${h(rule.code)}</code></div>`).join('')
  return `<div id="assistant-checks">
    <b>${h(title)}</b> ${h(outline || caution)}
    ${rows?'<details><summary>检查依据 · '+rules.length+' 处</summary>'+rows+
      '<small>来自源码，运行结果见基线报告。</small></details>':''}
    ${missing && state.action==='reuse'?check('id="assistant-waive" '+(state.waived?'checked':''),'我确认此任务无需可行性检查'):''}
    </div>`
}

export function setCheckMode(mode) {
  const el=document.getElementById('waived-check')
  if (el) el.hidden=mode!=='waived'
}

export function checkMode() {
  return document.getElementById('waived-check')?.hidden===false?'waived':'auto'
}

function policy() {
  const {knowledge:k,action}=state
  const editing=!!state.existingChecker
  if (!k.evaluator) return ''
  const protectedMetrics=[...Object.keys(k.guards),...Object.keys(k.searchGuards??{})].some(name=>name!=='cases')
  const help={
    reuse:'保留原检查和评分，无需调用模型。',
    supplement:editing?'编辑此前的检查，保留原评分。':'保留原评测与评分，另加检查。',
    generate:'原评测逻辑将替换，应用前请核对差异。'
  }
  return `<div class="assistant-policy"><label>评测方式 <select id="assistant-policy">
    ${Object.entries(policies).map(([v,text])=>v==='generate' && protectedMetrics?
        '<option value="generate" disabled>替换会丢失保护指标</option>':option(v,v==='supplement'&&editing?'修改现有检查':text,action)).join('')}</select></label>
    <small>${help[action]}</small></div>
    <details><summary>查看原评测器 · ${h(state.config.evaluator)}</summary><pre>${h(k.evaluator)}</pre></details>`
}

function objectiveFields() {
  const spec=objectiveModes[state.objective]
  if (!spec) return ''
  const [a,b]=state.objectiveInput ?? ['', '']
  const control=solveControl()
  if (state.objective==='quality' && !control) return ''
  const first=state.objective==='quality'
    ? `<p>求解上限 ${h(control.value)} 秒 · 项目固定</p>`
    : `<label>${spec.first}<textarea id="assistant-objective-first" rows="1" maxlength="350">${h(a)}</textarea></label>`
  return `${first}
    <label>${spec.second}<textarea id="assistant-objective-second" rows="1" maxlength="350">${h(b)}</textarea></label>
    <small>${spec.direction} ${state.knowledge.evaluator?'使用原评测器时请核对其评分是否与目标一致。':''}</small>
    ${button('objective-use','写入目标草稿','secondary')}`
}

function objectiveForm() {
  return `<details id="assistant-objective" ${state.objective?'open':''}><summary>澄清评分目标</summary>
    <label>如何比较结果？
      <select id="assistant-objective-mode">
        ${option('','选择需要澄清的目标',state.objective)}
        ${Object.entries(objectiveModes).filter(([mode])=>mode!=='quality' || solveControl())
          .map(([mode,{label}])=>option(mode,label,state.objective)).join('')}
      </select>
    </label>
    <div id="assistant-objective-fields">${objectiveFields()}</div>
  </details>`
}

function designMessage() {
  return `<label>${state.turn?'补充说明':'首轮需求'}<textarea id="assistant-message" rows="3" maxlength="1500"
    placeholder="说明你想改善什么、如何计分、哪些结果必须拒绝。已有定义会随请求发送。">${h(state.message)}</textarea></label>`
}

function definition() {
  const d=state.definition
  const fields=[['description','问题描述'],['goal','优化目标'],['constraints','硬约束'],['soft','软约束']]
  const missing=!d.description||!d.goal||(!state.knowledge.evaluator&&!d.constraints)
  return [evidence()+
    (state.turn?`<details><summary>最近对话 · ${state.turn} 轮</summary>${conversation()}</details>`:
      state.designer?'':suggestions())+
    (state.scalarData?`<details><summary>数值输出快捷规则</summary>
      <p>用开发集字段限定上下界，以逐例绝对误差和作为主分。</p>${button('scalar','设置简易规则')}</details>`:'')+
    `<details id="assistant-definition-fields" ${missing&&!state.designer?'open':''}><summary>查看或修改实验定义</summary><div class="assistant-grid">
    ${fields.map(([key,label])=>`<label>${label}<textarea id="assistant-${key}" rows="2" maxlength="1000">${h(key==='soft'?state.soft:d[key])}</textarea></label>`).join('')}
    </div>
    ${state.designer?'':state.action==='generate'?
      `<label>新评测主分 <select id="assistant-direction">${option('min','越低越好',d.direction)}${option('max','越高越好',d.direction)}</select></label>`:
      `<small>评测主分${d.direction==='min'?'越低越好':'越高越好'}</small>`}
    ${state.designer?'':objectiveForm()}
    </details>${scope()}${checkSummary()}${policy()}`+
      (state.designer?designMessage()+attachments():''),
    state.designer?button('preview','预览发送内容','primary'):
      button('discuss','与设计师讨论','link')+(state.action==='reuse'?localActions():button('rule-review','核对评测方案','primary'))]
}

function scalarFields() {
  const {fields,cases}=state.scalarData
  const current=state.scalarInput??{}
  const select=(key,label,aliases)=>{
    const guess=fields.find(field=>aliases.includes(field.toLowerCase()))
    return `<label>${label}<select id="assistant-scalar-${key}">${option('','请选择',current[key]??guess??'')}
      ${fields.map(field=>option(field,field,current[key]??guess)).join('')}</select></label>`
  }
  return [`<p>开发集含 ${cases.length} 例，以下只列出每例都有的有限数值字段。</p>
    <div class="assistant-scalars"><label>求解器输出 <select id="assistant-scalar-kind">
    ${option('number','有限数值',current.kind??'number')}${option('integer','整数',current.kind??'number')}</select></label>
    ${select('lower','下界字段',['lo','lower','min','lower_bound'])}
    ${select('upper','上界字段',['hi','upper','max','upper_bound'])}
    ${select('target','目标字段',['target','expected','reference'])}</div>
    <details><summary>查看首例字段值</summary><pre>${h(JSON.stringify(Object.fromEntries(fields.map(field=>[field,cases[0][field]])),null,2))}</pre></details>`,
    button('next','返回定义')+button('scalar-review','核对简易规则','primary')]
}

function ruleReview() {
  const {definition:d,rule,action}=state
  const scalar=rule?scalarReview(d,rule):null
  const mode=action==='supplement'?'保留当前评分，增加可行性检查。':'检查每个实例，汇总各实例得分；有实例检查未通过则拒绝版本。'
  return [`<div class="assistant-decision"><strong>请确认评测方案</strong>
    ${scalar?`<p><b>${scalar.inferred?'建议问题描述':'问题描述'}</b> ${h(scalar.description)}</p>`:''}
    <p>${h(mode)}</p><p><b>目标</b> ${h(rule?.goal??d.goal)} · ${rule||d.direction==='min'?'越低越好':'越高越好'}</p>
    <p><b>硬约束</b> ${h(rule?.constraints??(d.constraints||'请确认需要执行的检查'))}</p></div>
    ${scalar?.changes.length?`<div class="assistant-caution"><p>采用简易规则会替换以下已有设置。</p>
      ${scalar.changes.map(({label,previous})=>`<p><b>原${label}</b> ${h(previous)}</p>`).join('')}
      ${check('id="assistant-confirm-replacement"','采用上方方案并替换这些设置')}</div>`:''}
    ${rule?'<p>应用后会附上按该规则手算的正反例。请核对预期，再运行自测。</p>':''}`,
    button(rule?'scalar':'next','返回修改')+button('confirm-rules',rule?'确认并生成代码':'确认并编辑代码','primary',!!scalar?.changes.length)]
}

function attachments() {
  const {sources,sample}=state.knowledge
  const names=Object.keys(sources)
  if (!names.length && sample==null) return ''
  const count=state.read.length+Number(state.sample)
  return `<details id="assistant-context" ${count?'open':''}><summary>可选上下文 · 只读文件与开发样例</summary>
    <small>默认不发送额外文件或样例。勾选并授权后，会向选定的模型服务发送所选评测器、代码或开发样例。只读文件不加入可进化范围。</small>
    ${names.map(name=>`<div class="assistant-source">
      ${check(`name="read" value="${h(name)}" ${state.read.includes(name)?'checked':''}`,h(name))}
      <details><summary>查看</summary><pre>${h(sources[name])}</pre></details></div>`).join('')}
    ${sample==null?'':`<div class="assistant-source">
      ${check(`id="assistant-sample" ${state.sample?'checked':''}`,'首个开发样例')}
      <details><summary>查看</summary><pre>${h(JSON.stringify(sample,null,2))}</pre></details></div>`}</details>`
}

function designSummary(definition,previous=definition) {
  const fields=[['description','问题描述'],['goal','计分规则'],['constraints','硬约束'],['direction','评分方向']]
  const show=(value,key)=>key==='direction'?(value==='min'?'越低越好':'越高越好'):value
  const stages=[['搜索',state.knowledge.searchGuards],['独立复评',state.knowledge.guards]]
  return `<div class="assistant-decision">
    <strong>${previous===definition?'已确认的评测方案':'建议采用的评测方案'}</strong>
    ${fields.map(([key,label])=>`<p><b>${label}</b> ${h(show(definition[key],key))}
      ${previous[key]&&previous[key]!==definition[key]?`<small>当前为 ${h(show(previous[key],key))}</small>`:''}</p>`).join('')}
    ${stages.flatMap(([stage,guards])=>Object.entries(guards??{}).filter(([key])=>key!=='cases').map(
      ([key,direction])=>`<p><b>${stage}保护</b> ${h(key)} ${direction==='min'?'不得增加':'不得减少'}</p>`)).join('')}
  </div>`
}

function chat() {
  const proposal=state.designer&&state.proposal
  return [conversation()+(proposal?designSummary(proposal,state.definition)+
    button('accept-design','采用方案并同步到工作区','secondary'):'')+
    designMessage()+attachments(),
    button('next','返回定义')+button('preview','预览发送内容','primary')]
}

function generateDesign() {
  return [designSummary(state.definition)+
    '<p>生成的评测器逐例检查并汇总各例得分。</p>'+
    check('id="assistant-case-independent"','我确认仅凭当前实例及求解结果即可判定可行性和得分，无需与原版或其他实例比较。')+
    '<small>需要相对原版的约束或跨实例评分时，请导入自定义评测器。<a href="/project-guide.md" target="_blank" rel="noopener">查看接入规范</a></small>'+
    attachments(),
    button('discuss','继续讨论')+button('preview','预览生成请求','primary',true)]
}

function editCode() {
  const extra=state.action==='supplement'
  const fields=extra?[['checker','feasible(case, result) · 返回布尔值']]:
    [['checker','feasible(case, result) · 返回布尔值'],['evaluator','score(case, result) · 返回数值']]
  return [`<p>${state.modelExamples?'已按确认的方案生成评测代码和正反例。修改代码后仍需重新自测。':state.suggestedTests?'已按确认的简易规则生成代码，可修改后核对差异。':extra?'追加可行性检查，保留现有评分。':'逐例检查并评分，总分为各例之和。'}
    ${state.upload?'双文件只支持受限 Python 语法。':''}每栏填写一个函数，由本机组合。</p>
    ${fields.map(([key,label])=>`<label>${label}<textarea id="assistant-${key}" rows="6"
      class="assistant-code" spellcheck="false">${h(state[key])}</textarea></label>`).join('')}
    <label class="checker-load">从 .py 文件载入检查函数<input id="assistant-load-checker" type="file" accept=".py"></label>
    ${state.modelExamples?'':`<details id="assistant-generate"><summary>用模型生成${extra?'检查函数':'检查与评分函数'}</summary>
      ${attachments()}${check('id="assistant-confirm"','已确认实验定义，生成结果将替换上方编辑内容')}
      ${button('preview','预览生成请求','secondary',true)}</details>`}`,
    (state.modelExamples?button('discuss','继续讨论'):button('next','返回定义'))+
    button('changes','核对代码差异','primary')]
}

function changes() {
  const {diff,source}=state.changes
  return [`<b>${state.knowledge.evaluator?policies[state.action]:'新增评测器'}</b>
    <pre class="diff" id="assistant-diff">${diff.split('\n').map(row=>
      `<span class="${row.startsWith('+')?'added':row.startsWith('-')?'removed':''}">${h(row)||' '}</span>`).join('')}</pre>
    ${state.knowledge.evaluator?`<details><summary>原评测器</summary><pre>${h(state.knowledge.evaluator)}</pre></details>`:''}
    <details><summary>应用后的评测器</summary><pre>${h(source)}</pre></details>
    ${state.suggestedTests?`<details><summary>待核对的自测用例</summary><ul>${state.suggestedTests.map(row=>
      `<li>${h(row.name)} · 预期 ${row.score===null?'拒绝':h(row.score)}</li>`).join('')}</ul></details>`:''}`,
    (state.modelExamples?button('discuss','继续讨论','link'):'')+
    button('edit','继续修改','link')+(state.suggestedTests?button('apply','确认回填','primary'):localActions())]
}

function preview() {
  const provider=state.pending.provider==='qoder'?'Qoder':'Codex'
  return [`<b>本轮将发送给 ${provider} 的内容</b>${state.pending.model?'<small>'+h(state.pending.model)+'</small>':''}
    <small>请检查选中代码与数据是否含敏感信息。独立测试集仅在本机使用。</small>
    <pre id="assistant-payload" tabindex="0">${h(JSON.stringify(state.pending.payload,null,2))}</pre>
    ${check('id="assistant-consent"','已核对内容，同意本次发送并调用 '+provider+' 1 次')}`,
    button('back','返回修改')+button('send',state.pending.body.mode==='chat'?'发送消息':'发送并生成','primary',true)]
}

function drawPanel(title,body,buttons='',summary='') {
  panel.innerHTML=`<div class="assistant-top"><h2 id="assistant-title">${icon('agent')} AI 实验设计师</h2>
    <button type="button" id="assistant-close" aria-label="收起助手">${icon('close')}</button>
    <small>${title}</small></div>
    <div id="assistant-stale" class="assistant-caution" hidden>
      <span id="assistant-stale-message" role="status"></span>
      ${button('refresh','刷新定义')}
    </div>
    <div class="assistant-content"><div id="assistant-main" tabindex="-1">
      <div id="assistant-live" ${summary?'':'hidden'}>${summary}</div>
      <div id="assistant-draft">${body}</div></div>
      <p id="assistant-error" role="alert" hidden></p>
      <div class="assistant-actions"><small id="assistant-status" role="status"></small>${buttons}</div></div>`
}

function showPanel() {
  if (!panel) createPanel()
  intakeAction=null
  const wasHidden=panel.hidden
  panel.hidden=false
  document.getElementById('open-assistant')?.setAttribute('aria-expanded','true')
  if (wasHidden) panel.scrollIntoView({block:'nearest'})
}

export function closeCopilot(restoreFocus=false) {
  if (!panel || panel.hidden) return
  if (state && !busy) collect()
  opening++
  clearTimeout(syncTimer)
  panel.hidden=true
  intakeAction=null
  const trigger=document.getElementById('open-assistant')
  trigger?.setAttribute('aria-expanded','false')
  if (restoreFocus) trigger?.focus({preventScroll:true})
  if ($('consent')) $('consent').checked=false
  if ($('send')) $('send').disabled=true
}

export function showIntake(html,action) {
  showPanel()
  opening++
  state=null
  intakeAction=action
  drawPanel('导入检查',html)
  focusStep()
}

function markStale(snapshot=state) {
  if (!snapshot || snapshot!==state || !snapshot.readCurrent || panel.hidden) return
  let live, key
  try {
    live=snapshot.readCurrent()
    key=JSON.stringify(live)
  } catch {
    // An invalid form can't describe a runnable configuration yet.
  }
  snapshot.stale ||= key!==snapshot.key
  if (!snapshot.stale) return
  $('live').innerHTML=live?
    overview({...live,seconds:solveControl()?.value}):
    '<p>请完成右侧必填设置，以查看当前实验摘要。</p>'
  $('stale').hidden=false
  $('stale-message').textContent=canSync(snapshot) && live?
    '正在同步右侧实验定义…':
    '右侧实验定义已更改。刷新会载入当前定义并清除未回填的草稿。'
  $('draft').inert=true
  if ($('consent')) $('consent').checked=false
  for (const key of ['apply','trial','preview','send','changes']) if ($(key)) $(key).disabled=true
  return live
}

function canSync(snapshot) {
  return !busy && !snapshot.dirty && snapshot.page==='definition' && !snapshot.pending &&
    !snapshot.history?.length && !snapshot.syncFailed
}

export function refreshCopilotState() {
  const current=state
  clearTimeout(syncTimer)
  if (!markStale(current) || !canSync(current) || current.syncing) return
  syncTimer=setTimeout(async()=>{
    if (current!==state || panel.hidden || !canSync(current)) return
    const live=markStale(current)
    if (!live) return
    current.syncing=true
    try {
      await prepare(live,current.callback,current.readCurrent,false,current.acceptDefinition)
    } catch(e) {
      if (current!==state || panel.hidden) return
      current.syncFailed=true
      markStale(current)
      showError(e.message)
    } finally {
      current.syncing=false
    }
  },300)
}

function requireFresh(snapshot) {
  if (snapshot!==state || panel.hidden) throw Error('助手已切换')
  markStale(snapshot)
  if (snapshot?.stale) throw Error('请先刷新右侧实验定义')
}

function render(focus=true) {
  const [body,buttons]=(state.pending?preview:{definition,chat,generate:generateDesign,scalar:scalarFields,review:ruleReview,code:editCode,changes}[state.page])()
  const title=state.pending?'核对发送内容':{definition:'本机摘要',chat:'讨论实验定义',generate:'生成评测器',scalar:'选择字段',review:'评测方案',code:'编辑评测逻辑',changes:'核对差异'}[state.page]
  const count=state.page==='chat' || state.pending?` · 已完成 ${state.turn} 轮，每会话限 12 次，含失败`:''
  const input={...state.knowledge,strategy:state.strategy,config:state.config,seconds:solveControl()?.value}
  drawPanel(title+count,body,buttons,overview(input,state.context.data))
  refreshCopilotState()
  if (focus && !panel.hidden) focusStep()
}

function focusStep() {
  const log=panel.querySelector('.assistant-log')
  if (log) log.scrollTop=log.scrollHeight
  $('main').focus({preventScroll:true})
}

function collect() {
  if (state.pending) return
  if (state.page==='definition') {
    for (const key of ['description','constraints','goal']) state.definition[key]=$(key).value.trim()
    if ($('direction')) state.definition.direction=$('direction').value
    state.definition.targets=inputs('region')
    state.soft=$('soft').value.trim()
    state.waived=$('waive')?.checked ?? false
    if (state.objective) state.objectiveInput=[
      state.objective==='quality'?solveControl()?.value ?? '':$('objective-first').value,$('objective-second').value]
  } else if (state.page==='scalar') {
    state.scalarInput=Object.fromEntries(['kind','lower','upper','target'].map(key=>[key,$('scalar-'+key).value]))
  } else if (state.page==='code') {
    state.checker=$('checker').value
    if ($('evaluator')) state.evaluator=$('evaluator').value
  }
  if ($('message')) state.message=$('message').value
  if ($('context')) {
    state.read=inputs('read')
    state.sample=$('sample')?.checked ?? false
  }
}

function requireScope() {
  if (!state.definition.targets.length) throw Error('请至少勾选一个可进化范围')
}

async function preparePreview() {
  requireScope()
  const {session,definition,soft,action,read,sample}=state
  const generate=['generate','code'].includes(state.page)
  const designTests=state.designer && ['definition','chat','generate'].includes(state.page)
  if (generate && !(designTests ? state.confirmationToken : $('confirm')?.checked))
    throw Error('请先确认实验定义')
  if (designTests && generate && !$('case-independent')?.checked)
    throw Error('请确认当前实例和求解结果足以独立判定')
  const message=generate?'':state.message.trim()
  if (!generate && !message) throw Error('请填写消息')
  const body={session,definition,soft,action,read,sample,turn:state.turn+1,
    mode:generate?'generate':'chat',message,confirmed:generate,consent:false,
    ...(designTests?{designTests:true}:{}),
    ...(designTests&&generate?{confirmationToken:state.confirmationToken,caseIndependent:true}:{})}
  const current=state
  const {payload,provider,model}=await request('preview',body)
  requireFresh(current)
  current.pending={body,payload,provider,model}
}

async function send() {
  if (!state.pending || !$('consent').checked) return
  $('consent').checked=false
  $('send').disabled=true
  $('status').textContent='正在等待模型回复…'
  const {body}=state.pending
  const current=state
  const result=await request('turn',{...body,consent:true})
  if (current!==state) return
  const {answer,questions,turn}=result
  const history=[...state.history,{message:body.message,answer,questions}].slice(-6)
  if (body.designTests) {
    const generated=body.mode==='generate' && !questions.length
    const proposal=questions.length?null:result.proposal
    Object.assign(state,{turn,history,questions,pending:null,message:'',proposal,
      proposalToken:proposal?result.confirmationToken:null,page:generated?'code':'chat'})
    if (generated) Object.assign(state,{checker:result.checker,evaluator:result.evaluator,
      suggestedTests:result.examples,modelExamples:true})
    else state.confirmationToken=null
    return
  }
  const definition=body.mode==='generate'?body.definition:result.definition
  // Only a local click can add a region. A model cannot widen the selection.
  definition.targets=definition.targets.filter(k=>body.definition.targets.includes(k))
  Object.assign(state,{turn,definition,history,questions,pending:null,read:[],sample:false,message:'',
    page:questions.length?'chat':body.mode==='chat'?'definition':'code'})
  if (state.page==='code') {
    state.checker=result.checker
    state.evaluator=result.evaluator
  }
}

function draft(confirmed) {
  requireScope()
  const {session,definition,action,soft}=state
  if (action!=='reuse' && !state.checker.trim()) throw Error('请填写可行性检查函数')
  if (action==='generate' && !state.evaluator.trim()) throw Error('请填写评分函数')
  const checkMode=action==='reuse' && state.waived?'waived':'auto'
  return {session,definition,action,soft,...(checkMode==='waived'?{checkMode}:{}),confirmed,checker:action==='reuse'?'':state.checker,
    evaluator:action==='generate'?state.evaluator:''}
}

async function apply(trial) {
  const current=state
  $('status').textContent='正在校验草稿…'
  const result=await request('apply',draft(true))
  requireFresh(current)
  if (current.suggestedTests) result.suggestedTests=current.suggestedTests
  if (current.modelExamples) result.reviewFixtures=true
  closeCopilot(!trial)
  state=null
  await current.callback(result,trial)
}

function answer(key) {
  const [i,j]=key.slice(7).split('-')
  const {text,options}=state.knowledge.questions[i]
  const option=options[j]
  if (option==='手动填写目标' || option==='补充评分规则') return 'goal'
  if (option==='补充约束') return 'constraints'
  if (option==='最小化' || option==='最大化') {
    state.definition.direction=option==='最小化'?'min':'max'
    return 'goal'
  }
  state.message=[state.message,`${text} ${option}`].filter(Boolean).join('\n')
  state.page='chat'
}

async function act(key) {
  if (busy) return
  if (key==='close') return closeCopilot(true)
  if (key==='refresh') {
    const current=state
    if (current?.syncing) return
    try {
      clearTimeout(syncTimer)
      await prepare(current.readCurrent(),current.callback,current.readCurrent,true,current.acceptDefinition)
    } catch(e) {
      showError(e.message)
    }
    return
  }
  if (!state) return
  const current=state
  const content=panel.querySelector('.assistant-content')
  busy=true
  $('error').hidden=true
  try {
    requireFresh(current)
    collect()
    content.inert=true
    $('close').disabled=true
    let focus
    if (key==='preview') await preparePreview()
    else if (key==='back') state.pending=null
    else if (key==='next') Object.assign(state,{page:'definition',rule:null,suggestedTests:null,
      proposal:null,proposalToken:null,confirmationToken:null,modelExamples:false})
    else if (key==='discuss') {
      requireScope()
      Object.assign(state,{page:'chat',suggestedTests:null,modelExamples:false,confirmationToken:null})
    }
    else if (key==='accept-design') {
      if (!state.proposal || !state.proposalToken) throw Error('请先解决待确认的问题')
      const markup=state.proposal.description+'\n硬约束：'+state.proposal.constraints+
        (state.soft?'\n软约束：'+state.soft:'')
      if (markup.length>1000) throw Error('问题、硬约束和软约束合计最多 1000 字，请在对话中精简方案')
      state.acceptDefinition?.({...state.proposal,description:markup})
      const live=state.readCurrent?.()
      if (live) {
        state.config=live.config
        state.key=JSON.stringify(live)
      }
      Object.assign(state,{page:'generate',definition:state.proposal,confirmationToken:state.proposalToken,
        proposal:null,proposalToken:null,dirty:true})
    }
    else if (key.startsWith('answer-')) {
      state.dirty=true
      focus=answer(key)
    }
    else if (key==='objective-use') {
      state.definition.goal=objectiveDraft(state.objective,...state.objectiveInput)
      state.dirty=true
      focus='goal'
    }
    else if (key==='scalar') state.page='scalar'
    else if (key==='scalar-review') Object.assign(state,{rule:scalarPlan(state.scalarData,state.scalarInput),page:'review'})
    else if (key==='rule-review') Object.assign(state,{rule:null,page:'review'})
    else if (key==='confirm-rules') {
      requireScope()
      const {definition:d,rule}=state
      if (rule) {
        const scalar=scalarReview(d,rule)
        if (scalar.changes.length && !$('confirm-replacement')?.checked) throw Error('请确认将被替换的设置')
        Object.assign(d,{description:scalar.description,goal:rule.goal,constraints:rule.constraints,direction:'min'})
        Object.assign(state,scalarCode(rule),{suggestedTests:rule.checks})
      } else if (!d.description || !d.goal || (state.action==='generate' && !d.constraints)) {
        throw Error('请返回定义，补全问题描述、评分目标及硬约束')
      }
      state.page='code'
    }
    else if (key==='edit') state.page='code'
    else if (key==='send') await send()
    else if (key==='changes') {
      const changes=await request('changes',draft(false))
      requireFresh(current)
      state.changes=changes
      state.page='changes'
    } else if (key==='apply' || key==='trial') return await apply(key==='trial')
    else return
    if (current!==state || panel.hidden) return
    render()
    if (focus) {
      const field=$(focus)
      const container=field?.closest('details')
      if (container) container.open=true
      field?.focus()
    }
  } catch(e) {
    if (current===state && !panel.hidden) {
      if (/会话已更换|草稿已过期/.test(e.message) && state.readCurrent) {
        state.stale=true
        markStale()
      }
      showError(e.message)
    }
  } finally {
    content.inert=false
    $('close').disabled=false
    busy=false
  }
}

function showError(message) {
  $('status').textContent=''
  $('error').textContent=message
  $('error').hidden=false
}

function createPanel() {
  panel=document.createElement('aside')
  panel.id='assistant'
  panel.hidden=true
  panel.setAttribute('aria-labelledby','assistant-title')
  const trigger=document.getElementById('open-assistant')
  trigger?.setAttribute('aria-controls','assistant')
  trigger?.setAttribute('aria-expanded','false')
  panel.addEventListener('click',e=>{
    const btn=e.target.closest('button')
    if (btn?.hasAttribute('data-intake')) intakeAction?.(btn.dataset.intake)
    else if (btn?.id.startsWith('assistant-')) act(btn.id.slice('assistant-'.length))
  })
  panel.addEventListener('input',e=>{
    if (!state) return
    state.dirty=true
    if (state.pending) $('send').disabled=!$('consent').checked
    if (e.target===$('confirm')) $('preview').disabled=!$('confirm').checked
    if (e.target===$('case-independent')) $('preview').disabled=!e.target.checked
    if (e.target===$('confirm-replacement')) $('confirm-rules').disabled=!e.target.checked
    if (e.target.name==='region') {
      const keys=inputs('region')
      $('count').textContent=keys.length
      $('count').nextSibling.textContent=' 处'+(keys.length===1?' · '+keys[0]:'')
    }
  })
  panel.addEventListener('change',async e=>{
    if (!state) return
    state.dirty=true
    if (e.target===$('objective-mode')) {
      state.objective=e.target.value
      state.objectiveInput=null
      $('objective-fields').innerHTML=objectiveFields()
      return
    }
    if (e.target===$('load-checker')) {
      const file=e.target.files[0], field=$('checker')
      if (!file) return
      $('error').hidden=true
      try {
        if (!file.name.toLowerCase().endsWith('.py') || !file.size || file.size>16384)
          throw Error('请选择不超过 16 KiB 的 .py 检查函数')
        const source=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer()).replaceAll('\r\n','\n')
        if (!field.isConnected) return
        if (!field.value.trim() || window.confirm('替换编辑区中的检查函数？')) field.value=source
      } catch(err) {
        if (field.isConnected) showError(err.message)
      }
      e.target.value=''
      return
    }
    if (e.target!==$('policy')) return
    const scroll=$('main').scrollTop
    collect()
    state.action=e.target.value
    if (state.action!=='generate') state.definition.direction=state.config.direction
    render()
    $('main').scrollTop=scroll
    $('policy').focus({preventScroll:true})
  })
  panel.addEventListener('keydown',e=>{
    if (e.key==='Escape' && !busy) closeCopilot(true)
  })
  const page=document.getElementById('page')
  page.prepend(panel)
  for (const event of ['input','change','click']) page.addEventListener(event,e=>{
    if (!panel.contains(e.target)) queueMicrotask(refreshCopilotState)
  })
}

export async function openAssistant(input,existing,callback,readCurrent,acceptDefinition) {
  if (busy) return
  const key=JSON.stringify(input)
  if (state && !panel.hidden) return closeCopilot(true)
  if (state && (key===state.key || state.dirty || state.pending || state.history?.length)) {
    state.callback=callback
    state.readCurrent=readCurrent
    state.acceptDefinition=acceptDefinition
    showPanel()
    render()
    return
  }
  showPanel()
  state=null
  drawPanel('读取实验定义','<p role="status">正在读取当前实验配置…</p>')
  try {
    await prepare(input,callback,readCurrent,true,acceptDefinition)
  } catch(e) {
    if (panel.hidden || intakeAction) return
    drawPanel('无法读取实验定义','<p>请修改右侧设置后，重新打开助手。</p>')
    showError(e.message)
    throw e
  }
}

async function prepare(input,callback,readCurrent,focus,acceptDefinition) {
  const generation=++opening
  const {checkMode,...payload}=input
  const job=preparing.catch(()=>{}).then(()=>{
    if (generation===opening) return request('prepare',{...payload,unified:true,upload:!!input.upload})
  })
  preparing=job
  let prepared
  try {
    prepared=await job
  } catch(e) {
    if (generation===opening) throw e
  }
  if (generation!==opening) return
  state={...prepared,key:JSON.stringify(input),callback,readCurrent,acceptDefinition,waived:checkMode==='waived',message:'',pending:null,
    page:'definition',read:[],sample:false,objective:'',upload:!!input.upload,config:input.config,
    strategy:input.strategy,soft:prepared.knowledge.soft,
    existingChecker:!!prepared.checker,designer:!input.upload&&!prepared.knowledge.evaluator,
    action:prepared.knowledge.evaluator?'reuse':'generate',scalarData:scalarDevelopment(input)}
  if (!input.config.targets.length) state.definition.targets=[]
  render(focus)
}
