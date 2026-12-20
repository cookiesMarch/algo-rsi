import {h} from './ui.js'
import {showIntake} from './assistant.js'

const action=(key,text,cls='secondary')=>`<button type="button" class="${cls}" data-intake="${h(key)}">${h(text)}</button>`
const titles={entry:'求解入口',evaluator:'评测器',development:'开发集',test:'独立测试集',direction:'评分方向',
  scope:'修改范围',dependencies:'项目依赖',description:'问题描述',goal:'优化目标'}

// Only read the exact offending local file, never a sample from a dataset.
function locationOf(message,files) {
  const name=Object.keys(files??{}).sort((a,b)=>b.length-a.length)
    .find(n=>/\.py$/.test(n)||['rsi.json','pyproject.toml'].includes(n)?message.includes(n):false)
  if (!name) return ''
  const lines=files[name].split(/\r?\n/)
  const num=Number(message.match(/第 (\d+) 行/)?.[1])
  const index=Number.isInteger(num)&&num>0?num-1:lines.findIndex(l=>Object.keys(titles).some(key=>message.includes(key)&&l.includes('"'+key+'"')))
  const from=Math.max(0,index-4)
  const excerpt=lines.slice(from,from+10).map((line,i)=>{
    const code=(from+i+1)+'  '+h(line.slice(0,250))
    return from+i===index?'<mark>'+code+'</mark>':code
  }).join('\n')
  return `<h3>${h(name)}</h3><pre>${excerpt}</pre>`
}

export function reportIssue(message,files,retry) {
  const location=document.querySelector('#import-location')
  location.innerHTML=locationOf(message,files)
  location.hidden=!location.innerHTML
  const guide=/Python/.test(message)?'修复所示行及其上一行的语法，再重新导入。':
    /代码块/.test(message)?'检查 EVOLVE-BLOCK 的起止标记和名称，避免嵌套。':
    /rsi\.json/.test(message)?'按项目格式修正配置，或移除可选的 rsi.json 后重新识别。':
    '检查原项目的文件类型、路径和内容，然后重新导入。'
  showIntake(`<section class="intake"><h3>项目未导入</h3><p role="alert">${h(message)}</p>
    <p>${guide}</p>${action('retry','重新导入','primary')}
    <a class="secondary" href="/api/projects/template" download="rsi-starter.zip">下载模板</a></section>`,retry)
}

const labels={vehicles:'车次',distance:'路程',waiting:'等待',cost:'成本',time:'时间'}
export const metricName=k=>Object.hasOwn(labels,k)?labels[k]+' ('+k+')':k

function rulesEditor(metrics) {
  if(!metrics.length)return ''
  return `<details id="local-intent"><summary>补充目标与限制</summary>
    <label>你的要求<textarea id="intent-text" rows="2" placeholder="如保持相同时限，降低成本，某项指标不能增加"></textarea></label>
    <label>保护指标<select id="intent-metric">${metrics.map(k=>`<option value="${h(k)}">${h(metricName(k))}</option>`).join('')}</select></label>
    <select id="intent-mode" aria-label="保护方向"><option value="min">不能增加</option><option value="max">不能减少</option></select>
    <p>何时生效？</p>
    ${action('final','中间允许探索，仅独立复评限制','primary')}
    ${action('both','搜索与独立复评都限制')}
    ${action('search','仅搜索限制')}
    <p id="intent-status" role="status"></p></details>`
}

export function reportProject(meta,callback,problem='') {
  const metrics=meta.intake?.metrics??[]
  const tip=problem?`<p role="alert">${h(problem)}</p>`:''
  const locked=!!meta.nativeSearch || meta.bound
  showIntake(`<section class="intake">
      ${tip}
      <div id="intake-summary"></div>
      ${locked?'':rulesEditor(metrics)}
      <div class="intake-tools">${locked?'':action('scope','查看可进化范围','link')}
      ${action('retry','重新导入','link')}</div>
    </section>`,callback)
  document.getElementById('intent-text')?.addEventListener('input',event=>{
    const content=event.target.value
    const matches=metrics.filter(key=>content.includes(key)||(Object.hasOwn(labels,key)&&content.includes(labels[key])))
    if(matches.length)document.getElementById('intent-metric').value=matches.at(-1)
    if(/不(得|能|可)?(下降|降低|减少)/.test(content)) document.getElementById('intent-mode').value='max'
    if(/不(得|能|可)?(上升|增加|提高)/.test(content)) document.getElementById('intent-mode').value='min'
  })
}

const questions={
  entry:'从哪个函数运行求解？',development:'用哪份数据比较方案？',
  direction:'主分应该越低越好还是越高越好？',evaluator:'怎样为输出计算主分？',
  constraints:'哪些输出必须判为无效？',goal:'这次希望改善什么？',
  description:'需要求解什么问题？',scope:'允许修改哪部分代码？',
  dependencies:'是否已满足项目的运行依赖？',test:'要用哪份独立测试集？',
}
const clip=(value,limit=160)=>{
  const text=(value??'').replace(/\s+/g,' ').trim()
  return text.length>limit?text.slice(0,limit)+'…':text
}
const code=value=>`<code>${h(value)}</code>`
const limitText={min:'不增加',max:'不减少'}
const protection=(guards,searchGuards)=>{
  const search=[],test=[],both=[]
  for (const key of new Set([...Object.keys(searchGuards),...Object.keys(guards)])) {
    const mode=searchGuards[key]
    if (mode && mode===guards[key]) both.push(metricName(key)+limitText[mode])
    else {
      if (mode) search.push(metricName(key)+limitText[mode])
      if (guards[key]) test.push(metricName(key)+limitText[guards[key]])
    }
  }
  return [[both,'搜索与独立复评'],[search,'仅搜索'],[test,'仅独立复评']]
    .filter(([items])=>items.length).map(([items,stage])=>stage+' '+items.join('、')).join('；')
}

const scoreLabel={min:'越低越好',max:'越高越好'}

// Direction applies to the evaluator's score, never to a metric named in the goal.
export function scoreRule(meta,evaluator) {
  const info=meta.intake??{}
  const original=meta.inspectionConfig??meta.config
  const fixed=meta.nativeSearch || meta.bound || meta.reused
  const configured=original.evaluator===evaluator && info.configured?.includes('direction')?original.direction:''
  const modes=info.scoreDirections?.[evaluator]??[]
  const detected=modes.length===1?modes[0]:''
  if (!evaluator) return {value:meta.config.direction||'min',message:'评测主分方向将在确认评测方案时确定。'}
  if (fixed) return {value:meta.config.direction,message:'已固定评测主分，'+scoreLabel[meta.config.direction]+'。'}
  if (configured && detected && detected!==configured)
    return {value:'',message:`项目配置为${scoreLabel[configured]}，评测器为${scoreLabel[detected]}。请确认，预检将核对实际返回值。`}
  if (modes.length>1) return {value:'',message:'评测器存在多种方向，请核对实际采用的主分。'}
  if (!detected&&!configured) return {value:'',message:'未识别到固定主分方向，请核对评测器。'}
  const value=detected||configured
  return {value,message:`${detected?'评测器':'项目配置'}主分${scoreLabel[value]}，预检时核对。`}
}

export function intakeSummary(meta,current,budget='') {
  const data=meta.intake??{}
  const {facts=[],configured=[]}=data
  const inferred=meta.inspectionConfig??meta.config
  const isOriginal=key=>{
    const name=key==='scope'?'targets':key
    return JSON.stringify(inferred[name])===JSON.stringify(current[name])
  }
  const issues=new Map((data.issues??[]).filter(i=>isOriginal(i.field)).map(i=>[i.field,i.message]))
  for (const field of ['entry','development','evaluator','goal','description','scope']) {
    if (!(field==='scope'?current.targets.length:current[field])&&!issues.has(field)) issues.set(field,'')
  }
  const locked=!!meta.nativeSearch || meta.bound
  const full=meta.nativeSearch?.algorithmMode==='full'
  const needsRules=!current.evaluator
  if (current.direction || needsRules) issues.delete('direction')
  else issues.set('direction',scoreRule(meta,current.evaluator).message)
  if (needsRules) issues.set('evaluator','请选择已有评测器，或设计评测规则。')
  const pending=locked?[]:['entry','development','dependencies','evaluator','constraints','direction','goal','scope','test','description']
    .filter(field=>field==='constraints'?needsRules:issues.has(field)).slice(0,2)
  const canDesign=current.entry&&current.development&&!issues.has('entry')&&!issues.has('development')&&!issues.has('dependencies')
  const hasJudgeCandidate=(meta.entries??[]).some(entry=>entry.split(':')[0]!==current.entry.split(':')[0])
  const evidenceIsCurrent=current.evaluator && isOriginal('evaluator')
  const direction=current.direction==='min'?'越低越好':current.direction==='max'?'越高越好':'待确认方向'
  const expression=evidenceIsCurrent?facts.find(f=>f.kind==='fact'&&f.text.startsWith('评分表达式 · '))?.text.split(' · ').slice(1).join(' · '):''
  const constraints=evidenceIsCurrent?data.constraints:null
  const tripCaps=full&&Object.keys(current.searchGuards??{}).some(key=>
    /^vehicles\d*$/.test(key)&&current.searchGuards[key]==='min'&&current.guards?.[key]==='min')
  const protectedMetrics=protection(current.guards??{},current.searchGuards??{})
  const origin=(key,value)=>{
    const name=key==='scope'?'targets':key
    return !isOriginal(key)?'当前表单':configured.includes(name)?'rsi.json':value?'本地推断':'待填写'
  }
  const fields=['entry','development','test','evaluator','goal','direction','scope']
  const next=pending[0]
  const atPreflight=locked||!next
  const primary=atPreflight?action('preflight','前往预检','primary'):
    needsRules&&canDesign&&next==='evaluator'?action('assist','设计评测规则','primary'):
      action(next,titles[next]||'查看问题','primary')
  const detailsRows=fields.map(k=>{
    const value=k==='scope'?current.targets.join('、'):k==='direction'?direction:current[k]
    if (k==='test'&&!value) return ''
    return `<div>${action(k,titles[k],'link')}<small>${origin(k,value)}</small>
      <div>${h(value||'待确认')}</div></div>`
  }).join('')
  const pins=data.environment?.dependencies??[]
  return `<div class="intake-readout">
    <h3>${needsRules?'求解与评分怎么接起来？':'当前实验规则'}</h3>
    ${current.entry||current.development?`<p>${current.entry?`由 ${code(current.entry)} 求解`:'待选求解入口'}，
      ${current.development?`用 ${code(current.development)} 比较结果。`:'待选开发集。'}
      ${current.test?`冻结开发最佳后，用 ${code(current.test)} 独立复评。`:''}</p>`:''}
    ${current.evaluator?`<p>复用 ${code(current.evaluator)}，主分${h(direction)}。
      ${current.goal?h(clip(current.goal)):expression?'评分表达式为 '+h(clip(expression))+'。':''}</p>`:
      '<p>还需要定义评分和无效解的判定，然后生成可核对的评测器。</p>'}
    ${constraints?`<p>从现有评测代码识别到的约束待试跑确认。${h(clip(constraints))}</p>`:''}
    ${full&&!constraints&&current.description?`<p>${h(clip(current.description,124))}</p>`:''}
    ${full?`<p>沿用登记的评分、硬约束和修改范围。${tripCaps?'搜索与独立复评均要求逐例车次不超过各自原始基线。':''}</p>`:
      protectedMetrics?`<p>${h(clip(protectedMetrics))}。</p>`:''}
    ${pending.length?`<div class="intake-decisions"><h4>先确认</h4><ul>
      ${pending.map(key=>`<li>${h(questions[key])}${!['evaluator','constraints'].includes(key)&&issues.get(key)?
        `<small>${h(issues.get(key))}</small>`:''}</li>`).join('')}</ul></div>`:''}
    ${budget?`<p>${h(budget)}</p>`:''}
    ${primary}
    ${!locked&&needsRules&&canDesign&&hasJudgeCandidate?action('evaluator','选择已有评测器','link'):''}
    <details id="intake-evidence"><summary>识别依据与当前配置</summary>
      <div class="intake-fields">${detailsRows}
        <div>运行环境<div>${h(pins.length?'uv · '+pins.join('、'):'Python 3.12 · 标准库与项目模块')}</div></div>
      </div>
      ${protectedMetrics?`<p>${h(protectedMetrics)}。</p>`:''}
      ${issues.size&&!locked?`<ul>${[...issues].map(([key,msg])=>msg&&`<li>${action(key,titles[key]??key,'link')} · ${h(msg)}</li>`).filter(Boolean).join('')}</ul>`:''}
      ${facts.length?`<details><summary>导入时的静态分析</summary>${facts.map(f=>
        `<p>${h(f.text)} <small>${h(f.kind==='inference'?'推断':'来源')} · ${h(f.source)}</small></p>`).join('')}</details>`:''}
    </details>
  </div>`
}

export function syncIntake(meta,current,budget) {
  const node=document.getElementById('intake-summary')
  if (!node||!meta) return
  const markup=intakeSummary(meta,current,budget)
  if (markup===node.dataset.rendered) return
  const states=[...node.querySelectorAll('details')].map(details=>details.open)
  node.innerHTML=markup
  node.dataset.rendered=markup
  node.querySelectorAll('details').forEach((details,i)=>{details.open=states[i]===true})
}
