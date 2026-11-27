import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import {
  AlertCircle,
  BookOpen,
  ExternalLink,
  FileText,
  HelpCircle,
  LoaderCircle,
  RefreshCw,
  Send,
  Sparkles,
} from 'lucide-react'
import { api } from './api'
import type { Report, ReportExplanation } from './types'

export function PatientReportReader({
  report,
  onOpenOriginalDialog,
  onTicketCreated,
}: {
  report: Report
  onOpenOriginalDialog?: () => void
  onTicketCreated?: (ticketId: number) => void
}) {
  const [explanation, setExplanation] = useState<ReportExplanation | null>(null)
  const [loading, setLoading] = useState(true)
  const [regenerating, setRegenerating] = useState(false)
  const [error, setError] = useState('')

  const [askText, setAskText] = useState('')
  const [asking, setAsking] = useState(false)
  const [askNotice, setAskNotice] = useState('')

  const loadExplanation = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const res = await api.reportExplanation(report.id)
      setExplanation(res)
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载患者通俗版解读失败')
    } finally {
      setLoading(false)
    }
  }, [report.id])

  useEffect(() => {
    setAskNotice('')
    setAskText('')
    void loadExplanation()
  }, [loadExplanation])

  const handleRegenerate = async () => {
    if (regenerating) return
    setRegenerating(true)
    setError('')
    try {
      const res = await api.regenerateReportExplanation(report.id)
      setExplanation(res)
    } catch (e) {
      setError(e instanceof Error ? e.message : '重新生成解读失败')
    } finally {
      setRegenerating(false)
    }
  }

  const handleAskNurse = async (e: FormEvent) => {
    e.preventDefault()
    const q = askText.trim()
    if (q.length < 2 || asking) return
    setAsking(true)
    setAskNotice('')
    try {
      const firstOrgan = (report.findings[0]?.organ as 'lung' | 'liver' | 'breast' | 'thyroid') || 'general'
      const ticket = await api.askNurseAboutReport(report.id, {
        question: q,
        organ: firstOrgan,
        excerpt: report.source_text.slice(0, 260),
      })
      setAskText('')
      setAskNotice(`已向护理团队发起核实工单 #${ticket.id}，护士核实后会同步回复并补充至影小护记忆库。`)
      onTicketCreated?.(ticket.id)
    } catch (err) {
      setAskNotice(err instanceof Error ? err.message : '提交护士核实失败，请重试')
    } finally {
      setAsking(false)
    }
  }

  return (
    <div className="patient-reader">
      <div className="patient-reader-head">
        <div>
          <h3>{report.title}</h3>
          <p>
            {report.exam_date} · {report.institution} · {report.modality} · {report.report_code}
          </p>
        </div>
        <div className="patient-reader-actions">
          <button
            type="button"
            className="button secondary"
            onClick={() => void handleRegenerate()}
            disabled={loading || regenerating}
          >
            <RefreshCw size={14} className={regenerating ? 'spin' : ''} /> 刷新解读
          </button>
          {onOpenOriginalDialog && (
            <button type="button" className="button primary" onClick={onOpenOriginalDialog}>
              <ExternalLink size={14} /> 原件与核对记录
            </button>
          )}
        </div>
      </div>

      {loading ? (
        <div className="reader-loading" role="status">
          <LoaderCircle size={22} className="spin" />
          <span>影小护正在结合自身医学记忆库，为您把原报告转成大白话…</span>
        </div>
      ) : error ? (
        <div className="reader-error" role="alert">
          <AlertCircle size={18} />
          <span>{error}</span>
          <button type="button" className="text-button" onClick={() => void loadExplanation()}>
            重试
          </button>
        </div>
      ) : explanation ? (
        <>
          {explanation.uncertain_terms.length > 0 && (
            <div className="reader-gap-banner" role="status">
              <HelpCircle size={17} />
              <div>
                <strong>报告包含需要医护进一步核实的重点提示，已自动同步护理团队</strong>
                <p>
                  涉及内容：{explanation.uncertain_terms.join('、')}
                  {explanation.ticket_ids.length > 0
                    ? `（已生成核实工单 ${explanation.ticket_ids.map(id => `#${id}`).join('、')}）`
                    : ''}
                  。影小护绝不猜测编造，待护士核实补充后会为您更新说明。
                </p>
              </div>
            </div>
          )}

          <div className="side-by-side-section">
            <div className="side-by-side-header">
              <span>
                <FileText size={14} /> 原报告关键原文
              </span>
              <span>
                <Sparkles size={14} /> 影小护通俗解读（对照）
                <em className="reader-memory-badge">
                  知识来源：影小护记忆库（{explanation.knowledge_citations.length} 条科普记忆
                  {explanation.memory_citations.length > 0 ? ` · ${explanation.memory_citations.length} 条个人记忆` : ''}）
                </em>
              </span>
            </div>
            <div className="side-by-side-list">
              {explanation.side_by_side_items.map((item, idx) => (
                <div
                  key={`${item.finding_id ?? 'term'}-${idx}`}
                  className={`side-by-side-row ${item.needs_nurse_confirm ? 'needs-confirm' : ''}`}
                >
                  <div className="sbs-original">
                    <div className="sbs-meta">
                      <span className="badge neutral">{item.organ_cn}</span>
                      {item.location && <strong>{item.location}</strong>}
                      {item.size_note && <span className="sbs-size">{item.size_note}</span>}
                    </div>
                    <blockquote>{item.original_excerpt}</blockquote>
                  </div>
                  <div className="sbs-plain">
                    <p>{item.plain_explanation}</p>
                    <div className="sbs-sources">
                      {item.cited_knowledge_titles.length > 0 ? (
                        item.cited_knowledge_titles.map((title, i) => (
                          <span key={i} className="sbs-kb-pill">
                            <BookOpen size={11} /> 记忆依据：{title}
                          </span>
                        ))
                      ) : (
                        <span className="sbs-kb-pill warn">
                          <HelpCircle size={11} /> 记忆库暂未覆盖 · 待护士核实
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {explanation.knowledge_citations.length > 0 && (
            <details className="reader-memory-details">
              <summary>
                <BookOpen size={14} /> 查看本次解读引用的 Agent 医学记忆详情（{explanation.knowledge_citations.length} 条）
              </summary>
              <div className="reader-memory-cards">
                {explanation.knowledge_citations.map(kb => (
                  <div key={kb.id} className="reader-memory-card">
                    <strong>{kb.title}</strong>
                    <p>{kb.content}</p>
                    <small>边界提示：{kb.boundaries}</small>
                  </div>
                ))}
              </div>
            </details>
          )}

          <form className="reader-ask-nurse" onSubmit={e => void handleAskNurse(e)}>
            <label htmlFor={`ask-nurse-${report.id}`}>
              <HelpCircle size={15} /> 这份报告还有没看懂的词句？直接请值班护士核实
            </label>
            <div className="reader-ask-row">
              <input
                id={`ask-nurse-${report.id}`}
                type="text"
                value={askText}
                onChange={e => setAskText(e.target.value)}
                placeholder="例如：报告里写的某句专业术语是什么意思？"
                maxLength={500}
              />
              <button type="submit" className="button secondary" disabled={asking || askText.trim().length < 2}>
                {asking ? <LoaderCircle size={14} className="spin" /> : <Send size={14} />} 问护士核实
              </button>
            </div>
            {askNotice && <p className="reader-ask-notice">{askNotice}</p>}
          </form>
        </>
      ) : null}
    </div>
  )
}
