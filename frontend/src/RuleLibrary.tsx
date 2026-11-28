import { useCallback, useEffect, useState } from 'react'
import { BookOpen, Brain, ChevronRight, ExternalLink, FileCheck2, Info, LoaderCircle, Search, ShieldCheck, Sparkles } from 'lucide-react'
import { api } from './api'
import type { L4StudySummary, MedicalRule, RuleCatalog, RuleCondition } from './types'

const organs: Record<string, string> = { all: '全部条目', lung: '肺部', thyroid: '甲状腺', breast: '乳腺', liver: '肝脏', kidney: '肾囊肿', cross_organ: '通用/增长规则' }
const colorBadges: Record<string, { label: string; short: string }> = {
  red: { label: '🔴 红色 · 尽快线下评估', short: '🔴 红色' },
  yellow: { label: '🟡 黄色 · 缩短间隔复查', short: '🟡 黄色' },
  blue: { label: '🔵 蓝色 · 常规年度随访', short: '🔵 蓝色' },
  green: { label: '🟢 绿色 · 阴性/明确良性', short: '🟢 绿色' },
  unclassified: { label: '⚪ 待人工核实', short: '⚪ 待核' },
}
const lifecycle: Record<string, string> = { draft: '审核草案', blocked: '待核原文 / 条件', excluded: '已撤回 / 范围外' }
const verification: Record<string, string> = { clause_verified: '权威条款已核查', partial: '部分核查', local_only: '仅内部附件依据', design_basis: '工程设计依据', metadata_verified: '仅版本 / 题录已核查', access_blocked: '全文获取受限' }
const kinds: Record<string, string> = { medical: '医学指南条款', quality: '数据核对', workflow: '流程设计', excluded: '排除条目' }
const fieldNames: Record<string, string> = {
  organ: '器官', 'context.selected_guideline': '选用指南', 'context.discovery': '发现方式', 'context.age_years': '年龄（岁）',
  'context.known_primary_cancer': '已知原发肿瘤', 'context.immunocompromised': '免疫抑制', 'context.modality': '检查方式',
  'context.nodule_count': '结节数量', 'measurement.unit': '测量单位', 'measurement.rounding_verified': '已核对取整口径',
  'finding.density': '病灶密度', 'measurement.mean_mm_rounded': '取整后的平均径（mm）', 'context.clinical_risk': '临床风险背景',
  'measurement.solid_component_mm_rounded': '取整后的实性成分直径（mm）', 'context.screen_round': '筛查轮次',
  'measurement.mean_mm': '平均径（mm）', 'measurement.solid_component_mm': '实性成分直径（mm）',
  'finding.is_new_confirmed': '已确认新发病灶', 'context.low_risk_ggo_confirmed_by_clinician': '医生已确认低风险GGO背景',
  'measurement.consensus_measurement_basis_confirmed': '已确认共识测量口径', 'measurement.consensus_diameter_mm': '共识口径直径（mm）',
  'measurement.ctr': '实性成分占比（CTR）', 'comparison.same_lesion_confirmed': '已确认同一病灶',
  'comparison.measurements_comparable': '前后测量可比', 'comparison.solid_component_delta_mm': '实性成分直径变化（mm）',
  'comparison.volume_measured': '体积为实测值', 'comparison.vdt_days': '实测体积倍增时间（天）',
  'comparison.new_solid_nodule_confirmed': '已确认新发实性结节', 'context.active_surveillance_ggo_confirmed_by_clinician': '医生已确认进入GGO主动监测路径',
  'comparison.continuous_stability_confirmed_years': '已确认连续稳定年数', 'comparison.within_12_calendar_months': '比较在12个日历月内',
  'comparison.mean_diameter_delta_mm': '平均径变化（mm）', 'classification.system': '报告分类体系',
  'classification.version': '报告分类版本', 'classification.from_report_confirmed': '已核对分类来自原报告',
  'classification.category': '原报告分类', 'measurement.max_mm': '最大径（mm）', 'context.thyroid_exception_confirmed': '已核对甲状腺特殊情形',
  'comparison.solid_volume_measured': '实性区域体积为实测值', 'comparison.solid_volume_growth_percent': '实性区域体积变化（%）',
  'finding.report_explicit_simple_cyst': '报告明确为单纯囊肿', 'context.symptoms_status': '症状核对状态', 'finding.report_complex_features_confirmed': '已核对报告复杂特征',
}
const values: Record<string, string> = { lung: '肺', thyroid: '甲状腺', breast: '乳腺', liver: '肝', incidental: '偶发发现', screening: '筛查', solid: '实性', pure_ggo: '纯磨玻璃', part_solid: '部分实性', low: '低危', high: '高危', baseline: '基线筛查', annual: '年度筛查', absent_confirmed: '已核对无症状', present_confirmed: '已核对有症状' }
const parameterNames: Record<string, string> = { routine_followup: '常规随访', optional_first_ct_months: '可选首次CT（月）', first_ct_months: '首次CT时间范围（月）', optional_later_ct_months_from_index: '可选后续CT（距基线月数）', later_ct_months_from_index: '后续CT（距基线月数）', consider_options: '供医生考虑的选项', automatic_choice: '自动选择方案', selected_cases_exception: '保留选定病例例外', confirm_persistence_ct_months: '确认持续存在的CT时间（月）', if_persistent_then_interval_months: '持续存在后的间隔（月）', horizon_years_from_index: '观察期限（距基线年数）', specialist_review: '需专科审核', proposed_ldct_interval_months: 'LDCT候选间隔（月）', needs_individual_factors: '需个体化核对', automatic_stop: '自动停止随访', attachment_thresholds_mm: '附件候选阈值（mm）', candidate_max_diameter_threshold_mm: '候选最大径阈值（mm）', operator: '边界运算符', unverified_exception_list: '待核查的特殊情形', short_interval_months: '短期监测（月）', continued_surveillance_months: '继续监测（月）', automatic_schedule: '自动排期', automatic_reclassification: '自动重分级', size_alone_not_schedule_trigger: '不单凭大小安排随访', attachment_diameter_threshold_mm: '附件直径阈值（mm）' }

function readable(value: unknown): string {
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (value === null) return '未设置'
  if (Array.isArray(value)) return value.map(readable).join('、')
  if (typeof value === 'object') return Object.entries(value).map(([key, v]) => `${parameterNames[key] || key}：${readable(v)}`).join('；')
  return values[String(value)] || String(value)
}

function Conditions({ condition }: { condition: RuleCondition }) {
  if (condition.kind === 'test') {
    return (
      <li className="condition-leaf">
        <span>{fieldNames[condition.field] || condition.field}</span>
        <strong>
          {{ eq: '为', in: '属于', lt: '<', lte: '≤', gt: '>', gte: '≥' }[condition.op]} {readable(condition.value)}
        </strong>
      </li>
    )
  }
  return (
    <li className="condition-group">
      <span>{condition.kind === 'all' ? '同时满足以下条件' : '满足其中任一条件'}</span>
      <ul>
        {condition.conditions.map((c, i) => (
          <Conditions key={i} condition={c} />
        ))}
      </ul>
    </li>
  )
}

function mapOrganToStudyOrgan(organ: string): 'all' | 'lung' | 'thyroid' | 'breast' | 'liver' | 'kidney' | 'general' {
  if (organ === 'lung' || organ === 'thyroid' || organ === 'breast' || organ === 'liver' || organ === 'kidney') return organ
  if (organ === 'cross_organ') return 'general'
  return 'all'
}

function RuleDetail({
  rule,
  catalog,
  isLearned,
  isInInquiry,
  studyingBusy,
  studyingRuleId,
  onStudyRule,
}: {
  rule: MedicalRule
  catalog: RuleCatalog
  isLearned: boolean
  isInInquiry: boolean
  studyingBusy: boolean
  studyingRuleId: string | null
  onStudyRule: (ruleId: string) => void
}) {
  const clinicalRefs = rule.source_refs.filter(ref => {
    const src = catalog.sources.find(s => s.id === ref.source_id)
    return src && (src.source_type === 'primary_web' || src.source_type === 'primary_reprint')
  })
  const internalRefs = rule.source_refs.filter(ref => !clinicalRefs.includes(ref))
  const auditQuestions = rule.review_question_ids
    .map(id => catalog.review_questions.find(item => item.id === id))
    .filter((q): q is NonNullable<typeof q> => Boolean(q))

  return (
    <article className="panel rule-detail" aria-label={`规则详情 ${rule.id}`}>
      <div className="rule-detail-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span className="rule-id">{rule.id}</span>
          {rule.color_level && colorBadges[rule.color_level] && (
            <span className={`color-pill color-pill-${rule.color_level}`}>{colorBadges[rule.color_level].label}</span>
          )}
          <span className="badge amber">L4 只读</span>
          {isLearned && <span className="rule-state draft">已消化进 L3</span>}
          {!isLearned && isInInquiry && <span className="rule-state blocked">已有待确认反问</span>}
        </div>
        <button
          type="button"
          className="button secondary"
          disabled={studyingBusy}
          onClick={() => onStudyRule(rule.id)}
        >
          {studyingRuleId === rule.id ? <LoaderCircle size={14} className="spin" /> : <Brain size={14} />}
          {studyingRuleId === rule.id ? '影小护正在研读…' : '单独研读此条'}
        </button>
      </div>
      <h2>{rule.title}</h2>
      <p className="rule-scenario">{rule.scenario}</p>
      <div className="rule-boundary">
        <ShieldCheck size={18} />
        <span>本条属于 L4 权威医学原始规则资料（Agent 绝对不可修改或启用），仅作为影小护自学习 L3 科普知识的源资料。</span>
      </div>

      <h3>规则条款说明</h3>
      <p className="rule-handling">{rule.draft_handling}</p>

      <h3>适用条件</h3>
      {rule.condition ? (
        <ul className="condition-root">
          <Conditions condition={rule.condition} />
        </ul>
      ) : (
        <p className="rule-placeholder">该条目为流程约束或待补充结构化条件项。</p>
      )}

      {Object.keys(rule.parameters).length > 0 && (
        <>
          <h3>核心参数</h3>
          <dl className="rule-parameters">
            {Object.entries(rule.parameters).map(([key, value]) => (
              <div key={key}>
                <dt>{parameterNames[key] || key}</dt>
                <dd>{readable(value)}</dd>
              </div>
            ))}
          </dl>
        </>
      )}

      <h3>权威医学指南依据</h3>
      {clinicalRefs.length > 0 ? (
        <div className="rule-sources">
          {clinicalRefs.map((ref, i) => {
            const source = catalog.sources.find(s => s.id === ref.source_id)
            return (
              <div className="rule-source" key={`${ref.source_id}-${i}`}>
                <div className="rule-source-top">
                  <FileCheck2 size={17} />
                  <strong>{source?.title || ref.source_id}</strong>
                </div>
                <p className="source-locator">
                  {ref.source_id} · {ref.locator}
                </p>
                {source && (
                  <>
                    <span className="source-status">{verification[source.verification] || source.verification}</span>
                    <p>{source.coverage}</p>
                    {source.limitations && <p className="source-limit">适用限制：{source.limitations}</p>}
                    {source.url && /^https?:\/\//.test(source.url) && (
                      <a className="source-link" href={source.url} target="_blank" rel="noreferrer">
                        查看指南来源 <ExternalLink size={13} />
                      </a>
                    )}
                  </>
                )}
              </div>
            )
          })}
        </div>
      ) : (
        <p className="rule-placeholder">本条为内部工程/流程设计条款，不对应外部公开发表指南。</p>
      )}

      {(internalRefs.length > 0 || auditQuestions.length > 0) && (
        <details className="l4-audit-appendix">
          <summary>
            研发与规则包原始审计附录（含 {internalRefs.length} 项内部整理附件、{auditQuestions.length} 项规则包历史议题，默认折叠）
          </summary>
          <div className="l4-audit-appendix-body">
            {internalRefs.length > 0 && (
              <>
                <h4>内部整理与过程文档溯源</h4>
                <div className="rule-sources">
                  {internalRefs.map((ref, i) => {
                    const source = catalog.sources.find(s => s.id === ref.source_id)
                    return (
                      <div className="rule-source" key={`${ref.source_id}-${i}`}>
                        <div className="rule-source-top">
                          <FileCheck2 size={15} />
                          <strong>{source?.title || ref.source_id}</strong>
                        </div>
                        <p className="source-locator">
                          {ref.source_id} · {ref.locator}
                        </p>
                        {source?.limitations && <p className="source-limit">{source.limitations}</p>}
                      </div>
                    )
                  })}
                </div>
              </>
            )}
            {auditQuestions.length > 0 && (
              <>
                <h4>规则包历史核查议题（仅供研发审计，非实时护士待办）</h4>
                <div className="rule-questions">
                  {auditQuestions.map(q => (
                    <details key={q.id}>
                      <summary>
                        <span>{q.id}</span>
                        <strong>{q.topic}</strong>
                        <span className="question-priority">
                          {q.priority} · {{ pending: '待核查', source_resolved: '原文已核', partially_resolved: '部分确认', workflow_confirmed: '流程已确认' }[q.status]}
                        </span>
                      </summary>
                      <p>
                        <b>原始议题：</b>
                        {q.teacher_question}
                      </p>
                      <p>
                        <b>当前处理：</b>
                        {q.proposed_handling}
                      </p>
                      {q.decision && (
                        <p>
                          <b>已记录结论：</b>
                          {q.decision}
                        </p>
                      )}
                    </details>
                  ))}
                </div>
              </>
            )}
          </div>
        </details>
      )}

      <div className="rule-detail-footer">L4 规则资料库绝对只读，不提供直接启用或修改操作。</div>
    </article>
  )
}

export function RuleLibrary({ onGoToTickets }: { onGoToTickets?: () => void }) {
  const [catalog, setCatalog] = useState<RuleCatalog | null>(null)
  const [summary, setSummary] = useState<L4StudySummary | null>(null)
  const [error, setError] = useState('')
  const [studyNotice, setStudyNotice] = useState('')
  const [studyHasTickets, setStudyHasTickets] = useState(false)
  const [studyingRuleId, setStudyingRuleId] = useState<string | null>(null)
  const [batchStudying, setBatchStudying] = useState(false)
  const [batchSize, setBatchSize] = useState(4)
  const [loading, setLoading] = useState(true)
  const [query, setQuery] = useState('')
  const [organ, setOrgan] = useState('all')
  const [status, setStatus] = useState('all')
  const [activeId, setActiveId] = useState('')
  const [mobileDetail, setMobileDetail] = useState(false)

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    Promise.all([api.ruleCatalog(), api.l4StudySummary().catch(() => null)])
      .then(([cat, sum]) => {
        setCatalog(cat)
        setSummary(sum)
      })
      .catch(e => setError(e instanceof Error ? e.message : '规则资料读取失败'))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const handleBatchStudy = async () => {
    if (batchStudying || studyingRuleId !== null) return
    setBatchStudying(true)
    setStudyNotice('')
    setStudyHasTickets(false)
    try {
      const res = await api.triggerL4Study({ organ: mapOrganToStudyOrgan(organ), max_inquiries: batchSize })
      setStudyNotice(res.notice)
      setStudyHasTickets(res.tickets.length > 0)
      const fresh = await api.l4StudySummary().catch(() => null)
      if (fresh) setSummary(fresh)
    } catch (e) {
      setStudyNotice(e instanceof Error ? e.message : '批量研读失败')
    } finally {
      setBatchStudying(false)
    }
  }

  const handleStudyRule = async (ruleId: string) => {
    if (batchStudying || studyingRuleId !== null) return
    setStudyingRuleId(ruleId)
    setStudyNotice('')
    setStudyHasTickets(false)
    try {
      const res = await api.triggerL4Study({ rule_id: ruleId, max_inquiries: 1 })
      setStudyNotice(res.notice)
      setStudyHasTickets(res.tickets.length > 0)
      const fresh = await api.l4StudySummary().catch(() => null)
      if (fresh) setSummary(fresh)
    } catch (e) {
      setStudyNotice(e instanceof Error ? e.message : '发起研读失败')
    } finally {
      setStudyingRuleId(null)
    }
  }

  if (loading) {
    return (
      <div className="loading-panel" role="status">
        <LoaderCircle className="spin" />
        <p>正在读取 L4 医学规则资料…</p>
      </div>
    )
  }
  if (!catalog || error) {
    return (
      <section className="panel workflow-error" role="alert">
        <BookOpen size={30} />
        <h2>暂时无法读取规则资料</h2>
        <p>{error}</p>
        <button className="button secondary" onClick={load}>
          重新读取规则
        </button>
      </section>
    )
  }

  const learnedSet = new Set(summary?.learned_rule_ids || [])
  const pendingSet = new Set(summary?.pending_rule_ids || [])
  const filtered = catalog.rules.filter(
    r =>
      (organ === 'all' || r.organ === organ) &&
      (status === 'all' || r.lifecycle === status) &&
      `${r.id} ${r.title} ${r.scenario} ${r.draft_handling} ${r.review_question_ids.join(' ')}`
        .toLowerCase()
        .includes(query.toLowerCase())
  )
  const selected = filtered.find(r => r.id === activeId) || filtered[0]

  return (
    <section className="rule-workspace">
      <div className="rule-overview">
        <div>
          <h2>L4 医学规则资料库（只读）</h2>
          <p>
            来自权威临床指南的原始规则资料（Agent 严禁修改）。可直接在此批量启动影小护研读：清晰条款自主沉淀至 L3，真正存在原文受限或指南分歧的条款才会向护士发起精准反问。
          </p>
        </div>
        <div className="rule-overview-count">
          <strong>{catalog.rules.length}</strong>
          <span>L4 规则条目</span>
        </div>
      </div>

      <section className="panel l4-study-bar" aria-label="从 L4 直接批量发起研读">
        <div className="l4-study-meta">
          <div className="l4-study-title">
            <Brain size={18} />
            <strong>一键批量研读 L4 → 自主进化 L3</strong>
            {summary && (
              <span className="rule-state draft">
                已消化 {summary.learned_rule_count} / {summary.total_l4_rules} 条 · L3 现有 {summary.l3_approved_count} 张卡片
              </span>
            )}
          </div>
          <p>
            当前范围：<strong>{organs[organ] || '全部条目'}</strong>。无需逐条点击，可直接按批研读未学条款（清晰条款直入 L3，疑点条款进入「AI 待确认」）。
          </p>
        </div>
        <div className="l4-study-controls">
          <select
            aria-label="选择批量研读条数"
            value={batchSize}
            onChange={e => setBatchSize(Number(e.target.value))}
            disabled={batchStudying || studyingRuleId !== null}
          >
            <option value={1}>单条精读（1 条）</option>
            <option value={4}>批量研读（4 条 · 并发）</option>
            <option value={6}>批量研读（6 条 · 并发）</option>
            <option value={8}>批量研读（8 条 · 并发）</option>
          </select>
          <button
            type="button"
            className="button primary"
            disabled={batchStudying || studyingRuleId !== null}
            onClick={() => void handleBatchStudy()}
          >
            {batchStudying ? <LoaderCircle size={15} className="spin" /> : <Sparkles size={15} />}
            {batchStudying ? `影小护正在研读 ${batchSize} 条 L4…` : `立即批量研读 ${batchSize} 条 L4`}
          </button>
        </div>
      </section>

      {studyNotice && (
        <div className="workflow-success" role="status" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Brain size={16} />
            <span>{studyNotice}</span>
          </span>
          {studyHasTickets && onGoToTickets && (
            <button type="button" className="button secondary" onClick={onGoToTickets}>
              前往「AI 待确认」处理反问
            </button>
          )}
        </div>
      )}

      <div className="panel rule-filter-panel">
        <div className="rule-organ-tabs" aria-label="按器官筛选规则">
          {Object.entries(organs).map(([id, label]) => (
            <button
              key={id}
              className={organ === id ? 'selected' : ''}
              aria-pressed={organ === id}
              onClick={() => {
                setOrgan(id)
                setMobileDetail(false)
              }}
            >
              {label}
              <span>{id === 'all' ? catalog.rules.length : catalog.rules.filter(r => r.organ === id).length}</span>
            </button>
          ))}
        </div>
        <div className="rule-search-row">
          <label className="search-field">
            <Search size={17} />
            <input
              aria-label="搜索规则"
              value={query}
              onChange={e => {
                setQuery(e.target.value)
                setMobileDetail(false)
              }}
              placeholder="搜索规则编号、指南条款或关键词，例如 L01、T03、磨玻璃"
            />
          </label>
          <label className="select-wrapper">
            <select
              aria-label="筛选规则生命周期"
              value={status}
              onChange={e => {
                setStatus(e.target.value)
                setMobileDetail(false)
              }}
            >
              <option value="all">全部状态</option>
              {Object.entries(lifecycle).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      <div className={`rules-layout ${mobileDetail ? 'show-rule-detail' : ''}`}>
        <section className="rule-list" aria-label="规则条目列表">
          <div className="rule-list-caption">
            <span>显示 {filtered.length} 条</span>
            <span>L4 绝对只读</span>
          </div>
          {filtered.length ? (
            filtered.map(r => (
              <button
                className={`rule-card ${selected?.id === r.id ? 'selected' : ''}`}
                key={r.id}
                onClick={() => {
                  setActiveId(r.id)
                  setMobileDetail(true)
                }}
                aria-pressed={selected?.id === r.id}
              >
                <div className="rule-card-meta">
                  <span className="rule-id">{r.id}</span>
                  {r.color_level && colorBadges[r.color_level] && (
                    <span className={`color-pill-mini color-pill-${r.color_level}`}>{colorBadges[r.color_level].short}</span>
                  )}
                  <span>{r.followup_interval || kinds[r.kind]}</span>
                  <ChevronRight size={16} />
                </div>
                <h3>{r.title}</h3>
                <p>{r.scenario}</p>
                <div className="rule-card-tags">
                  <span className={`rule-state ${r.lifecycle}`}>{lifecycle[r.lifecycle]}</span>
                  {learnedSet.has(r.id) ? (
                    <span className="rule-state draft">已入 L3</span>
                  ) : pendingSet.has(r.id) ? (
                    <span className="rule-state blocked">待确认反问</span>
                  ) : (
                    <span>{verification[r.source_verification]}</span>
                  )}
                </div>
              </button>
            ))
          ) : (
            <div className="panel empty-state">
              <Search size={28} />
              <h3>没有符合条件的条目</h3>
              <p>试试其他器官、状态或关键词。</p>
            </div>
          )}
        </section>
        <div className="rule-detail-wrap">
          {mobileDetail && (
            <button className="text-button back-to-rules" onClick={() => setMobileDetail(false)}>
              ← 返回规则列表
            </button>
          )}
          {selected && (
            <RuleDetail
              rule={selected}
              catalog={catalog}
              isLearned={learnedSet.has(selected.id)}
              isInInquiry={pendingSet.has(selected.id)}
              studyingBusy={batchStudying || studyingRuleId !== null}
              studyingRuleId={studyingRuleId}
              onStudyRule={id => void handleStudyRule(id)}
            />
          )}
        </div>
      </div>
      <p className="catalog-version">
        <Info size={12} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 4 }} />
        L4 规则包 {catalog.package_version} · 整理日期 {catalog.generated_on} · 仅一份规则 JSON 资料（只读）
      </p>
    </section>
  )
}
