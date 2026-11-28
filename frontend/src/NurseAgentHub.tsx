import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import {
  BookOpen,
  Brain,
  Building2,
  Check,
  CheckCircle2,
  Database,
  Edit3,
  FileText,
  GitBranch,
  Inbox,
  LoaderCircle,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Stethoscope,
  XCircle,
} from 'lucide-react'
import { api } from './api'
import { KNOWLEDGE_ORGAN_OPTIONS, ORGAN_LABELS } from './organs'
import type { ClarificationTicket, KnowledgeEntry, L4StudySummary, MemoryLink } from './types'

const ticketTypeLabels: Record<ClarificationTicket['ticket_type'], string> = {
  l4_study_inquiry: 'L4 研读反问',
  knowledge_gap: '本院流程/知识盲区',
  rule_boundary: '临床规则边界',
  patient_claim: '患者新线索',
  user_requested: '用户主动求助',
  ocr_ambiguity: 'OCR 置信度疑点',
}

const organLabels: Record<string, string> = ORGAN_LABELS

type KnowledgeSourceGroup = 'self_study' | 'hospital_sop' | 'patient_case'

const KNOWLEDGE_SOURCE_GROUPS: {
  id: KnowledgeSourceGroup
  title: string
  shortLabel: string
  desc: string
  tone: string
}[] = [
  {
    id: 'self_study',
    title: '自主学习',
    shortLabel: '自主学习',
    desc: 'Agent 研读 L4 医学规则库自主提炼（或经医护共创核准）的医学知识卡片。',
    tone: 'teal',
  },
  {
    id: 'hospital_sop',
    title: '本院流程',
    shortLabel: '本院流程',
    desc: '本院专属的挂号、取片、复查安排等院内随访流程规范（SOP）。',
    tone: 'amber',
  },
  {
    id: 'patient_case',
    title: '患者案例学习',
    shortLabel: '患者案例学习',
    desc: '患者上传检查报告或咨询真实病例盲区时触发自学习并脱敏沉淀的知识。',
    tone: 'purple',
  },
]

function getKnowledgeSourceGroup(entry: KnowledgeEntry): KnowledgeSourceGroup {
  if (entry.category === 'care_sop' || entry.source_type === 'hospital_sop_learned') {
    return 'hospital_sop'
  }
  if (entry.source_type === 'report_l4_self_learned' || entry.source_type === 'nurse_promoted') {
    return 'patient_case'
  }
  return 'self_study'
}

function getSourceBadgeMeta(entry: KnowledgeEntry): { label: string; cls: string } {
  switch (entry.source_type) {
    case 'report_l4_self_learned':
      return { label: '新报告触发自学（待抽检）', cls: 'src-report-ai' }
    case 'l4_ai_self_learned':
      return { label: 'L4 自主学习（待抽检）', cls: 'src-l4-ai' }
    case 'l4_nurse_endorsed':
      return { label: 'L4 自主学习 · 已背书', cls: 'src-endorsed' }
    case 'hospital_sop_learned':
      return {
        label: entry.source_ticket_id ? `本院流程自学习 #${entry.source_ticket_id}` : '本院流程自学习',
        cls: 'src-hospital',
      }
    case 'nurse_promoted':
      return {
        label: entry.source_ticket_id ? `患者案例工单 #${entry.source_ticket_id}` : '患者案例沉淀',
        cls: 'src-report-ai',
      }
    case 'l4_nurse_coauthored':
      return {
        label: entry.source_ticket_id ? `L4 争议共创 #${entry.source_ticket_id}` : 'L4 争议共创',
        cls: 'src-coauthor',
      }
    case 'seed_curated':
      return { label: '基础预置', cls: 'src-manual' }
    default:
      return { label: '护士录入', cls: 'src-manual' }
  }
}

const relationLabels: Record<string, string> = {
  report_triggers_learning: '新病例触发 AI 自学习',
  l4_self_learned: 'AI 自主研读直学 L3',
  l4_inspires: 'L4 疑点触发反问',
  extracted_from: '提炼自对话',
  escalates_to: '触发待确认工单',
  refers_to: '关联检查报告',
  promoted_to: '核准生成 L3 知识卡',
  linked_rule: '溯源 L4 医学规则',
  grounded_by: '回答引用依据',
}

type ProposedKnowledge = {
  should_promote?: boolean
  target_layer?: string
  why_escalated?: string
  suggested_title?: string
  suggested_category?: 'glossary' | 'care_sop' | 'learned_faq' | 'synonym'
  suggested_organ?: string
  suggested_content?: string
  reply_template?: string
  suggested_tags?: string[]
  suggested_patterns?: string[]
  suggested_boundaries?: string
  related_rule_ids?: string[]
  what_nurse_provides?: string
}

function readAgentReplyTemplate(ticket: ClarificationTicket | null, proposal: ProposedKnowledge | null): string {
  if (!ticket) return ''
  const fromCtx = typeof ticket.ai_context?.reply_template === 'string' ? ticket.ai_context.reply_template.trim() : ''
  if (fromCtx) return fromCtx
  const fromProposal = typeof proposal?.reply_template === 'string' ? proposal.reply_template.trim() : ''
  if (fromProposal) return fromProposal
  // 兼容旧工单：若历史工单尚无 Agent 生成的 reply_template，则按反问要点自动生成空白填空行
  const qs = Array.isArray(ticket.ai_context?.questions_for_nurse)
    ? (ticket.ai_context.questions_for_nurse as string[]).map(q => q.trim()).filter(Boolean)
    : []
  if (qs.length > 0) {
    const lines = qs.slice(0, 3).map((q, idx) => {
      const compact = q.replace(/[？?。！!]+$/, '').slice(0, 34)
      return `${idx + 1}. 关于「${compact}」的口径：`
    })
    lines.push(`${lines.length + 1}. 需补充提醒的边界：`)
    return lines.join('\n')
  }
  if (ticket.ticket_type === 'knowledge_gap') {
    return '1. 办理/操作流程：\n2. 所需材料或注意事项：'
  }
  return '1. 本院统一口径：\n2. 面向患者的补充提醒：'
}

function readProposedKnowledge(ticket: ClarificationTicket | null): ProposedKnowledge | null {
  if (!ticket) return null
  const raw = ticket.ai_context?.proposed_knowledge
  if (raw && typeof raw === 'object') {
    return raw as ProposedKnowledge
  }
  const cleanQ = (ticket.patient_original_text || '').trim().slice(0, 26)
  if (ticket.ticket_type === 'l4_study_inquiry' || ticket.ticket_type === 'knowledge_gap') {
    return {
      should_promote: true,
      target_layer: 'L3 本院医学知识库（核准后立即服务患者与子女端）',
      why_escalated: '当前 L3 知识库尚未收录该主题，等待护士确认后生成正式 L3 知识卡片。',
      suggested_title: cleanQ ? `关于「${cleanQ}」的说明` : '新增护理核准知识卡片',
      suggested_category: ticket.ticket_type === 'l4_study_inquiry' ? 'glossary' : 'care_sop',
      suggested_organ: (ticket.organ as ProposedKnowledge['suggested_organ']) || 'general',
      suggested_tags: [],
      suggested_boundaries: '经护理团队核准的通俗科普/随访说明，不代替医生临床诊断或复查排期。',
      what_nurse_provides: '请填写或修订面向患者的通俗严谨答复，提交后正式写入 L3 知识库。',
    }
  }
  return {
    should_promote: false,
    target_layer: '仅定向回复，不写入公共 L3 知识库',
    why_escalated: '需护理团队人工复核。',
    what_nurse_provides: '请填写核实答复。',
  }
}

export function NurseTicketInbox({
  onResolved,
  onOpenReport,
  initialTicketId,
}: {
  initialTicketId?: number | null
  onResolved: () => void
  onOpenReport: (reportId: number) => void
}) {
  const [tickets, setTickets] = useState<ClarificationTicket[]>([])
  const [summary, setSummary] = useState<L4StudySummary | null>(null)
  const [studyOrgan, setStudyOrgan] = useState<'all' | 'lung' | 'thyroid' | 'breast' | 'liver' | 'general'>('all')
  const [studyBatchSize, setStudyBatchSize] = useState<number>(4)
  const [studying, setStudying] = useState(false)
  const [statusFilter, setStatusFilter] = useState<'open' | 'resolved' | 'dismissed' | 'all'>(initialTicketId ? 'all' : 'open')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  // 回复与 L3 卡片表单状态
  const [answer, setAnswer] = useState('')
  const [promote, setPromote] = useState(true)
  const [kbTitle, setKbTitle] = useState('')
  const [kbCategory, setKbCategory] = useState<'glossary' | 'care_sop' | 'learned_faq' | 'synonym'>('glossary')
  const [kbOrgan, setKbOrgan] = useState<string>('general')
  const [kbTagsText, setKbTagsText] = useState('')
  const [kbBoundaries, setKbBoundaries] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [items, l4Sum] = await Promise.all([api.nurseTickets(statusFilter), api.l4StudySummary()])
      setTickets(items)
      setSummary(l4Sum)
      setSelectedId(prev =>
        initialTicketId && items.some(t => t.id === initialTicketId)
          ? initialTicketId
          : items.some(t => t.id === prev)
          ? prev
          : items[0]?.id ?? null
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取工单失败')
    } finally {
      setLoading(false)
    }
  }, [statusFilter, initialTicketId])

  useEffect(() => {
    void load()
  }, [load])

  const selected = tickets.find(t => t.id === selectedId) || null
  const proposal = readProposedKnowledge(selected)
  const agentReplyTemplate = readAgentReplyTemplate(selected, proposal)

  useEffect(() => {
    if (!selected) return
    const p = readProposedKnowledge(selected)
    const tpl = readAgentReplyTemplate(selected, p)
    // 预填 Agent 针对本条问题生成的【空白回复模板】，不替护士提前作答
    setAnswer(selected.nurse_answer || tpl)
    setPromote(Boolean(p?.should_promote))
    setKbTitle(
      p?.suggested_title ||
        (selected.patient_original_text ? `关于「${selected.patient_original_text.slice(0, 24)}」的说明` : '')
    )
    setKbCategory(p?.suggested_category || (selected.ticket_type === 'l4_study_inquiry' ? 'glossary' : 'care_sop'))
    setKbOrgan(p?.suggested_organ || selected.organ || 'general')
    setKbTagsText((p?.suggested_tags || []).join('，'))
    setKbBoundaries(p?.suggested_boundaries || '经护理团队脱敏审核沉淀的通用科普/流程说明，不代替医生临床诊断。')
  }, [selected?.id])

  const triggerL4Study = async (overrideCount?: number) => {
    if (studying) return
    const count = overrideCount ?? studyBatchSize
    setStudying(true)
    setError('')
    setNotice('')
    try {
      const res = await api.triggerL4Study({ organ: studyOrgan, max_inquiries: count })
      setNotice(res.notice)
      setStatusFilter('open')
      await load()
      if (res.tickets.length > 0) {
        setSelectedId(res.tickets[0].id)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'L4 规则研读失败，请确认后端已启动')
    } finally {
      setStudying(false)
    }
  }

  const handleSubmit = async (e: FormEvent, targetStatus: 'resolved' | 'dismissed' = 'resolved') => {
    e.preventDefault()
    if (!selected || submitting) return
    if (targetStatus === 'resolved' && answer.trim().length < 2) {
      setError('请填写或修订核实内容。')
      return
    }
    if (targetStatus === 'resolved' && agentReplyTemplate && answer.trim() === agentReplyTemplate.trim()) {
      setError('请在模板各栏目冒号后填写您的回复内容后再提交。')
      return
    }
    setSubmitting(true)
    setError('')
    setNotice('')
    try {
      const parsedTags = kbTagsText
        .split(/[,，、\s]+/)
        .map(s => s.trim())
        .filter(Boolean)
      const relatedRules = Array.isArray(selected.ai_context?.related_rule_ids)
        ? (selected.ai_context.related_rule_ids as string[])
        : proposal?.related_rule_ids || []
      const res = await api.resolveTicket(selected.id, {
        status: targetStatus,
        nurse_answer: answer.trim() || '护士已核查忽略。',
        promote_to_knowledge: targetStatus === 'resolved' && promote && selected.ticket_type !== 'patient_claim',
        knowledge_title: kbTitle.trim(),
        knowledge_category: kbCategory,
        knowledge_organ: kbOrgan,
        knowledge_tags: parsedTags,
        knowledge_boundaries: kbBoundaries.trim(),
        related_rule_ids: relatedRules,
      })
      setNotice(
        res.promoted_knowledge
          ? `已确认工单 #${selected.id}，成功生成 L3 医学知识卡片 #${res.promoted_knowledge.id}（患者与子女端即刻生效）！`
          : `工单 #${selected.id} 已处理完成。`
      )
      await load()
      onResolved()
    } catch (e) {
      setError(e instanceof Error ? e.message : '提交处理失败')
    } finally {
      setSubmitting(false)
    }
  }

  const nurseAskList: string[] = Array.isArray(selected?.ai_context?.questions_for_nurse)
    ? (selected.ai_context.questions_for_nurse as string[])
    : []
  const l4Thinking = typeof selected?.ai_context?.l4_thinking === 'string' ? selected.ai_context.l4_thinking : ''
  const relatedRuleIds: string[] = Array.isArray(selected?.ai_context?.related_rule_ids)
    ? (selected.ai_context.related_rule_ids as string[])
    : proposal?.related_rule_ids || []

  return (
    <div className="nurse-hub">
      <div className="workflow-intro">
        <div>
          <span className="workflow-eyebrow">
            <Inbox size={16} /> L4 → L3 医学知识自学习 · 护士确认台
          </span>
          <h2>影小护研读 L4 医学规则并反问护士，核准后长出 L3 知识卡。</h2>
          <p>
            Agent 严禁修改 L4 规则库，但会主动研读 L4 指南与待审争议、带着思考向您反问；经您回复确认后生成可溯源的 L3 医学知识卡片（同时承接匿名的本院私有流程求证，绝不暴露患者私聊）。
          </p>
        </div>
        <button className="button secondary" type="button" onClick={() => void load()} disabled={loading}>
          <RefreshCw size={15} className={loading ? 'spin' : ''} /> 刷新队列
        </button>
      </div>

      <section className="panel l4-study-bar" aria-label="L4 医学规则自学习控制台">
        <div className="l4-study-meta">
          <div className="l4-study-title">
            <Brain size={18} />
            <strong>L4 → L3 医学知识自学习引擎</strong>
            {summary && (
              <span className="rule-state draft">
                已消化 {summary.learned_rule_count} / {summary.total_l4_rules} 条 L4 规则 · 当前 L3 卡片 {summary.l3_approved_count} 张
              </span>
            )}
          </div>
          <p>
            选择器官与条数后发起研读：<strong>清晰无歧义的 L4 条款由 AI 自主直接沉淀至 L3（绝不为了反问而反问）</strong>；仅存在待核原文或指南分歧的条款才会向您发起精准反问。
          </p>
        </div>
        <div className="l4-study-controls">
          <select
            aria-label="选择 L4 研读器官"
            value={studyOrgan}
            onChange={e => setStudyOrgan(e.target.value as typeof studyOrgan)}
            disabled={studying}
          >
            <option value="all">智能轮选未学 L4 规则</option>
            <option value="lung">肺部规则（Fleischner / 2026 共识）</option>
            <option value="thyroid">甲状腺规则（C-TIRADS / 穿刺）</option>
            <option value="breast">乳腺规则（BI-RADS v2025）</option>
            <option value="liver">肝脏规则（ACG 肝病变 / 囊肿）</option>
            <option value="general">跨器官 / 流程规范</option>
          </select>
          <select
            aria-label="选择每次研读条数"
            value={studyBatchSize}
            onChange={e => setStudyBatchSize(Number(e.target.value))}
            disabled={studying}
          >
            <option value={1}>单条精读（1 条）</option>
            <option value={4}>批量研读（4 条 · 并发）</option>
            <option value={6}>批量研读（6 条 · 并发）</option>
            <option value={8}>批量研读（8 条 · 并发）</option>
          </select>
          <button type="button" className="button primary" disabled={studying} onClick={() => void triggerL4Study()}>
            {studying ? <LoaderCircle size={15} className="spin" /> : <Sparkles size={15} />}
            {studying ? `影小护正在研读 ${studyBatchSize} 条 L4…` : `让影小护研读 ${studyBatchSize} 条 L4`}
          </button>
        </div>
      </section>

      {notice && (
        <div className="workflow-success" role="status">
          <Check size={17} /> <span>{notice}</span>
        </div>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      <div className="rule-organ-tabs" style={{ marginBottom: 16 }}>
        {(
          [
            ['open', '待确认'],
            ['resolved', '已核准生成'],
            ['dismissed', '已忽略'],
            ['all', '全部记录'],
          ] as const
        ).map(([val, label]) => (
          <button key={val} type="button" className={statusFilter === val ? 'selected' : ''} onClick={() => setStatusFilter(val)}>
            {label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="panel" style={{ padding: 28, textAlign: 'center' }}>
          <LoaderCircle size={22} className="spin" /> 正在加载待确认反问…
        </div>
      ) : tickets.length === 0 ? (
        <div className="panel" style={{ padding: 36, textAlign: 'center', color: '#587166' }}>
          <Sparkles size={28} style={{ margin: '0 auto 10px', color: '#159b95' }} />
          <p style={{ marginBottom: 14 }}>
            {statusFilter === 'open'
              ? '当前没有待处理的反问工单。您可以点击上方「让影小护研读 L4 并反问」，启动首批医学知识自学习！'
              : '当前筛选下暂无记录。'}
          </p>
          {statusFilter === 'open' && (
            <button type="button" className="button primary" disabled={studying} onClick={() => void triggerL4Study()}>
              {studying ? <LoaderCircle size={15} className="spin" /> : <Brain size={15} />} 立即让影小护研读 L4 规则
            </button>
          )}
        </div>
      ) : (
        <div className="hub-split">
          <div className="hub-list">
            {tickets.map(t => (
              <button
                type="button"
                key={t.id}
                className={`rule-card ${selected?.id === t.id ? 'selected' : ''}`}
                onClick={() => setSelectedId(t.id)}
              >
                <div className="rule-card-meta">
                  <span className="rule-id">#{t.id}</span>
                  <span>{ticketTypeLabels[t.ticket_type]}</span>
                  {t.ai_context?.trigger_source === 'patient_report' && (
                    <span className="ticket-case-pill">新病例触发</span>
                  )}
                  {t.priority === 'high' && <span className="ticket-prio-high">高优先</span>}
                </div>
                <h3>{t.patient_original_text || t.question_for_nurse}</h3>
                <p>
                  {t.ticket_type === 'l4_study_inquiry'
                    ? 'L4 医学规则研读'
                    : t.anonymized
                    ? '匿名本院流程咨询'
                    : `${t.patient_name || `患者#${t.patient_id}`}`}{' '}
                  · {organLabels[t.organ] || t.organ}
                </p>
                <div className="rule-card-tags">
                  <span className={`rule-state ${t.status === 'open' ? 'blocked' : t.status === 'resolved' ? 'draft' : 'excluded'}`}>
                    {t.status === 'open' ? '待确认' : t.status === 'resolved' ? '已核准' : '已忽略'}
                  </span>
                  {t.promoted_knowledge_id && <span className="rule-state draft">已生成 L3 #{t.promoted_knowledge_id}</span>}
                </div>
              </button>
            ))}
          </div>

          {selected && (
            <section className="panel hub-detail">
              <div className="rule-detail-header">
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  <span className="rule-id">#{selected.id}</span>
                  <span className="ticket-type-pill">{ticketTypeLabels[selected.ticket_type]}</span>
                  <span>{organLabels[selected.organ] || selected.organ}</span>
                  {relatedRuleIds.map(rid => (
                    <span className="rule-state draft" key={rid}>
                      {rid}
                    </span>
                  ))}
                  {selected.priority === 'high' && <span className="ticket-prio-high">高优先</span>}
                </div>
                <span className="muted">{new Date(selected.created_at).toLocaleString('zh-CN')}</span>
              </div>

              {selected.ticket_type === 'l4_study_inquiry' ? (
                <div className="ticket-context-box" style={{ marginTop: 10 }}>
                  <strong>AI 思考</strong>
                  <p>{l4Thinking || proposal?.why_escalated}</p>
                  <strong>想请您确认</strong>
                  {nurseAskList.length > 0 ? (
                    <ol className="l4-question-list">
                      {nurseAskList.map((q, idx) => (
                        <li key={idx}>{q}</li>
                      ))}
                    </ol>
                  ) : (
                    <blockquote>{selected.question_for_nurse}</blockquote>
                  )}
                </div>
              ) : (
                <div className="ticket-context-box" style={{ marginTop: 10 }}>
                  <strong>待确认问题（隐私已脱敏）</strong>
                  <p>{selected.question_for_nurse}</p>
                  {selected.patient_original_text && <blockquote>{selected.patient_original_text}</blockquote>}
                  {selected.report_id && !selected.anonymized && (
                    <button type="button" className="text-button" onClick={() => onOpenReport(selected.report_id!)}>
                      <FileText size={14} /> 查看关联报告
                    </button>
                  )}
                </div>
              )}

              {selected.status === 'open' ? (
                <form className="ticket-resolve-form" onSubmit={e => void handleSubmit(e, 'resolved')}>
                  <div className="ticket-reply-field">
                    <div className="ticket-reply-head">
                      <label htmlFor={`ticket-reply-${selected.id}`} className="ticket-reply-title">
                        {selected.ticket_type === 'l4_study_inquiry'
                          ? '护士回复（已由影小护生成所需回复模板，请按项填写）'
                          : '护士回复（已生成所需回复模板，提交后同步患者）'}
                      </label>
                      <div className="ticket-reply-tools">
                        <button
                          type="button"
                          className="ticket-template-btn"
                          onClick={() => setAnswer(agentReplyTemplate)}
                        >
                          恢复 Agent 模板
                        </button>
                        <button type="button" className="ticket-template-btn muted-btn" onClick={() => setAnswer('')}>
                          清空
                        </button>
                      </div>
                    </div>
                    <textarea
                      id={`ticket-reply-${selected.id}`}
                      className="ticket-reply-textarea"
                      rows={9}
                      required
                      minLength={2}
                      maxLength={2000}
                      value={answer}
                      onChange={e => setAnswer(e.target.value)}
                      placeholder="请直接按上方问题填写本院统一口径与提醒…"
                    />
                  </div>

                  <label className="synthetic-consent" style={{ marginTop: 6 }}>
                    <input type="checkbox" checked={promote} onChange={e => setPromote(e.target.checked)} />
                    <span>
                      <strong>同时录入 L3 知识卡片</strong>（需要沉淀进 L3 时勾选）
                    </span>
                  </label>

                  {promote && (
                    <div className="promote-box">
                      <div className="form-grid">
                        <label className="form-span-2">
                          L3 卡片标题
                          <input value={kbTitle} onChange={e => setKbTitle(e.target.value)} maxLength={160} required />
                        </label>
                        <label>
                          分类
                          <select
                            value={kbCategory}
                            onChange={e => setKbCategory(e.target.value as 'glossary' | 'care_sop' | 'learned_faq' | 'synonym')}
                          >
                            <option value="glossary">医学术语科普</option>
                            <option value="care_sop">本院随访规范</option>
                            <option value="learned_faq">自学习问答</option>
                            <option value="synonym">院内同义词</option>
                          </select>
                        </label>
                        <label>
                          部位
                          <select value={kbOrgan} onChange={e => setKbOrgan(e.target.value)}>
                            {KNOWLEDGE_ORGAN_OPTIONS.map(opt => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </label>
                      </div>
                      <details className="l4-audit-appendix" style={{ marginTop: 10 }}>
                        <summary>可选设置：检索关键词与安全边界</summary>
                        <div className="form-grid" style={{ marginTop: 10 }}>
                          <label className="form-span-2">
                            检索关键词（逗号分隔）
                            <input
                              value={kbTagsText}
                              onChange={e => setKbTagsText(e.target.value)}
                              maxLength={200}
                              placeholder="例如 磨玻璃结节，GGO"
                            />
                          </label>
                          <label className="form-span-2">
                            安全边界说明
                            <input value={kbBoundaries} onChange={e => setKbBoundaries(e.target.value)} maxLength={400} />
                          </label>
                        </div>
                      </details>
                    </div>
                  )}

                  <div className="ticket-actions">
                    <button
                      type="button"
                      className="button secondary"
                      disabled={submitting}
                      onClick={e => void handleSubmit(e, 'dismissed')}
                    >
                      <XCircle size={15} /> 暂不采纳
                    </button>
                    <button type="submit" className="button primary" disabled={submitting || answer.trim().length < 2}>
                      {submitting ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}
                      {promote ? '确认并录入 L3' : '确认回复'}
                    </button>
                  </div>
                </form>
              ) : (
                <div className="ticket-resolved-box">
                  <strong>
                    <CheckCircle2 size={15} /> 已由 {selected.resolved_by_name || '护士'} 核准处理
                  </strong>
                  <p>{selected.nurse_answer}</p>
                  {selected.promoted_knowledge_id && (
                    <span className="rule-state draft">
                      <Sparkles size={12} /> 已正式生成 L3 医学知识卡片 #{selected.promoted_knowledge_id}
                    </span>
                  )}
                </div>
              )}
            </section>
          )}
        </div>
      )}
    </div>
  )
}

export function NurseKnowledgeAndMemory({
  onGoToTickets,
  onOpenTicket: _onOpenTicket,
}: {
  onGoToTickets?: () => void
  onOpenTicket?: (id: number) => void
}) {
  const [tab, setTab] = useState<'knowledge' | 'graph'>('knowledge')
  const [sourceFilter, setSourceFilter] = useState<'all' | KnowledgeSourceGroup>('all')
  const [organFilter, setOrganFilter] = useState<string>('all')
  const [entries, setEntries] = useState<KnowledgeEntry[]>([])
  const [summary, setSummary] = useState<L4StudySummary | null>(null)
  const [links, setLinks] = useState<MemoryLink[]>([])
  const [loading, setLoading] = useState(true)
  const [studying, setStudying] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [showAdd, setShowAdd] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [editSaving, setEditSaving] = useState(false)
  const [editDraft, setEditDraft] = useState({
    title: '',
    category: 'glossary' as 'glossary' | 'care_sop' | 'learned_faq' | 'synonym',
    organ: 'general',
    content: '',
    boundaries: '',
    tags: '',
  })
  const [newKb, setNewKb] = useState({
    title: '',
    organ: 'general',
    category: 'glossary' as 'glossary' | 'care_sop' | 'learned_faq' | 'synonym',
    tags: '',
    content: '',
    boundaries: '经护理团队核准的科普/流程说明，不代替医生临床诊断。',
  })

  const loadAll = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [kb, graph, l4Sum] = await Promise.all([
        api.knowledgeEntries('all', 'all'),
        api.memoryGraph(),
        api.l4StudySummary(),
      ])
      setEntries(kb)
      setLinks(graph)
      setSummary(l4Sum)
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载 L3 知识治理库失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const startL4StudyFromEmpty = async () => {
    setStudying(true)
    setError('')
    try {
      const res = await api.triggerL4Study({ organ: 'all', max_inquiries: 4 })
      setNotice(res.notice)
      await loadAll()
      if (onGoToTickets && res.tickets.length > 0 && (!res.learned_entries || res.learned_entries.length === 0)) {
        onGoToTickets()
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '发起 L4 研读失败')
    } finally {
      setStudying(false)
    }
  }

  const endorseKnowledge = async (entry: KnowledgeEntry) => {
    try {
      await api.updateKnowledge(entry.id, { endorse: true })
      setNotice(`L3 知识卡片 #${entry.id} 已完成护理团队确认背书。`)
      await loadAll()
    } catch (e) {
      setError(e instanceof Error ? e.message : '确认背书失败')
    }
  }

  const startEditKb = (entry: KnowledgeEntry) => {
    setEditingId(entry.id)
    setEditDraft({
      title: entry.title,
      category: entry.category,
      organ: entry.organ,
      content: entry.content,
      boundaries: entry.boundaries,
      tags: (entry.tags || []).join('，'),
    })
  }

  const saveEditKb = async (entryId: number) => {
    if (editSaving) return
    setEditSaving(true)
    setError('')
    try {
      await api.updateKnowledge(entryId, {
        title: editDraft.title.trim(),
        category: editDraft.category,
        organ: editDraft.organ,
        content: editDraft.content.trim(),
        boundaries: editDraft.boundaries.trim(),
        tags: editDraft.tags
          .split(/[,，、\s]+/)
          .map(s => s.trim())
          .filter(Boolean),
      })
      setEditingId(null)
      setNotice(`L3 知识卡片 #${entryId} 已修订并自动重算 Embedding 向量。`)
      await loadAll()
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存修订失败')
    } finally {
      setEditSaving(false)
    }
  }

  const toggleKnowledgeStatus = async (entry: KnowledgeEntry) => {
    const nextStatus = entry.status === 'approved' ? 'deprecated' : 'approved'
    try {
      await api.updateKnowledge(entry.id, { status: nextStatus })
      setNotice(`L3 知识卡片 #${entry.id} 已切换为「${nextStatus === 'approved' ? '已启用' : '已下线废弃'}」。`)
      await loadAll()
    } catch (e) {
      setError(e instanceof Error ? e.message : '更新状态失败')
    }
  }

  const handleCreateKb = async (e: FormEvent) => {
    e.preventDefault()
    try {
      await api.createKnowledge({
        category: newKb.category,
        organ: newKb.organ,
        title: newKb.title.trim(),
        tags: newKb.tags
          .split(/[,，、\s]+/)
          .map(s => s.trim())
          .filter(Boolean),
        content: newKb.content.trim(),
        boundaries: newKb.boundaries.trim(),
        status: 'candidate',
      })
      setShowAdd(false)
      setNewKb({
        title: '',
        organ: 'general',
        category: 'glossary',
        tags: '',
        content: '',
        boundaries: '经护理团队核准的科普/流程说明，不代替医生临床诊断。',
      })
      setNotice('已新增候选知识卡片，审核启用后可参与检索。')
      await loadAll()
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建失败')
    }
  }

  const filteredAll = entries.filter(
    e => (sourceFilter === 'all' || getKnowledgeSourceGroup(e) === sourceFilter) && (organFilter === 'all' || e.organ === organFilter)
  )

  const renderKnowledgeCard = (entry: KnowledgeEntry) => {
    const srcMeta = getSourceBadgeMeta(entry)
    const isEditing = editingId === entry.id
    const needsSpotCheck = entry.source_type === 'l4_ai_self_learned' || entry.source_type === 'report_l4_self_learned'
    return (
      <article className={`panel kb-card ${entry.status}`} key={entry.id}>
        <div className="rule-card-meta kb-card-meta">
          <span className="rule-id">L3 #{entry.id}</span>
          <span className={`kb-source-pill ${srcMeta.cls}`}>{srcMeta.label}</span>
          <span className="kb-meta-chip">{organLabels[entry.organ] || entry.organ}</span>
          <span className={`rule-state ${entry.status === 'approved' ? 'draft' : entry.status === 'candidate' ? 'blocked' : 'excluded'}`}>
            {entry.status === 'approved' ? '已启用' : entry.status === 'candidate' ? '待审核' : '已废弃'}
          </span>
        </div>

        {isEditing ? (
          <div className="kb-inline-edit">
            <div className="form-grid">
              <label className="form-span-2">
                标题
                <input value={editDraft.title} onChange={e => setEditDraft({ ...editDraft, title: e.target.value })} />
              </label>
              <label>
                知识类别
                <select
                  value={editDraft.category}
                  onChange={e => setEditDraft({ ...editDraft, category: e.target.value as typeof editDraft.category })}
                >
                  <option value="glossary">医学术语科普</option>
                  <option value="care_sop">本院流程 SOP</option>
                  <option value="learned_faq">自学习问答</option>
                  <option value="synonym">院内同义词</option>
                </select>
              </label>
              <label>
                适用部位
                <select value={editDraft.organ} onChange={e => setEditDraft({ ...editDraft, organ: e.target.value })}>
                  {KNOWLEDGE_ORGAN_OPTIONS.map(opt => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="form-span-2">
                检索标签（逗号分隔）
                <input value={editDraft.tags} onChange={e => setEditDraft({ ...editDraft, tags: e.target.value })} />
              </label>
              <label className="form-span-2">
                知识内容
                <textarea rows={3} value={editDraft.content} onChange={e => setEditDraft({ ...editDraft, content: e.target.value })} />
              </label>
              <label className="form-span-2">
                边界声明
                <input value={editDraft.boundaries} onChange={e => setEditDraft({ ...editDraft, boundaries: e.target.value })} />
              </label>
            </div>
            <div className="ticket-actions" style={{ marginTop: 10 }}>
              <button type="button" className="button secondary" onClick={() => setEditingId(null)} disabled={editSaving}>
                取消
              </button>
              <button type="button" className="button primary" onClick={() => void saveEditKb(entry.id)} disabled={editSaving}>
                {editSaving ? <LoaderCircle size={14} className="spin" /> : <Check size={14} />} 保存并更新向量
              </button>
            </div>
          </div>
        ) : (
          <>
            <h3>{entry.title}</h3>
            <p className="kb-content">{entry.content}</p>
            {entry.related_rule_ids.length > 0 && (
              <div className="proposal-tags">
                {entry.related_rule_ids.map(rid => (
                  <span className="proposal-tag" key={rid}>
                    溯源 L4: {rid}
                  </span>
                ))}
              </div>
            )}
            <p className="kb-boundary">
              <ShieldAlert size={13} /> {entry.boundaries}
            </p>
            <div className="kb-footer">
              <span>
                命中 {entry.usage_count} 次 · v{entry.version}
              </span>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                {needsSpotCheck && entry.status === 'approved' && (
                  <button type="button" className="text-button" onClick={() => void endorseKnowledge(entry)}>
                    <Check size={13} /> 确认背书
                  </button>
                )}
                <button type="button" className="text-button" onClick={() => startEditKb(entry)}>
                  <Edit3 size={13} /> 微调
                </button>
                <button type="button" className="text-button" onClick={() => void toggleKnowledgeStatus(entry)}>
                  {entry.status === 'approved' ? '下线废弃' : '重新启用'}
                </button>
              </div>
            </div>
          </>
        )}
      </article>
    )
  }

  const groupIcon = (id: KnowledgeSourceGroup) => {
    if (id === 'self_study') return <Brain size={16} />
    if (id === 'hospital_sop') return <Building2 size={16} />
    return <Stethoscope size={16} />
  }

  const selfStudyCount = entries.filter(e => getKnowledgeSourceGroup(e) === 'self_study').length
  const hospitalSopCount = entries.filter(e => getKnowledgeSourceGroup(e) === 'hospital_sop').length
  const patientCaseCount = entries.filter(e => getKnowledgeSourceGroup(e) === 'patient_case').length

  return (
    <div className="nurse-hub">
      <div className="workflow-intro">
        <div>
          <span className="workflow-eyebrow">
            <Database size={16} /> L3 向量知识库
          </span>
          <h2>按「自主学习」「本院流程」「患者案例学习」三大分区清晰沉淀，每张卡片皆可溯源抽检。</h2>
          <p>
            新报告命中清晰 L4 规则时后台静默学习入库，不打扰护士；本院流程与真实病例盲区经核实后自动归档并实时向量化。患者私聊（L0）与个人备忘（L2）严格隔离。
          </p>
        </div>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <button type="button" className="button secondary" disabled={studying} onClick={() => void startL4StudyFromEmpty()}>
            {studying ? <LoaderCircle size={15} className="spin" /> : <Brain size={15} />} 让 AI 研读 L4 生成新卡
          </button>
          <button className="button primary" type="button" onClick={() => setShowAdd(v => !v)}>
            <Plus size={15} /> 手动新增 L3 卡片
          </button>
        </div>
      </div>

      {summary && (
        <div className="catalog-metrics" style={{ marginTop: 0 }}>
          <div>
            <Database size={18} />
            <strong>{summary.l3_approved_count}</strong>
            <span>L3 已启用知识卡</span>
          </div>
          <div>
            <Brain size={18} />
            <strong>{selfStudyCount}</strong>
            <span>自主学习</span>
          </div>
          <div>
            <Building2 size={18} />
            <strong>{hospitalSopCount}</strong>
            <span>本院流程</span>
          </div>
          <div>
            <Stethoscope size={18} />
            <strong>{patientCaseCount}</strong>
            <span>患者案例学习</span>
          </div>
        </div>
      )}

      {notice && (
        <div className="workflow-success" role="status">
          <Check size={17} /> <span>{notice}</span>
        </div>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      {showAdd && (
        <form className="panel intake-section" onSubmit={e => void handleCreateKb(e)}>
          <h3 style={{ marginBottom: 14 }}>手动新增 L3 医学科普 / 本院随访流程卡片</h3>
          <div className="form-grid">
            <label className="form-span-2">
              标题
              <input
                required
                value={newKb.title}
                onChange={e => setNewKb({ ...newKb, title: e.target.value })}
                placeholder="例如：本院复查挂号与影像取片流程说明 / 肺部磨玻璃结节科普"
              />
            </label>
            <label>
              适用部位
              <select value={newKb.organ} onChange={e => setNewKb({ ...newKb, organ: e.target.value })}>
                {KNOWLEDGE_ORGAN_OPTIONS.map(opt => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              知识类别
              <select value={newKb.category} onChange={e => setNewKb({ ...newKb, category: e.target.value as typeof newKb.category })}>
                <option value="glossary">医学术语科普</option>
                <option value="care_sop">本院流程 SOP</option>
                <option value="learned_faq">自学习问答</option>
                <option value="synonym">院内同义词</option>
              </select>
            </label>
            <label className="form-span-2">
              检索关键词标签（用逗号分隔）
              <input value={newKb.tags} onChange={e => setNewKb({ ...newKb, tags: e.target.value })} placeholder="磨玻璃结节, GGO, 挂号流程" />
            </label>
            <label className="form-span-2">
              标准通俗答复内容
              <textarea required rows={3} value={newKb.content} onChange={e => setNewKb({ ...newKb, content: e.target.value })} />
            </label>
            <label className="form-span-2">
              适用边界声明
              <input value={newKb.boundaries} onChange={e => setNewKb({ ...newKb, boundaries: e.target.value })} />
            </label>
          </div>
          <div className="ticket-actions" style={{ marginTop: 14 }}>
            <button type="button" className="button secondary" onClick={() => setShowAdd(false)}>
              取消
            </button>
            <button type="submit" className="button primary">
              <Check size={15} /> 保存并向量化启用
            </button>
          </div>
        </form>
      )}

      <div className="rule-organ-tabs" style={{ marginBottom: 12 }}>
        <button type="button" className={tab === 'knowledge' ? 'selected' : ''} onClick={() => setTab('knowledge')}>
          <BookOpen size={14} /> L3 分区知识库 <span>{entries.length}</span>
        </button>
        <button type="button" className={tab === 'graph' ? 'selected' : ''} onClick={() => setTab('graph')}>
          <GitBranch size={14} /> 报告 / L4 → L3 血缘溯源图 <span>{links.length}</span>
        </button>
      </div>

      {loading ? (
        <div className="panel" style={{ padding: 28, textAlign: 'center' }}>
          <LoaderCircle size={22} className="spin" /> 正在加载…
        </div>
      ) : tab === 'knowledge' ? (
        <>
          {entries.length > 0 && (
            <div className="kb-secondary-filters" style={{ marginBottom: 16 }}>
              <div className="kb-source-tabs" role="tablist" aria-label="按知识三大分类筛选">
                <button
                  type="button"
                  className={sourceFilter === 'all' ? 'selected' : ''}
                  onClick={() => setSourceFilter('all')}
                >
                  全部 <span>{entries.length}</span>
                </button>
                {KNOWLEDGE_SOURCE_GROUPS.map(grp => {
                  const cnt = entries.filter(e => getKnowledgeSourceGroup(e) === grp.id).length
                  return (
                    <button
                      key={grp.id}
                      type="button"
                      className={sourceFilter === grp.id ? 'selected' : ''}
                      onClick={() => setSourceFilter(grp.id)}
                    >
                      {groupIcon(grp.id)}
                      {grp.shortLabel} <span>{cnt}</span>
                    </button>
                  )
                })}
              </div>
              <select
                aria-label="按部位筛选知识卡片"
                className="kb-organ-select"
                value={organFilter}
                onChange={e => setOrganFilter(e.target.value)}
              >
                <option value="all">全部部位</option>
                {KNOWLEDGE_ORGAN_OPTIONS.map(opt => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          )}

          {filteredAll.length === 0 ? (
            <div className="panel" style={{ padding: 38, textAlign: 'center', color: '#587166' }}>
              <Brain size={32} style={{ margin: '0 auto 12px', color: '#159b95' }} />
              <h3 style={{ margin: '0 0 8px', color: '#244b43' }}>
                {entries.length === 0 ? 'L3 向量知识库当前为空（等待病例触发或 L4 研读）' : '当前来源/分类筛选下暂无知识卡片'}
              </h3>
              <p style={{ maxWidth: 540, margin: '0 auto 18px', fontSize: 13, lineHeight: 1.75 }}>
                {entries.length === 0
                  ? '患者上传检查报告后，Agent 会自动对照 L4 规则库静默自学清晰条款并沉淀到此；咨询本院流程或新器官盲区经您回复后也会自动归入「本院流程与病例盲区」分区。'
                  : '可以切换上方学习来源或知识类别查看，或点击右上角手动新增 / 让 AI 研读 L4。'}
              </p>
              {entries.length === 0 && (
                <button type="button" className="button primary" disabled={studying} onClick={() => void startL4StudyFromEmpty()}>
                  {studying ? <LoaderCircle size={15} className="spin" /> : <Sparkles size={15} />}
                  立即研读首批 4 条 L4 规则（清晰条款静默入库）
                </button>
              )}
            </div>
          ) : sourceFilter === 'all' ? (
            <div className="kb-sections-stack">
              {KNOWLEDGE_SOURCE_GROUPS.map(grp => {
                const items = filteredAll.filter(e => getKnowledgeSourceGroup(e) === grp.id)
                if (items.length === 0) return null
                return (
                  <section className={`kb-source-section tone-${grp.tone}`} key={grp.id}>
                    <header className="kb-source-section-head">
                      <div className="kb-source-section-title">
                        <span className={`kb-section-icon tone-${grp.tone}`}>{groupIcon(grp.id)}</span>
                        <div>
                          <h3>
                            {grp.title}
                            <span className="kb-section-count">{items.length} 张</span>
                          </h3>
                          <p>{grp.desc}</p>
                        </div>
                      </div>
                    </header>
                    <div className="kb-grid">{items.map(renderKnowledgeCard)}</div>
                  </section>
                )
              })}
            </div>
          ) : (
            <div className="kb-grid">{filteredAll.map(renderKnowledgeCard)}</div>
          )}
        </>
      ) : (
        <div className="panel" style={{ padding: 20 }}>
          <p className="form-helper" style={{ marginTop: 0, marginBottom: 14 }}>
            展示“新报告 / L4 医学规则 → AI 自主学习或反问工单 → L3 向量知识卡片 → 溯源 L4 规则”的完整治理血缘边；患者私密对话（L0）与个人记忆（L2）已严格隔离。
          </p>
          {links.length === 0 ? (
            <p className="muted">暂无显式知识血缘边记录。上传报告或发起 L4 研读学习后，此处将实时生成完整血缘链。</p>
          ) : (
            <div className="graph-edge-list">
              {links.map(link => (
                <div className="graph-edge-row" key={link.id}>
                  <span className="graph-node">
                    {link.source_type} #{link.source_id}
                  </span>
                  <span className="graph-rel">{relationLabels[link.relation] || link.relation}</span>
                  <span className="graph-node target">
                    {link.target_type} #{link.target_id}
                  </span>
                  <small>{String(link.evidence?.case_summary || link.evidence?.title || link.evidence?.rule_title || link.evidence?.ticket_type || '')}</small>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
