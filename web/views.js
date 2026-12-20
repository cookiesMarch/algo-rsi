import { result, series, status } from './protocol.js'
import { delta, format, button, details, h, hash, icon, jump, option } from './ui.js'

function heading(ctx, title, subtitle, choose = true) {
  const { rows, row } = ctx
  return `<div class="heading"><div><h1>${h(title)}</h1><div class="muted">${h(subtitle)}</div></div>
    ${choose ? `<span class="badge ${row.verdict === 'promoted' ? 'ok' : ''}">${h(result(row))}</span>
      <select id="candidate" aria-label="选择候选">${rows.map(r => option(r.id, r.id, row.id)).join('')}</select>` : ''}
    </div>`
}

function measurements(metrics, score, prior, reference) {
  const stats = metrics.map(({key, label, direction}) => {
    const current = score[key]
    const previous = prior?.[key]
    const loss = direction === 'min' ? current > previous : current < previous
    return `<div><small>${h(label)}</small><strong>${format(current)}</strong>
      <small class="${prior && loss ? 'warn' : ''}">${prior ? h(delta(current, previous) + ' · 相较' + reference) : '基线实测'}</small></div>`
  })
  if (score.cases) stats.push(`<div><small>可行实例</small><strong>${score.cases.filter(c => c.valid).length} / ${score.cases.length}</strong>
    <small>${format(score.calls)} 次函数调用</small></div>`)
  return `<div class="metrics">${stats.join('')}</div>`
}

// Pixel-space geometry keeps labels and hit targets the same size while dragging.
export function plot(ctx, node) {
  const { row, rows, metric } = ctx
  const points = series(rows, metric)
  const values = points.map(p => p.value).filter(Number.isFinite)
  if (!values.length) return
  const width = node.clientWidth
  const height = node.clientHeight
  const min = Math.min(...values)
  const max = Math.max(...values)
  const gap = Math.max(1, Math.ceil((max - min) / 3))
  const low = Math.floor(min) - (min === max ? 1 : 0)
  const ticks = Math.max(2, Math.ceil((max - low) / gap))
  const axis = Math.max(48, 8 + 7 * Math.max(format(low).length, format(low + ticks * gap).length))
  const spacing = Math.max(1, width - axis - 49) / Math.max(points.length - 1, 1)
  const x = i => axis + 14 + spacing * i
  const tickEvery = Math.max(1, Math.ceil(34 / spacing))
  const selected = points.findIndex(point => point.id === row.id)
  const dense = tickEvery > 1
  const hitWidth = Math.min(46, spacing)
  const y = value => height - 39 - (height - 62) * (value - low) / (ticks * gap)
  const grid = Array.from({length: ticks + 1}, (_, i) => {
    const value = low + gap * i
    return `<text x="${axis}" y="${y(value) + 4}" text-anchor="end">${format(value)}</text>
      <path d="M${axis + 8} ${y(value)}H${width - 22}" stroke="#dbdeeb"/>`
  }).join('')
  const step = points.map((p, i) => i ? `H${x(i)}V${y(p.best)}` : `M${x(i)} ${y(p.best)}`).join('')
  const dots = points.map(({id, value}, i) => {
    const missing = rows[i].phase === 'started' ? '待评' : '无分'
    const label = id + ' ' + (value == null ? missing : metric.label + ' ' + format(value))
    const chosen = row.id === id
    const dy = value == null ? height - 22 : y(value)
    const tick = chosen || (i % tickEvery === 0 && Math.abs(i - selected) >= tickEvery)
    return `<g transform="translate(${x(i)} 0)" tabindex="0" role="button" data-pick="${h(id)}"
      aria-label="${h(label)}" aria-pressed="${chosen}">
      <title>${h(label)}</title>
      <rect x="${-hitWidth / 2}" y="0" width="${hitWidth}" height="${height}" fill="transparent"/>
      ${chosen ? `<path d="M0 8V${height - 34}" stroke="#c67c3d" stroke-dasharray="3 4"/>` : ''}
      ${value == null && (!dense || chosen) ? `<text y="${dy}" text-anchor="middle">${missing}</text>` :
        `<circle cy="${dy}" r="${chosen ? 7 : dense ? 2 : 5}" stroke="white" stroke-width="${dense && !chosen ? .5 : 2.5}" fill="${chosen ? '#af591c' : '#747ca0'}"/>`}
      ${!dense || tick ? `<text y="${height - 10}" text-anchor="middle">${h(id)}</text>` : ''}
    </g>`
  }).join('')
  node.innerHTML = `<svg width="100%" height="100%" aria-label="${h(metric.label)}进化曲线">
    ${grid}<path d="${step}" stroke="#5042b5" fill="none" stroke-width="2.3"/>${dots}</svg>`
}

function comparison({scenario, row, parent, plan, instance}) {
  if (!row.score) return ''
  return scenario.compare?.(plan.metrics, parent?.score && {...parent.score, label: '亲本 ' + parent.id},
    {...row.score, label: (parent ? '候选 ' : '基线 ') + row.id}, instance ?? row.feedbackOut?.case) ?? ''
}

function overview(ctx) {
  const {scenario, plan, row, parent, record, metric} = ctx
  const empty = record.status === 'preparing' ? '正在准备基线' : '无基线成绩，无法绘制曲线'
  return heading(ctx, scenario.title, scenario.summary(plan)) +
    (row.score ? measurements(plan.metrics, row.score, parent?.score, '亲本 ' + parent?.id)
      : `<p class="message">${h(row.id)} · ${h(row.id === 'P00' ? status(record) : row.phase === 'started' ? '待评' : ctx.reason(row.verdict))}，暂无实测分数。 ${jump('查看记录', 'Evolution')}</p>`) +
    `<div class="line"><h2>进化曲线</h2><div class="switch">
      ${plan.metrics.map((m, i) => `<button data-metric="${i}" aria-pressed="${m === metric}">${h(m.label)}</button>`).join('')}
    </div></div>
    <div id="chart">${record.baseline ? '' : empty}</div>
    <div class="legend"><span>候选</span><span>按目标顺序保留的最佳</span><span>当前选择</span>
      <small>${h(record.attempts)} 次尝试 · ${plan.budget.development} 个开发实例</small>
    </div>` + comparison(ctx)
}

function diff(text) {
  return `<pre class="diff">${text.trimEnd().split('\n').map(line =>
    `<span class="${line.startsWith('+    ') ? 'added' : line.startsWith('-    ') ? 'removed' : ''}">${h(line)}</span>`
  ).join('')}</pre>`
}

function code(ctx) {
  const {project, row, parent, file, scenario, draft} = ctx
  const {target, files} = project
  const current = file || target.path
  const focus = current === target.path
  const links = Object.keys(files).map(path =>
    `<button data-file="${h(path)}" aria-pressed="${path === current}">${icon('file')}${h(path.split('/').pop())}${path === target.path ? '' : icon('lock')}</button>`
  ).join('')
  const source = focus && row.trial ? row.trial.source : files[current]
  const text = source.trimEnd().split('\n').map((line, i) =>
    `<span class="${current === target.caller.path && i + 1 === target.caller.line ? 'highlight' : ''}"><i>${i + 1}</i>${h(line)}</span>`
  ).join('')
  return heading(ctx, draft ? ctx.spec.title : '项目源码', draft ? 'Python · ' + project.sha.slice(0,10) : project.sha, !draft) +
    `<p>仅开放 <code>${h(target.path)} · ${h(target.symbol)}</code>。${h(scenario.policy)}
      <button class="link" data-file="${h(target.caller.path)}">调用方 ${h(target.caller.symbol)} · 第 ${h(target.caller.line)} 行 ${icon('jump')}</button></p>
      <div class="tree"><div><strong>${h(target.path.split('/')[0])}/</strong>${links}</div>
      <div><div class="line"><h2>${h(current)}</h2>${focus && row.trial ? hash(row.sha) : hash(project.sha)}</div>
        <pre class="source">${text}</pre>
        ${focus && row.trial ? `<h2>Git Diff · ${h(parent?.id)} → ${h(row.id)}</h2>${diff(row.trial.diff)}
          ${details('相对强基线的补丁', row.trial.patch)}${details('候选源码 SHA-256', row.trial.sha256)}` : ''}
        ${focus && parent && !row.trial ? '<p>本次没有候选补丁，显示基线源码。</p>' : ''}
      </div></div>
      ${details('函数签名与基线摘要', target.signature + '\n' + target.sha256)}
      ${details('已登记的测试', [project.testCommand, ...project.tests].join('\n'))}`
}

export function evaluation(ctx) {
  const {plan, exp, scenario, draft, record} = ctx
  const {probes, budget} = plan
  const passed = probes.filter(p => p.passed).length
  const check = draft ? `<label><input type="checkbox" id="probe"> ${h(scenario.fault)}</label>` : icon('lock')
  const rows = probes.map(p => `<details class="probe ${p.passed ? '' : 'warn'}">
    <summary>${h(p.name)}<span>${h(p.detail)}</span><b>${p.passed ? '通过' : '失败'}</b></summary>
    <pre>${h(JSON.stringify(p, null, 2))}</pre>
  </details>`).join('')
  return heading(ctx, '评测方案', plan.goal, !draft) +
    (exp.description ? `<p class="description">${h(exp.description)}</p>` : '') +
    (plan.valid ? '' : `<p class="message warn">${h(plan.errors.join('。'))}，已禁止启动。</p>`) +
    `<section id="plan"><h2>按顺序比较</h2>
      <p>${plan.metrics.map(m => (m.direction === 'min' ? '最小化' : '最大化') + h(m.label) +
        (m.tolerance ? '（差值小于 ' + h(m.tolerance) + ' 视为持平）' : '')).join('，再')}。平局留旧版。</p>
      <ul class="constraints">${plan.constraints.map(c => `<li>${h(c)}</li>`).join('')}</ul>
      <h2>预算与数据</h2>
      <p>${h(exp.requestedModel ?? '固定工程样例')} · 最多 ${h(exp.limit)} 次尝试，失败计次。${exp.requestedModel ? '单次上限 ' + h(exp.timeoutSeconds) + ' 秒。' : ''}${exp.policy === 'attempts' ? '' : '两份有效补丁后停止。'}</p>
      <p id="datasetInfo">${exp.dataset ? '上传数据' : '内置数据'} · 开发 ${h(budget.development)} 例。${h(scenario.budget(plan))}
        留出 ${h(budget.holdout)} 例独立合成实例。${exp.dataset ? '复评结论只适用于合成实例。' : ''}</p>
      ${exp.dataset ? details('查看开发数据 · ' + exp.datasetSha256.slice(0,12), {
        sha256:exp.datasetSha256, dataset:exp.dataset
      }) : ''}
      ${details('版本、种子与方案摘要', {
        base: exp.project.sha, judge:plan.judgeVersion, data:plan.dataVersion,
        seeds:plan.developmentSeeds, holdoutCommitment:exp.holdoutCommitment, token:exp.token
      })}
    </section>
    <div class="line"><h2>裁判自检 · ${passed} / ${probes.length}</h2>${check}</div>
    ${rows}` + (record ? comparison(ctx) : '')
}

function evolution(ctx) {
  const {rows, row, record, plan, scenario} = ctx
  const ref = sha => h(rows.find(r => r.sha && r.sha === sha)?.id ?? '—')
  const links = row.feedback.map(f => jump(f.id, 'Evolution', f.id)).join(' ')
  const {trial, receipt, firstChange} = row
  return heading(ctx, '候选与反馈', `${record.attempts} 次尝试，${rows.filter(r => r.trial).length} 份实测补丁`) +
    `<div class="scroll"><table><thead><tr><th>候选</th><th>亲本</th><th>当时最佳</th><th>反馈来源</th>
      ${plan.metrics.map(m => `<th>${h(m.label)}</th>`).join('')}<th>结果</th></tr></thead><tbody>
      ${rows.map(r => `<tr class="${r === row ? 'selected' : ''}" data-pick="${h(r.id)}">
        <td><button data-pick="${h(r.id)}">${h(r.id)}</button></td>
        <td>${ref(r.parent)}</td><td>${ref(r.incumbent)}</td><td>${h(r.feedback.map(f => f.id).join('、') || '—')}</td>
        ${plan.metrics.map(m => `<td>${format(r.score?.[m.key])}</td>`).join('')}<td>${h(result(r))}</td>
      </tr>`).join('')}</tbody></table></div>
      <div class="line"><h2>${h(row.id)} · ${h(result(row))}</h2>
        ${trial ? (scenario.compare ? jump(scenario.comparison, 'Evaluation', row.id, 'comparison') : '') + jump('查看 Diff', 'Code', row.id) : ''}
      </div>
      ${row.parent ? `<p>亲本 ${ref(row.parent)} ${hash(row.parent)}　当时最佳 ${ref(row.incumbent)} ${hash(row.incumbent)}　反馈来源 ${links || '无'}</p>
      <p>${ctx.exp.mode === 'fixture' ? '样例假设' : '模型预测'}　${h(receipt?.response?.hypothesis ?? '无预测')}</p>
      <p>裁判实测　${h(ctx.reason(row.feedbackOut?.reason ?? row.verdict))}${trial ? '，' + format(row.score.calls) + ' 次实际调用。' : '，暂无得分。'}</p>
      ${trial ? `<p>首次变化　${h(firstChange ? scenario.change(firstChange) : '选择未改变')}</p>
        ${details('首次选择差异', firstChange)}${details('隔离提交与回归', {sha:trial.sha, ...trial.regression})}` : ''}
      ${row.suggestion ? `<p>本轮建议　${h(row.suggestion)}</p>` : ''}
      ${details('输入反馈', row.feedback)}
      ${receipt ? details('实际请求原文', receipt.prompt) + details('响应与耗时', {...receipt, prompt: undefined}) : ''}
      ${row.feedbackOut ? details('本轮反馈', row.feedbackOut) : ''}` : '开发集强基线，所有候选使用同等求解预算。'}`
}

export function reviewable({record}) {
  return record.experiment.mode === 'codex' && !record.readOnly && record.decision?.eligible && !record.review && !record.reviewBlocked
}

function delivery(ctx) {
  const { record, plan, winner, scenario, live, verified, holdout } = ctx
  const { freeze, decision, review } = record
  const pairs = decision?.holdout
  const title = status(record)
  return heading(ctx, title, decision ? ctx.reason(decision.reason) : '尚无最终裁决', false) +
    `<p>强基线 P00 ${hash(record.experiment.project.sha)}　${freeze ?
      `冻结版本 ${h(freeze.id)} ${hash(freeze.frozen)} · ${h(freeze.at)}` : '未冻结赢家，留出集保持封存。'}</p>
    ${record.reviewBlocked ? `<p class="message warn">${h(record.reviewBlocked)}</p>` : ''}
    ${record.readOnly ? '<p>历史记录只读。可核对证据或离线复算。</p>' : ''}
    ${record.experiment.mode === 'fixture' ? '<p>工程样例仅验证流程，不能从这里创建评审分支。</p>' : ''}
    <div class="actions">
      ${reviewable(ctx) ? button('review', '保留到评审分支') : ''}
      ${decision && !live ? button('verify', ctx.verifying ? '复算中…' : '离线复算', !!ctx.verifying, 'secondary') : ''}
      ${verified ? '<strong class="ok">复算一致</strong>' : ''}
    </div>
    ${review ? details('评审分支与门禁结果', review) : ''}
    ${winner ? details('候选回归 · ' + winner.trial.regression.log, winner.trial.regression) : ''}
    ${pairs ? `<h2>独立复评 · ${pairs.wins} 胜 ${pairs.ties} 平 ${pairs.losses} 负</h2>
      ${measurements(plan.metrics, pairs.candidate, pairs.baseline, '强基线')}
      <p>最差实例 ${h(pairs.worst)}。结论仅适用于本组配对实例。</p>
      ${scenario.compare?.(plan.metrics, {...pairs.baseline, label:'强基线 P00'},
        {...pairs.candidate, label:'冻结 ' + freeze.id}, holdout ?? pairs.worst, true) ?? ''}` : ''}
    ${decision?.patch ? `<h2>基线到冻结版的完整补丁</h2>${diff(decision.patch)}
      ${details('补丁 SHA-256', decision.patchSha256)}` : ''}
    ${details('实验标识', {runId:record.experiment.runId, reason:decision?.reason, commitment:record.experiment.holdoutCommitment})}`
}

export function workspace(ctx) {
  return ({Overview: overview, Code: code, Evaluation: evaluation, Evolution: evolution, Delivery: delivery})[ctx.tab](ctx)
}
