import { scenarioFor } from './scenarios.js'

// Keep started attempts visible, then replace them in place when their receipts arrive.
export function candidates(record) {
  const sha = record.experiment.project.sha
  const base = { id: 'P00', sha, score: record.baseline, best: sha, feedback: [] }
  const rows = new Map([[base.id, base]])
  for (const event of record.events) {
    rows.set(event.id, {
      ...event, sha: event.trial?.sha, score: event.trial?.evaluation,
      best: event.best ?? event.incumbent
    })
  }
  return Array.from(rows.values())
}

export function series(rows, metric) {
  const value = row => row?.score?.valid ? row.score[metric.key] ?? null : null
  return rows.map(row => ({
    id: row.id, value: value(row),
    best: value(rows.find(r => r.sha === row.best))
  }))
}

export function context(state) {
  const record = state.record
  const exp = record.experiment
  const spec = state.index?.projects?.find(project => project.id === exp.plan.scenario)
  const scenario = scenarioFor(exp.plan.scenario, spec?.title)
  const rows = candidates(record)
  const row = rows.find(r => r.id === state.pick) ?? rows.findLast(r => r.score?.valid) ?? rows.at(-1)
  const version = sha => rows.find(r => r.sha && r.sha === sha)
  return {
    ...state, rows, row, exp, spec, scenario, reason: code => scenario.reasons?.[code] ?? reason(code), plan: exp.plan, project: exp.project,
    parent: version(row.parent), incumbent: version(row.incumbent),
    best: version(record.best), winner: version(record.freeze?.frozen),
    metric: exp.plan.metrics[state.metric] ?? exp.plan.metrics.at(-1),
    live: ['running', 'preparing', 'frozen'].includes(record.status),
  }
}

export function result(row) {
  if (row.id === 'P00') return '强基线'
  if (row.phase === 'started') return '待回执'
  return ({promoted: '刷新最佳', rejected: '未晋级', tie: '持平'})[row.verdict] ?? '未计分'
}

export function reason(code) {
  return ({
    no_winner: '没有候选严格优于开发基线', insufficient_trials: '有效评测不足两次',
    no_holdout_gain: '留出汇总未严格改善',
    infeasible: '存在不可行解', regression_failed: '回归失败', passed: '配对复评与候选回归通过',
    user_stop: '用户已停止后续尝试', execution_failed: '执行故障',
    duplicate: '规则重复', invalid_response: '输出未通过格式校验',
    invalid_events: '模型事件流校验失败', auth: '模型认证失败', quota: '模型额度不足',
    unavailable: '模型不可用', cli_error: '本机客户端出错', tool_use: '检测到工具调用',
    output_limit: '输出超出上限', timeout: '请求超时', improved: '开发集严格改善',
    tie: '得分持平，保留原版'
  })[code] ?? code ?? '尚无回执'
}

export function status(record) {
  const code = record.status
  if (record.review) return record.review.withdrawnAt ? '评审已撤回' : '已保留评审分支'
  if (code === 'eligible' && record.experiment.mode === 'fixture') return '工程验证通过'
  if (record.reviewBlocked) return '复评通过，暂不可评审'
  if (code === 'eligible' && record.readOnly) return '符合评审条件'

  return ({
    preparing: '求解基线', running: '搜索中', frozen: '独立复评中',
    blocked: '执行受阻', interrupted: '运行中断', stopped: '已停止',
    eligible: '可提交评审', rejected: '保留强基线'
  })[code] ?? code
}
