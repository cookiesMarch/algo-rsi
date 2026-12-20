import {baselineReport,candidateCheck,prepared,targetResult} from './preflight.js'
import {elitePanel,progress as searchProgress} from './strategy.js'
import {displayObjective,signedPackingGap} from './curve.js'
import {lineage,score} from './lineage.js'
import {datasetHighlights,datasetResults,runHighlights,solutionReview,exploration,observations,statistics} from './exploration.js'
import {button, details, h} from './ui.js'

export {confirmation} from './preflight.js'

export function planPage(plan,busy=false) {
  return prepared(plan,busy,breakdown(plan.baseline))
}

export const statuses = {
  running:'进化中', completed:'已完成', stopped:'已停止', blocked:'已阻断', interrupted:'运行中断', broken:'记录不完整'
}
export const number = value => Number.isFinite(value)
  ? value.toLocaleString('en-US', {maximumSignificantDigits: 16}) : '—'
export const direction = inputs => inputs.direction === 'min' ? '越低越好' : '越高越好'
const result = row => row.phase === 'started' ? '提案中' : row.island ?
  ({promoted:'刷新最佳', rejected:'未刷新最佳', tie:'与最佳同分'})[row.verdict] ?? '未计分' : ({
  baseline:'基线', promoted:'保留', rejected:'淘汰', tie:'持平，保留亲本'
})[row.verdict] ?? '未计分'

export function rows(record) {
  const versions = new Map([['P00', {id:'P00',best:'P00',evaluation:record.baseline,
    verdict:'baseline',source:record.inputs.algorithm}]])
  for (const e of record.events) {
    const unfinished = e.phase === 'started' && record.status !== 'running'
    if(e.phase==='finished' && versions.get(e.id)?.at) {
      versions.set(e.id,{...e,at:versions.get(e.id).at})
      continue
    }
    versions.set(e.id, unfinished ? {...e, phase:'incomplete',reason:'本次提案未取得完整回执。'} : e)
  }
  return Array.from(versions.values())
}

export function metrics(values) {
  return `<div class="metrics">${values.map(([label, value, detail]) =>
    `<div><small>${h(label)}</small><strong>${h(value)}</strong><small>${h(detail)}</small></div>`
  ).join('')}</div>`
}

export function measured(inputs, baseline, count) {
  return metrics([
    ['基线总分',number(baseline.score), direction(inputs)],
    ['开发实例',count,'逐例评测后求和'],
    ['调用上限',inputs.limit + ' 次','失败计次']
  ])
}

export function breakdown(baseline, current) {
  return `<details><summary>逐例得分</summary><table><thead><tr><th>实例</th><th>基线</th>
    ${current ? '<th>候选</th>' : ''}</tr></thead><tbody>
    ${(baseline.scores ?? []).map((v,i)=>`<tr><td>${i+1}</td><td>${number(v)}</td>
      ${current ? `<td>${number(current.scores?.[i])}</td>` : ''}</tr>`).join('')}
    </tbody></table></details>`
}

export function diff(text) {
  return `<pre class="diff">${text.trimEnd().split('\n').map(line => {
    const cls = /^\+(?!\+\+)/.test(line) ? 'added' : /^-(?!--)/.test(line) ? 'removed' : ''
    return `<span class="${cls}">${h(line) || ' '}</span>`
  }).join('')}</pre>`
}

// Single-set results disclose the winner without making a deployment recommendation.
export function singleDataset(record) {
  return !record.supplement && !record.testReport && (record.config ?
    !record.config.test : record.generalization?.reason==='not_provided' ||
    (record.testCount===0 && !record.inputs?.testText))
}

export function recommendation(record) {
  if (singleDataset(record)) return null
  if (!record.selected || !record.selectedSource || ['running','interrupted'].includes(record.status)) return null
  if (record.status==='completed' && record.generalization?.passed && record.generalization.reason==='passed') {
    return {id:record.selected,source:record.selectedSource}
  }
  return {id:'P00',source:record.inputs.algorithm}
}

function validation(record) {
  const test=record.testReport??record.generalization
  if (record.supplement) return '事后复评 · 仅供参考'
  if (test?.passed===true && record.status==='completed') return '独立复评通过'
  if (test?.reason==='failed') return '独立复评执行失败'
  if (record.status==='running' && record.frozen) return '独立复评中'
  if (record.testReport || ['no_gain','regression','invalid'].includes(test?.reason)) return '独立复评未通过'
  if ((record.config?.test || record.testCount) && !record.frozen) return '独立测试集未开封'
  return '独立测试集未验证'
}

const testReasons = {
  not_provided:'未提供独立测试集，泛化能力未验证。',
  sealed:'独立测试集未开封，泛化能力未验证。',
  failed:'独立测试集执行失败，无法验证泛化能力。',
  passed:'独立测试集总分严格改善，所有实例均无退化。',
  no_gain:'独立测试集总分没有严格改善。',
  regression:'至少一个独立测试集实例出现退化。',
  invalid:'独立测试集中存在不可行解。'
}

export function stopReason(record) {
  const message=record.reason??''
  return record.mode==='offline' ? message.replace('已用完模型调用预算','已完成受控提案') : message
}

// The selected node follows navigation. The winner and delivery always follow the record.
export function delivery(record,versions,selected,downloads,part) {
  const config=record.config??record.inputs
  const winner=versions.find(r=>r.id===record.best)??versions[0]
  const live=record.status==='running'
  const objective=displayObjective(record)
  const single=singleDataset(record)
  const packing=signedPackingGap(record)
  const offline=record.mode==='offline'
  const test=record.testReport??record.generalization
  const verified=record.status==='completed' && selected && selected!=='P00' && !record.supplement &&
    test?.passed===true
  const validationStatus=packing&&single?'仅验证本次固定实例':single?'泛化未验证':validation(record)
  const finalDecision=record.status==='interrupted'?'运行中断，未形成推荐。':
    validationStatus+'，'+(selected==='P00'?'保留基线 P00':selected?'推荐 '+selected:'无推荐版本')+'。'
  const finalHeading=`<strong class="${verified?'ok':''}">${h(finalDecision)}</strong>`
  const developerBest=!single&&winner.id!==selected&&winner.id!=='P00'?
    `<span class="alternate">开发最佳 ${h(winner.id)}</span>`:''
  const links=downloads?`<div class="delivery-actions">${downloads}</div>`:''
  const reason=test?.reason?
    (Object.hasOwn(testReasons,test.reason)?testReasons[test.reason]:test.reason):
    !single&&!live&&!record.supplement&&validationStatus==='独立测试集未开封'?
      (winner.id==='P00'?'开发集未产生优于基线的版本。':'搜索结束时未满足独立复评条件。'):''
  if (part==='results') return `<div class="delivery scorecard">
    ${datasetResults(record,winner,single?'实验最佳':'开发最佳',validationStatus,true)}
    ${solutionReview(record,winner)}
    <div class="decision-notes"><span>${objective.metric?h(objective.label)+direction(objective):'开发集主分'+direction(config)}</span>${targetResult(record,winner)}</div>
    ${reason&&!record.supplement?`<p class="decision-basis">${h(reason)}</p>`:''}
    <div class="delivery-actions">
      ${downloads}<button type="button" class="secondary" data-report-download="${h(single?'':selected)}">下载实测结果 JSON</button>
    </div>
  </div>`
  const goal=packing?
    `在单位正方形内放置 ${record.baseline.artifacts.circles.length} 个互不重叠、允许相切的圆，使半径总和最大。`:
    part==='lead'&&!record.study?(record.business?.goal??config.goal??'').replace(/\s+/g,' ').trim():''
  const headline=record.status==='interrupted'?finalDecision:winner.id==='P00'?'尚无改善 · 基线 P00':'实验最佳 '+winner.id
  const chars=[...goal]
  const excerpt=chars.length>72?chars.slice(0,72).join('')+'…':goal
  return `<div class="delivery result-intro">
    <header class="heading"><h1>${h(record.displayTitle||config.title||'进化结果')}</h1>
      ${offline?'<span class="badge">离线回放 · 未调用模型</span>':''}</header>
    ${excerpt?`<p class="note">${h(excerpt)}</p>`:''}
    ${live?'':`<div class="delivery-recommendation"><div>${single?
      `<strong>${h(headline)}</strong>`:finalHeading}${developerBest}</div>${links}</div>`}
    <div class="result-lead${live?' live-result':''}">
      <div class="result-deltas">${datasetHighlights(record,winner)}${part==='lead'&&!live?runHighlights(record,versions):''}</div>
    </div>
    ${part==='lead'?'':`<div class="decision-notes">${targetResult(record,winner)}
      ${!live && record.reason?`<span>${h(stopReason(record))}</span>`:''}</div>${statistics(record,versions)}`}
  </div>`
}

export function evolution(record,versions,row) {
  const objective=displayObjective(record)
  return lineage(versions,row,objective.direction,objective.metric?objective:null)
}

function stability(record) {
  const test = record.supplement?.assessment ?? record.generalization ?? {reason:'not_provided'}
  const pending = record.status==='running'
  const verdict = testReasons[test.reason] ?? '独立测试集结果无法核验。'
  return `<section id="generalization">
    <div class="line"><h2>稳定性报告</h2>
      <span class="badge ${!pending && !record.supplement && test.passed ? 'ok' : ''}">${validation(record)}</span>
    </div>
    ${record.supplement ? `<p>事后复评版本 ${h(record.supplement.candidate)}。原实验裁决仍按当时保存的证据。</p>` +
      details('复评输入 CSV',record.supplement.testText) : ''}
    <p>${h(record.frozen ? '冻结 ' + record.frozen + '。' : '')}
      ${h(pending && record.frozen ? '正在用独立测试集比较冻结版本与原始基线。' : verdict)}</p>
    ${test.rows?.length ? `<p>独立测试集 ${h(test.count)} 例 · ${h(test.wins)} 胜 ${h(test.ties)} 平 ${h(test.losses)} 负
      ${test.invalid ? ' · ' + h(test.invalid) + ' 例不可行' : ''}　基线 ${number(test.baseline)} → 冻结版 ${number(test.candidate)}</p>
      ${metrics([
        ['平均改善',number(test.meanGain==null?null:+test.meanGain.toFixed(4)),'正数表示改善'],
        ['改善值标准差',number(test.stdGain==null?null:+test.stdGain.toFixed(4)),'总体标准差'],
        ['最差退化',number(test.worstLoss),test.worstLoss ? test.worstCase : test.worstLoss===0 ? '无退化' : '无法计算']
      ])}
      <details><summary>独立测试集逐例得分</summary><div class="scroll"><table>
        <thead><tr><th>实例</th><th>基线</th><th>冻结版</th><th>改善</th></tr></thead>
        <tbody>${test.rows.map(r=>`<tr class="${r.gain<0 || r.gain==null ? 'warn' : ''}">
          <td>${h(r.id)}</td><td>${number(r.baseline)}</td><td>${number(r.candidate)}</td>
          <td>${number(r.gain)}</td></tr>`).join('')}</tbody>
      </table></div><p class="note">结论仅适用于本次测试实例。不可行或无法计算的值用横线表示。</p></details>` : ''}
  </section>`
}

export function report(record, pick) {
  const {baseline} = record
  const versions = rows(record)
  const row = versions.find(v=>v.id===pick) ?? versions.at(-1)
  const selected=recommendation(record)
  const downloads=singleDataset(record) && record.bestSource ?
    button('best','下载实验最佳 '+record.best,false,'primary') :
    (record.bestSource && record.best!==selected?.id ?
    button('best','下载开发最佳 '+record.best,false,'secondary') : '')+
    (selected ? button('selected','下载推荐版本 '+selected.id) : '')
  const parent = versions.find(v=>v.id===row.parent)
  const label = row.id === 'P00' ? '初始算法' : row.parent ? row.parent + ' → ' + row.id : row.id
  const movement=row.migrant?`迁移亲本，岛 ${row.fromIsland} → 岛 ${row.island}`:row.island?'岛 '+row.island:''
  return `${delivery(record,versions,selected?.id,downloads)}
    ${baselineReport(record)}
    ${exploration(record,versions,row,evolution(record,versions,row),
      delivery(record,versions,selected?.id,downloads,'results')+stability(record))}
    <details class="version-inspector"><summary>版本详情 · ${h(row.id)}</summary>
    <div class="line detail-head"><h2>${h(label)}${row.diff ? ' · Diff' : ''}</h2>
      <strong>${number(score(row))}</strong><small>${h(movement)}</small>
      ${row.source ? button('version','下载 '+row.id,false,'secondary') : ''}
      <span class="badge ${row.verdict==='promoted'?'ok':''}">${result(row)}</span></div>
    <p>${h(row.reason || (parent ? '正在等待模型返回提案并在本地评测。' : '本地实测的初始版本。'))}</p>
    ${candidateCheck(record,row)}
    ${row.receipt?.response?.hypothesis ? `<p>模型假设　${h(row.receipt.response.hypothesis)}</p>` : ''}
    ${row.evaluation ? breakdown(baseline,parent && row.evaluation) : ''}
    ${row.diff ? diff(row.diff) : row.source ? `<pre>${h(row.source)}</pre>` : ''}
    ${row.diff && row.source ? details('查看源码',row.source) : ''}
    ${row.feedback ? details('本轮收到的反馈', row.feedback) : ''}
    ${row.receipt?.prompt ? details('实际提案请求',row.receipt.prompt) : ''}
    ${row.receipt ? details('提案回执',{...row.receipt,prompt:undefined}) : ''}
    </details>
    ${elitePanel(record,versions,row.id)}`
}

export function timeline(record, pick, verified, verifying) {
  const versions = rows(record)
  const live = record.status === 'running'
  const selected = pick ?? versions.at(-1).id
  const latest = versions.at(-1)
  const progress = record.frozen ? '已冻结 ' + record.frozen + '，正在复评。' : record.stopRequested ? '等待当前尝试结束。' :
    latest.phase==='started' ? latest.id + ' 正在生成和评测候选…' :
    latest.id==='P00' ? '基线完成，等待首轮提案。' : '正在汇总实测结果…'
  return `<div class="agentHead"><strong>${h(statuses[record.status] ?? record.status)}</strong>
    ${live ? record.frozen ? '' : button('stop',record.stopRequested ? '已请求停止' : '停止实验',record.stopRequested,'link')
      : record.status==='interrupted' ? '' : button('verify',verifying ? '复算中…' : verified ? '复算一致' : '离线复算',verified || !!verifying,'link')}</div>
    <div class="ledger">
      <div class="line"><h2>${live ? (record.mode==='qoder'?'Qoder':'Codex')+' · OpenEvolve' : versions.length===1 ? '仅基线 · 未发起提案' : '真实 '+(record.mode==='qoder'?'Qoder':'Codex')+' · 历史回放'}</h2><small>调用 ${versions.length-1} / ${h(record.inputs.limit)} 次</small></div>
      ${searchProgress(record,versions)}
      <p>${h(live ? progress : record.reason)}</p>
      ${observations(record,versions)}
      ${versions.map(r => `<button class="entry" data-pick="${h(r.id)}" aria-pressed="${r.id===selected}">
        <b>${h(r.id)}</b>${r.island?`<small>岛 ${h(r.island)}</small>`:''}<span>${result(r)}</span><strong>${number(score(r))}</strong></button>`).join('')}
      <h2>问题与约束</h2><p>${h(record.inputs.description)}</p>
      <p class="note">开发集 ${h(record.count)} 例 · 独立测试集 ${h(record.testCount ?? 0)} 例</p>
      ${details('实验信息',{id:record.id,createdAt:record.createdAt,datasetSha256:record.datasetSha256,testSha256:record.testSha256})}
    </div>`
}
