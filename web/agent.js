import {result, status} from './protocol.js'
import {change, format, button, h, icon, jump, option} from './ui.js'
import {reviewable} from './views.js'

export function allowedAttempts({mode, scenario, index}) {
  return mode === 'fixture' ? scenario?.fixtureLimit ?? 2 : index.limits.attempts
}

export function attemptLimit(state) {
  const value = Number(state.limit)
  return /^\d+$/.test(state.limit) && value >= 1 && value <= allowedAttempts(state) ? value : null
}

function event(title, body, links = '') {
  return `<section class="event"><strong>${h(title)}</strong><p>${h(body)}</p>
    <div class="actions">${links}</div></section>`
}

function datasetInput({spec, scenario, upload, dataError}) {
  const formats = spec.datasetFormats
  if (!formats?.length) return '<div class="dataset">输入数据　内置实例</div>'
  const accept = formats.map(f => '.' + f).join(',')
  const label = upload?.name ?? (dataError ? '重新选择文件' : '内置实例')
  return `<div class="dataset">
      <div class="line"><strong>输入数据</strong>
        ${upload || dataError ? button('builtin','恢复内置',false,'link') : ''}
        <label class="file">${upload ? '替换' : '上传'} ${h(formats.join(' / ').toUpperCase())}
          <input id="dataset" type="file" accept="${h(accept)}" aria-label="上传输入数据">
        </label>
      </div>
      <div id="datasetStatus" class="note">${h(label)} · ${upload ? format(new TextEncoder().encode(upload.text).length) + " 字节" : "UTF-8 · 上限 64 KiB"}</div>
      ${dataError ? `<p class="warn" role="alert">${h(dataError)}</p>` : ''}
      ${scenario?.sample ? `<details><summary>格式与样例</summary>
        <p>${h(scenario.format)}</p><pre>${h(scenario.sample.text)}</pre>
        ${button('sample','载入 CSV 样例',false,'secondary')}</details>` : ''}
    </div>`
}

export function setup(state) {
  const {draft, project, goal, description, mode, spec, index} = state
  const valid = draft?.plan.valid
  const maximum = allowedAttempts(state)
  const limitError = attemptLimit(state) === null
  return `<label>示例项目<select id="registered">
      ${index.projects.map(p => option(p.id, p.title, spec.id)).join('')}
    </select></label>
    <div class="binding">${icon('lock')}<span>评测函数 <code id="evaluator">${h(spec.evaluator)}</code></span></div>
    <label>问题描述与约束<textarea id="description" rows="2" maxlength="1000">${h(description)}</textarea></label>
    <label>优化目标<textarea id="goal" rows="2" maxlength="160">${h(goal)}</textarea></label>
    ${datasetInput(state)}
    <div class="limits">
      <label>提案来源<select id="mode">
        ${option('fixture','固定样例 · 本地运行',mode)}
        ${option('codex','真实 Codex',mode)}
      </select></label>
      <label>尝试次数${mode === 'codex' ?
        `<input id="limit" type="number" min="1" max="${maximum}" step="1" required inputmode="numeric"
          aria-describedby="limit-message" aria-invalid="${limitError}" value="${h(state.limit)}">` :
        `<select id="limit">${Array.from({length:maximum}, (_,i) => option(i+1,i+1 + ' 次',Number(state.limit))).join('')}</select>`}
      </label>
    </div>
    <p id="limit-message" class="note" aria-live="polite" ${limitError ? '' : 'hidden'}>请输入 1–${maximum} 的整数。</p>
    <p class="note">${mode === 'fixture' ? '固定提案在本机运行。' : '失败计次，消耗本机 Codex 额度。'}</p>
    <div class="actions">${button('plan', '生成方案', !project || !!state.dataError || limitError, draft ? 'secondary' : 'primary')}
      ${button('confirm', '确认启动', !valid || !!index.active || !!index.otherActive)}</div>
    ${draft ? event(valid ? '方案待确认' : '未通过校验', valid ?
      '请核对目标顺序、约束、预算和自检。' :
      draft.plan.errors.join('。'), jump('查看评测方案', 'Evaluation') +
      (draft.plan.errors.some(msg => msg.includes('目标')) ? button('clarify','采用推荐目标',false,'secondary') : '')) : ''}
    <p id="waiting" ${(state.index.active || state.index.otherActive) ? '' : 'hidden'}>已有实验在运行，完成后才能启动新实验。</p>`
}

function finding({row, parent, plan, reason}) {
  if (row.phase === 'started') return '正在等待本轮评测完成。'
  if (!row.score && !parent) return '尚无基线求解结果。'
  if (!row.score) return reason(row.verdict) + '，暂无实测分数。'
  if (!parent) return '后续版本与这份原始实现使用相同的求解预算。'
  const worst = row.feedbackOut?.case
  const old = parent.score.cases?.find(item => item.id === worst)
  const now = row.score.cases?.find(item => item.id === worst)
  const verdict = row.feedbackOut?.reason
  return (verdict ? reason(verdict) + '。' : '') + `相较亲本 ${parent.id}，${change(plan.metrics, parent.score, row.score)}。` +
    (now && old ? `${worst} 的${change(plan.metrics, old, now)}。` : '')
}

export function answer(ctx, question) {
  const {row, record, parent, incumbent, scenario, reason} = ctx
  const on = tab => ({tab, pick: row.id, title:row.id + ' · 记录解读'})
  if (/交付|留出|采纳|冻结|复评/.test(question)) {
    return {...on('Delivery'), text: status(record) + '。' + (record.decision ?
      reason(record.decision.reason) : '尚无最终裁决。')}
  }
  if (/预测|假设/.test(question)) {
    return {...on('Evolution'), text:(ctx.exp.mode === 'fixture' ? '样例假设为「' : '模型预测为「') + (row.receipt?.response?.hypothesis ?? '无记录') + '」。' + finding(ctx)}
  }
  if (/亲本|来源|反馈|最佳|请求/.test(question)) {
    return {...on('Evolution'), text:parent ?
      `亲本 ${parent.id}，当时最佳 ${incumbent?.id}，反馈来自 ${row.feedback.map(f => f.id).join('、') || '首轮，无此前反馈'}。` :
      '强基线是搜索起点，没有亲本。'}
  }
  if (/代码|源码|公式|函数|怎么改|规则|diff/i.test(question)) {
    return {...on('Code'), text:row.trial ?
      `候选函数实际调用 ${format(row.score.calls)} 次。${row.firstChange ? scenario.change(row.firstChange) : '选择未改变。'}` :
      '没有候选补丁，可查看基线源码。'}
  }
  if (/约束|预算|目标|自检/.test(question)) {
    return {...on('Evaluation'), text: ctx.plan.constraints.join('，') + '。' + ctx.scenario.budget(ctx.plan)}
  }
  if (/为什么|原因|失败|改善|顺序|对比|结果|分数|晋级|反例|变化|表现|指标|退化|淘汰/.test(question) || scenario.comparisonQuestion?.test(question)) {
    return {...on(parent && row.score ? 'Evaluation' : 'Evolution'), at: row.score ? 'comparison' : '',
      text: finding(ctx)}
  }
  return {...on('Evolution'), text:'可从这份记录核对晋级原因、亲本、反馈、预测、代码、约束或交付。'}
}

export function conversation(ctx) {
  const {row, rows, parent, best, plan, record, chats, winner, live, reason, scenario} = ctx
  const events = [
    event('评测口径已锁定', '按' + plan.metrics.map(m => m.label).join('、') + '依次比较。' +
      plan.probes.length + ' 项裁判自检通过。', jump('查看评测方案','Evaluation')),
    event(row.id + ' · ' + result(row), finding(ctx),
      (row.score && parent && scenario.compare ? jump('查看' + (row.verdict === 'rejected' ? '失败实例' : scenario.comparison), 'Evaluation', row.id, 'comparison') : '') +
      (row.trial ? jump('查看代码 Diff','Code',row.id) : jump('查看记录', 'Evolution', row.id)))
  ]
  const last = rows.at(-1)
  if (live) {
    events.push(event(status(record), `${last.id} · ${result(last)}。已授权 ${record.attempts} / ${ctx.exp.limit} 次尝试。`,
      jump('查看进度','Evolution',last.id)))
  } else {
    const leader = best?.score ? '开发最佳 ' + best.id : '无基线成绩'
    const text = record.reviewBlocked || (record.decision ? reason(record.decision.reason) : '未完成裁决') + '。'
    events.push(event(status(record), (winner ? '冻结 ' + winner.id : leader) + '。' + text,
      jump('查看交付','Delivery') + (reviewable(ctx) ? button('review','确认交付',false,'link') : '')))
  }
  for (const chat of chats.filter(c => c.pick === row.id)) {
    events.push(`<p class="question">${h(chat.question)}</p>`, event(chat.title, chat.text,
      chat.tab ? jump('查看依据',chat.tab,chat.pick,chat.at) : ''))
  }
  return `<p class="question">${h(plan.goal)}</p><div class="events">${events.join('')}</div>`
}

export function composer(ctx) {
  const {row, live, record, exp} = ctx
  const control = live && !record.readOnly && !record.freeze && !record.stopRequested
  const suggest = control && record.attempts < exp.limit
  const sample = row.verdict === 'rejected' ? '为什么没晋级？' : '反馈来源是谁？'
  return `<textarea id="question" aria-label="候选追问或建议" maxlength="160" rows="2"
      placeholder="针对 ${h(row.id)} 追问，例：${sample}"></textarea>
    <div class="line">
      <small>${h(row.id)} · 本地查证</small>
      ${suggest ? button('suggest', '建议下一轮', false, 'link') : ''}
      <button class="primary" data-act="ask" aria-label="追问">追问${icon('send')}</button>
    </div>`
}
