import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import {
  Check,
  CheckCircle2,
  Database,
  FileText,
  Inbox,
  LoaderCircle,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react'
import { api } from './api'
import type { ClarificationTicket, KnowledgeEntry, MemoryLink } from './types'

const ticketTypeLabels: Record<ClarificationTicket['ticket_type'], string> = {
  knowledge_gap: '知识盲区',
  rule_boundary: '临床规则边界',
  patient_claim: '患者新线索',
  user_requested: '用户主动求助',
  ocr_ambiguity: 'OCR 置信度疑点',
}

const organLabels: Record<string, string> = {
  lung: '肺部',
  liver: '肝脏',
  breast: '乳腺',
  thyroid: '甲状腺',
  general: '综合/跨部位',
}

const kbCategoryLabels: Record<KnowledgeEntry['category'], string> = {
  glossary: '医学术语词典',
  care_sop: '护理流程问答',
  learned_faq: '自学习沉淀 FAQ',
  synonym: '院内表达同义词',
}

const relationLabels: Record<string, string> = {
  extracted_from: '提炼自对话',
  escalates_to: '触发待确认工单',
  refers_to: '关联检查报告',
  promoted_to: '脱敏沉淀为知识卡',
  linked_rule: '关联医学规则条目',
  grounded_by: '回答引用依据',
}

type ProposedKnowledge = {
  should_promote?: boolean
  target_layer?: string
  why_escalated?: string
  suggested_title?: string
  suggested_category?: 'glossary' | 'care_sop' | 'learned_faq' | 'synonym'
  suggested_organ?: 'lung' | 'liver' | 'breast' | 'thyroid' | 'general'
  suggested_tags?: string[]
  suggested_patterns?: string[]
  suggested_boundaries?: string
  what_nurse_provides?: string
}

function readProposedKnowledge(ticket: ClarificationTicket | null): ProposedKnowledge | null {
  if (!ticket) return null
  const raw = ticket.ai_context?.proposed_knowledge
  if (raw && typeof raw === 'object') {
    return raw as ProposedKnowledge
  }
  const cleanQ = (ticket.patient_original_text || '').trim().slice(0, 26)
  if (ticket.ticket_type === 'knowledge_gap') {
    return {
      should_promote: true,
      target_layer: 'L3 共享医学知识库（脱敏核准后，后续同类问题可直接命中）',
      why_escalated: '当前 L3 知识库未检索到高置信度匹配卡片，AI 拒绝猜测并转交护士核实。',
      suggested_title: cleanQ ? `常见问题：${cleanQ}` : '新增护理核准科普卡片',
      suggested_category: 'learned_faq',
      suggested_organ: (ticket.organ as ProposedKnowledge['suggested_organ']) || 'general',
      suggested_tags: [],
      suggested_patterns: ticket.patient_original_text ? [ticket.patient_original_text.slice(0, 120)] : [],
      suggested_boundaries: '经护理团队脱敏审核沉淀的通用科普/流程说明，不代替医生临床诊断。',
      what_nurse_provides: '请写下通俗严谨的答复；勾选沉淀后 AI 会自动学习并复用。',
    }
  }
  if (ticket.ticket_type === 'patient_claim') {
    return {
      should_promote: false,
      target_layer: '仅限该患者个体护理跟进（个人隐私线索，禁止沉淀入公共 L3 知识库）',
      why_escalated: '患者/家属在对话中提到档案外检查史或新症状，需护士核实或引导补传报告。',
      what_nurse_provides: '请核实该个体线索，回复将定向同步回原对话栏。',
    }
  }
  return {
    should_promote: false,
    target_layer: '仅定向同步回原会话（不自动沉淀临床诊断阈值）',
    why_escalated: '该问题触及临床诊断/复查边界或需人工复核。',
    what_nurse_provides: '请给予温和沟通或线下就诊引导。',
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
  const [statusFilter, setStatusFilter] = useState<'open' | 'resolved' | 'dismissed' | 'all'>(initialTicketId ? 'all' : 'open')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  // 回复表单状态
  const [answer, setAnswer] = useState('')
  const [promote, setPromote] = useState(false)
  const [kbTitle, setKbTitle] = useState('')
  const [kbCategory, setKbCategory] = useState<'glossary' | 'care_sop' | 'learned_faq' | 'synonym'>('learned_faq')
  const [kbOrgan, setKbOrgan] = useState<'lung' | 'liver' | 'breast' | 'thyroid' | 'general'>('general')
  const [kbTagsText, setKbTagsText] = useState('')
  const [kbBoundaries, setKbBoundaries] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const items = await api.nurseTickets(statusFilter)
      setTickets(items)
      setSelectedId(prev => initialTicketId && items.some(t=>t.id===initialTicketId) ? initialTicketId : items.some(t => t.id === prev) ? prev : items[0]?.id ?? null)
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

  useEffect(() => {
    if (!selected) return
    const p = readProposedKnowledge(selected)
    setAnswer(selected.nurse_answer || '')
    // 按 Agent 拟提炼方案初始化默认沉淀策略，个体隐私线索默认禁止沉淀
    setPromote(false)
    setKbTitle(
      p?.suggested_title ||
        (selected.patient_original_text ? `关于「${selected.patient_original_text.slice(0, 22)}」的说明` : '')
    )
    setKbCategory(p?.suggested_category || 'learned_faq')
    setKbOrgan(p?.suggested_organ || ((selected.organ as 'lung' | 'liver' | 'breast' | 'thyroid' | 'general') || 'general'))
    setKbTagsText((p?.suggested_tags || []).join('，'))
    setKbBoundaries(p?.suggested_boundaries || '经护理团队脱敏审核沉淀的通用科普/流程说明，不代替医生临床诊断。')
  }, [selected?.id])

  const handleSubmit = async (e: FormEvent, targetStatus: 'resolved' | 'dismissed' = 'resolved') => {
    e.preventDefault()
    if (!selected || submitting) return
    if (targetStatus === 'resolved' && answer.trim().length < 2) {
      setError('请填写给患者的核实答复内容。')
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
      const res = await api.resolveTicket(selected.id, {
        status: targetStatus,
        nurse_answer: answer.trim() || '护士已核查，暂无需向患者额外同步。',
        promote_to_knowledge: targetStatus === 'resolved' && promote && selected.ticket_type !== 'patient_claim',
        knowledge_title: kbTitle.trim(),
        knowledge_category: kbCategory,
        knowledge_organ: kbOrgan,
        knowledge_tags: parsedTags,
        knowledge_boundaries: kbBoundaries.trim(),
      })
      setNotice(
        res.promoted_knowledge
          ? `工单 #${selected.id} 已核实同步给患者，并成功脱敏沉淀为知识卡片 #${res.promoted_knowledge.id}！`
          : `工单 #${selected.id} 已处理完成${targetStatus === 'resolved' ? '，核实答复已实时同步至患者/子女对话栏' : ''}。`
      )
      await load()
      onResolved()
    } catch (e) {
      setError(e instanceof Error ? e.message : '提交处理失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="nurse-hub">
      <div className="workflow-intro">
        <div>
          <span className="workflow-eyebrow">
            <Inbox size={16} /> 智能体协同 · 护士待确认工单
          </span>
          <h2>接住 AI 的盲区与疏漏，把每一次确认变成知识。</h2>
          <p>
            仅承接患者/子女与影小护对话中触发的知识盲区、临床规则边界与档案外新线索；患者上传报告的原文及 OCR 低置信度复核已统一收口至「报告审核」。
          </p>
        </div>
        <button className="button secondary" type="button" onClick={() => void load()} disabled={loading}>
          <RefreshCw size={15} className={loading ? 'spin' : ''} /> 刷新队列
        </button>
      </div>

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
            ['open', '待处理'],
            ['resolved', '已核实'],
            ['dismissed', '已忽略'],
            ['all', '全部工单'],
          ] as const
        ).map(([val, label]) => (
          <button key={val} type="button" className={statusFilter === val ? 'selected' : ''} onClick={() => setStatusFilter(val)}>
            {label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="panel" style={{ padding: 28, textAlign: 'center' }}>
          <LoaderCircle size={22} className="spin" /> 正在加载待确认工单…
        </div>
      ) : tickets.length === 0 ? (
        <div className="panel" style={{ padding: 34, textAlign: 'center', color: '#6b7e73' }}>
          <CheckCircle2 size={28} style={{ margin: '0 auto 10px', color: '#458e72' }} />
          <p>当前筛选下暂无工单。</p>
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
                  {t.priority === 'high' && <span className="ticket-prio-high">高优先</span>}
                </div>
                <h3>{t.patient_original_text || t.question_for_nurse}</h3>
                <p>
                  {t.anonymized ? '匿名咨询（隐私已脱敏）' : `${t.patient_name || `患者#${t.patient_id}`}（${t.patient_code || '-'}）`} ·{' '}
                  {organLabels[t.organ] || t.organ}
                </p>
                <div className="rule-card-tags">
                  <span className={`rule-state ${t.status === 'open' ? 'blocked' : t.status === 'resolved' ? 'draft' : 'excluded'}`}>
                    {t.status === 'open' ? '待核实' : t.status === 'resolved' ? '已核实同步' : '已忽略'}
                  </span>
                  {t.promoted_knowledge_id && <span className="rule-state draft">已沉淀知识 #{t.promoted_knowledge_id}</span>}
                </div>
              </button>
            ))}
          </div>

          {selected && (
            <section className="panel hub-detail">
              <div className="rule-detail-header">
                <div>
                  <span className="rule-id">工单 #{selected.id}</span>{' '}
                  <span className="ticket-type-pill">{ticketTypeLabels[selected.ticket_type]}</span>
                  {selected.priority === 'high' && <span className="ticket-prio-high">高优先关注</span>}
                </div>
                <span className="muted">{new Date(selected.created_at).toLocaleString('zh-CN')}</span>
              </div>

              <h3 className="hub-detail-title">
                {selected.anonymized ? (
                  <>
                    <Lock size={14} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 5 }} />
                    匿名知识求证（已隐藏患者身份与私聊记录）
                  </>
                ) : (
                  <>
                    患者：{selected.patient_name || `#${selected.patient_id}`}（{selected.patient_code}）
                  </>
                )}{' '}
                · 部位：{organLabels[selected.organ] || selected.organ}
              </h3>

              <div className="ticket-context-box">
                <strong>AI 提炼待核实要点（按最小必要原则脱敏，不含无关私密聊天）</strong>
                <p>{selected.question_for_nurse}</p>
                {selected.patient_original_text && (
                  <>
                    <strong>{selected.anonymized ? '脱敏后的单条咨询问题' : '单条核实摘录'}</strong>
                    <blockquote>{selected.patient_original_text}</blockquote>
                  </>
                )}
                {Array.isArray(selected.ai_context?.figures) && selected.ai_context.figures.length > 0 && (
                  <div className="ticket-fig-strip">
                    <strong>报告截取附图预览（点击查看大图）</strong>
                    <div className="ticket-fig-row">
                      {(
                        selected.ai_context.figures as Array<{
                          figure_id: string
                          image_url: string
                          page?: number
                          caption?: string
                        }>
                      ).map(fig => {
                        const src = `${import.meta.env.VITE_API_BASE_URL || ''}${fig.image_url}`
                        return (
                          <a key={fig.figure_id} href={src} target="_blank" rel="noreferrer" className="ticket-fig-item">
                            <img src={src} alt={fig.caption || '报告附图'} />
                            <span>第 {fig.page || 1} 页</span>
                          </a>
                        )
                      })}
                    </div>
                  </div>
                )}
                {selected.report_id && !selected.anonymized && (
                  <button type="button" className="text-button" onClick={() => onOpenReport(selected.report_id!)}>
                    <FileText size={14} /> 查看关联报告原件、附图与原文
                  </button>
                )}
              </div>

              {proposal && (
                <div className={`proposal-card ${proposal.should_promote ? '' : 'no-promote'}`}>
                  <div className="proposal-card-head">
                    <strong>
                      <Sparkles size={15} /> Agent 拟提炼与自学习目标
                    </strong>
                    <span className={`rule-state ${proposal.should_promote ? 'draft' : 'blocked'}`}>
                      {proposal.should_promote ? '建议沉淀至 L3 共享知识库' : '仅定向回复 · 不沉淀公共知识'}
                    </span>
                  </div>
                  {proposal.why_escalated && <p className="proposal-why">{proposal.why_escalated}</p>}
                  <div className="proposal-meta-grid">
                    <div className="proposal-meta-full">
                      <span>落库层级与影响范围</span>
                      <strong>{proposal.target_layer}</strong>
                    </div>
                    {proposal.suggested_title && (
                      <div className="proposal-meta-full">
                        <span>Agent 拟提炼的知识主题</span>
                        <strong>{proposal.suggested_title}</strong>
                      </div>
                    )}
                    {proposal.suggested_category && proposal.should_promote && (
                      <div>
                        <span>拟归属知识类别</span>
                        <strong>{kbCategoryLabels[proposal.suggested_category] || proposal.suggested_category}</strong>
                      </div>
                    )}
                    {proposal.suggested_organ && proposal.should_promote && (
                      <div>
                        <span>拟关联器官范围</span>
                        <strong>{organLabels[proposal.suggested_organ] || proposal.suggested_organ}</strong>
                      </div>
                    )}
                    {proposal.suggested_tags && proposal.suggested_tags.length > 0 && (
                      <div className="proposal-meta-full">
                        <span>拟提取的检索关键词</span>
                        <div className="proposal-tags">
                          {proposal.suggested_tags.map(tag => (
                            <span className="proposal-tag" key={tag}>
                              {tag}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  {proposal.what_nurse_provides && <p className="proposal-guide">{proposal.what_nurse_provides}</p>}
                </div>
              )}

              {selected.status === 'open' ? (
                <form className="ticket-resolve-form" onSubmit={e => void handleSubmit(e, 'resolved')}>
                  <label className="form-label">
                    护士核实回复（提交后由系统定向同步回原对话栏）
                    <textarea
                      rows={4}
                      required
                      minLength={2}
                      maxLength={2000}
                      value={answer}
                      onChange={e => setAnswer(e.target.value)}
                      placeholder="请用温和、通俗且严谨的语言写下核实回复（注意不代替医生下最终诊断）…"
                    />
                  </label>

                  {selected.ticket_type !== 'patient_claim' ? (
                    <label className="synthetic-consent" style={{ marginTop: 12 }}>
                      <input type="checkbox" checked={promote} onChange={e => setPromote(e.target.checked)} />
                      <span>
                        <strong>脱敏沉淀为 L3 共享知识卡片</strong>
                        （下方已按 Agent 提炼草案预填，您可直接修改标题/分类/关键词；临床诊断阈值请勿勾选）
                      </span>
                    </label>
                  ) : (
                    <p className="muted" style={{ fontSize: 12, margin: '6px 0 0' }}>
                      <Lock size={13} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 4 }} />
                      该工单为个体病史线索，按隐私边界默认仅定向回复当前患者，不会沉淀至公共 L3 知识库。
                    </p>
                  )}

                  {promote && selected.ticket_type !== 'patient_claim' && (
                    <div className="promote-box">
                      <div className="form-grid">
                        <label className="form-span-2">
                          知识卡片标题
                          <input value={kbTitle} onChange={e => setKbTitle(e.target.value)} maxLength={160} required />
                        </label>
                        <label>
                          知识类别
                          <select
                            value={kbCategory}
                            onChange={e => setKbCategory(e.target.value as 'glossary' | 'care_sop' | 'learned_faq' | 'synonym')}
                          >
                            <option value="learned_faq">自学习沉淀 FAQ</option>
                            <option value="glossary">医学术语词典</option>
                            <option value="care_sop">护理流程问答</option>
                            <option value="synonym">院内表达同义词</option>
                          </select>
                        </label>
                        <label>
                          适用部位
                          <select
                            value={kbOrgan}
                            onChange={e => setKbOrgan(e.target.value as 'lung' | 'liver' | 'breast' | 'thyroid' | 'general')}
                          >
                            <option value="general">综合/跨部位</option>
                            <option value="lung">肺部</option>
                            <option value="liver">肝脏</option>
                            <option value="breast">乳腺</option>
                            <option value="thyroid">甲状腺</option>
                          </select>
                        </label>
                        <label className="form-span-2">
                          检索关键词（逗号分隔，用于下次精准命中）
                          <input
                            value={kbTagsText}
                            onChange={e => setKbTagsText(e.target.value)}
                            maxLength={200}
                            placeholder="例如 副脾，脾门，先天性变异"
                          />
                        </label>
                        <label className="form-span-2">
                          安全适用边界说明
                          <input value={kbBoundaries} onChange={e => setKbBoundaries(e.target.value)} maxLength={400} />
                        </label>
                      </div>
                    </div>
                  )}

                  <div className="ticket-actions">
                    <button
                      type="button"
                      className="button secondary"
                      disabled={submitting}
                      onClick={e => void handleSubmit(e, 'dismissed')}
                    >
                      <XCircle size={15} /> 忽略工单
                    </button>
                    <button type="submit" className="button primary" disabled={submitting || answer.trim().length < 2}>
                      {submitting ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}
                      {promote ? '确认回复并沉淀至知识库' : '确认回复并同步患者'}
                    </button>
                  </div>
                </form>
              ) : (
                <div className="ticket-resolved-box">
                  <strong>
                    <CheckCircle2 size={15} /> 已由 {selected.resolved_by_name || '护士'} 处理
                  </strong>
                  <p>{selected.nurse_answer}</p>
                  {selected.promoted_knowledge_id && (
                    <span className="rule-state draft">
                      <Sparkles size={12} /> 已脱敏沉淀为知识卡片 #{selected.promoted_knowledge_id}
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

export function NurseKnowledgeAndMemory({ onOpenTicket }: { onOpenTicket?: (id: number) => void }) {
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('all')
  const [editing, setEditing] = useState<number|null>(null)
  const [editContent, setEditContent] = useState('')
  const [editBoundary, setEditBoundary] = useState('')
  const [sourceTickets, setSourceTickets] = useState<ClarificationTicket[]>([])
  const [entries, setEntries] = useState<KnowledgeEntry[]>([])
  const [links, setLinks] = useState<MemoryLink[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [showAdd, setShowAdd] = useState(false)
  const [newKb, setNewKb] = useState({
    title: '',
    organ: 'general' as 'lung' | 'liver' | 'breast' | 'thyroid' | 'general',
    category: 'glossary' as 'glossary' | 'care_sop' | 'learned_faq' | 'synonym',
    tags: '',
    content: '',
    boundaries: '经护理团队核准的科普/流程说明，不代替医生临床诊断。',
  })

  const loadAll = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [kb, graph, source] = await Promise.all([api.knowledgeEntries('all', 'all'), api.memoryGraph(), api.nurseTickets('all')])
      setSourceTickets(source)
      setEntries(kb)
      setLinks(graph)
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载 AI 知识治理库失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const toggleKnowledgeStatus = async (entry: KnowledgeEntry) => {
    const nextStatus = entry.status === 'approved' ? 'deprecated' : 'approved'
    try {
      await api.updateKnowledge(entry.id, { status: nextStatus })
      setNotice(`知识卡片 #${entry.id} 已切换为「${nextStatus === 'approved' ? '已启用' : '已下线废弃'}」。`)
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

  return (
    <div className="nurse-hub">
      <div className="workflow-intro">
        <div>
          <span className="workflow-eyebrow">
            <Database size={16} /> 科普、护理流程与经审核的习得知识
          </span>
          <h2>知识卡片</h2>
          <p>
            仅“已启用”的脱敏知识卡片可服务患者问答；患者与 AI 的私密对话流水（L0）及个人偏好记忆（L2）严格留存在患者私密区，医护端不可见。
          </p>
        </div>
        <button className="button primary" type="button" onClick={() => setShowAdd(v => !v)}>
          <Plus size={15} /> 新增知识卡片
        </button>
      </div>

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
          <h3 style={{ marginBottom: 14 }}>新增 L3 科普 / 护理知识卡片</h3>
          <div className="form-grid">
            <label className="form-span-2">
              标题
              <input required value={newKb.title} onChange={e => setNewKb({ ...newKb, title: e.target.value })} placeholder="例如：报告里写的“副脾”是什么意思？" />
            </label>
            <label>
              适用部位
              <select value={newKb.organ} onChange={e => setNewKb({ ...newKb, organ: e.target.value as typeof newKb.organ })}>
                <option value="general">综合/跨部位</option>
                <option value="lung">肺部</option>
                <option value="liver">肝脏</option>
                <option value="breast">乳腺</option>
                <option value="thyroid">甲状腺</option>
              </select>
            </label>
            <label>
              类别
              <select value={newKb.category} onChange={e => setNewKb({ ...newKb, category: e.target.value as typeof newKb.category })}>
                <option value="glossary">医学术语词典</option>
                <option value="care_sop">护理流程问答</option>
                <option value="learned_faq">自学习沉淀 FAQ</option>
                <option value="synonym">院内表达同义词</option>
              </select>
            </label>
            <label className="form-span-2">
              检索关键词标签（用逗号分隔，精准防误召回）
              <input value={newKb.tags} onChange={e => setNewKb({ ...newKb, tags: e.target.value })} placeholder="副脾, 脾门, 类圆形结节" />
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
              <Check size={15} /> 保存为待审核卡片
            </button>
          </div>
        </form>
      )}

      <div className="care-toolbar"><label className="search-field"><input aria-label="搜索知识卡片" placeholder="标题、内容、关键词" value={search} onChange={e=>setSearch(e.target.value)}/></label><select aria-label="知识审核状态" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部卡片</option><option value="candidate">待审核</option><option value="approved">已启用</option><option value="deprecated">已停用</option></select><span>{entries.length} 张卡片</span></div>

      {loading ? (
        <div className="panel" style={{ padding: 28, textAlign: 'center' }}>
          <LoaderCircle size={22} className="spin" /> 正在加载…
        </div>
      ) : (
        <div className="kb-grid">
          {entries.filter(entry=>(filter==='all'||entry.status===filter)&&`${entry.title} ${entry.content} ${entry.tags.join(' ')}`.toLowerCase().includes(search.toLowerCase())).map(entry => (
            <article className={`panel kb-card ${entry.status}`} key={entry.id}>
              <div className="rule-card-meta">
                <span className="rule-id">KB #{entry.id}</span>
                <span>{kbCategoryLabels[entry.category]}</span>
                <span>{organLabels[entry.organ] || entry.organ}</span>
                <span className={`rule-state ${entry.status === 'approved' ? 'draft' : entry.status === 'candidate' ? 'blocked' : 'excluded'}`}>
                  {entry.status === 'approved' ? '已启用' : entry.status === 'candidate' ? '待审核' : '已废弃'}
                </span>
              </div>
              <h3>{entry.title}</h3>
              {editing===entry.id?<div className="care-knowledge-edit"><label>知识内容<textarea aria-label="编辑知识内容" rows={5} value={editContent} onChange={e=>setEditContent(e.target.value)}/></label><label>适用边界<textarea aria-label="编辑适用边界" value={editBoundary} onChange={e=>setEditBoundary(e.target.value)}/></label><button className="button primary" disabled={!editContent.trim()} onClick={async()=>{try{await api.updateKnowledge(entry.id,{content:editContent.trim(),boundaries:editBoundary.trim(),status:'candidate'});setEditing(null);setNotice('已保存修订，重新进入待审核状态。');await loadAll()}catch(e){setError(e instanceof Error?e.message:'保存失败')}}}>保存修订并待审核</button><button className="text-button" onClick={()=>setEditing(null)}>取消</button></div>:<p className="kb-content">{entry.content}</p>}
              <p className="kb-boundary">
                <ShieldAlert size={13} /> {entry.boundaries}
              </p>
              <details className="care-card-source"><summary>来源、审核与引用记录</summary><p>卡片版本：v{entry.version} · 审核人：{entry.source_type === 'seed_curated' ? '预置演示记录，未附人工审核凭据' : entry.approved_by_id ? `账号 #${entry.approved_by_id}` : '暂无审核记录'}</p><p>创建：{new Date(entry.created_at).toLocaleString('zh-CN')}<br/>最近更新：{new Date(entry.updated_at).toLocaleString('zh-CN')}</p>{entry.source_ticket_id && <><p>来源工单 #{entry.source_ticket_id} · {sourceTickets.find(t=>t.id===entry.source_ticket_id)?.resolved_by_name||'护士核实'}<br/>{sourceTickets.find(t=>t.id===entry.source_ticket_id)?.nurse_answer}</p><button className="text-button" onClick={()=>onOpenTicket?.(entry.source_ticket_id!)}>查看来源问题与处理记录</button></>}{links.filter(link=>(link.target_type==='knowledge_entry'&&link.target_id===String(entry.id))||(link.source_type==='knowledge_entry'&&link.source_id===String(entry.id))).map(link=><p key={link.id}>{relationLabels[link.relation]||link.relation} · {link.source_type} #{link.source_id} → {link.target_type} #{link.target_id}</p>)}</details>
              <button className="text-button" onClick={()=>{setEditing(entry.id);setEditContent(entry.content);setEditBoundary(entry.boundaries)}}>修订卡片</button>
              <div className="kb-footer">
                <span>
                  来源：{entry.source_type === 'nurse_promoted' ? `匿名工单 #${entry.source_ticket_id} 自学习沉淀` : entry.source_type === 'seed_curated' ? '预置精选科普' : '护士手工录入'} · 引用 {entry.usage_count} 次
                  {entry.related_rule_ids.length > 0 && ` · 关联规则 ${entry.related_rule_ids.join(', ')}`}
                </span>
                <button type="button" className="text-button" onClick={() => void toggleKnowledgeStatus(entry)}>
                  {entry.status === 'approved' ? '停用卡片' : entry.status === 'candidate' ? '审核通过并启用' : '重新审核启用'}
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  )
}
