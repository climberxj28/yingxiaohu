import { useCallback, useEffect, useState } from 'react'
import {
  AlertCircle,
  BookOpen,
  ExternalLink,
  HelpCircle,
  LoaderCircle,
  RefreshCw,
  Sparkles,
} from 'lucide-react'
import { api } from './api'
import type { Report, ReportExplanation } from './types'

function splitBulletPoints(text: string): string[] {
  const cleaned = (text || '').trim()
  if (!cleaned) return []
  const byLine = cleaned
    .split(/\r?\n+/)
    .map(line => line.replace(/^\s*(?:[•·●\-*]|\d+[.、)）])\s*/, '').trim())
    .filter(Boolean)
  if (byLine.length > 1) return byLine
  // 兜底：旧缓存如果是单段长文，按句号合理拆成易读短点
  const sentences = cleaned
    .split(/(?<=[。！？])\s*/)
    .map(s => s.replace(/^\s*(?:[•·●\-*]|\d+[.、)）])\s*/, '').trim())
    .filter(Boolean)
  return sentences.length > 1 ? sentences : [cleaned]
}

export function PatientReportReader({
  report,
  onOpenOriginalDialog,
}: {
  report: Report
  onOpenOriginalDialog?: () => void
  onTicketCreated?: (ticketId: number) => void
}) {
  const [explanation, setExplanation] = useState<ReportExplanation | null>(null)
  const [loading, setLoading] = useState(true)
  const [regenerating, setRegenerating] = useState(false)
  const [error, setError] = useState('')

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

  return (
    <div className="patient-reader simple-report">
      <div className="patient-reader-head">
        <div>
          <h3>
            <Sparkles size={17} style={{ display: 'inline', verticalAlign: '-3px', marginRight: 6 }} />
            简易报告
          </h3>
          <p className="simple-report-sub">为您把专业影像报告整理成一看就懂的大白话</p>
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

      <dl className="simple-report-meta" aria-label="报告基本信息">
        <div>
          <dt>检查项目</dt>
          <dd>{report.title}</dd>
        </div>
        <div>
          <dt>检查日期</dt>
          <dd>{report.exam_date}</dd>
        </div>
        <div>
          <dt>检查医院</dt>
          <dd>{report.institution}</dd>
        </div>
        <div>
          <dt>检查方式 / 编号</dt>
          <dd>
            {report.modality} · {report.report_code}
          </dd>
        </div>
      </dl>

      {loading ? (
        <div className="reader-loading" role="status">
          <LoaderCircle size={22} className="spin" />
          <span>影小护正在为您整理通俗易懂的简易报告…</span>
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
          {explanation.plain_summary && (
            <div className="simple-report-summary">
              <strong>一句话看懂</strong>
              <p>{explanation.plain_summary}</p>
            </div>
          )}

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

          <div className="simple-report-items">
            {explanation.side_by_side_items.map((item, idx) => {
              const bullets = splitBulletPoints(item.plain_explanation)
              return (
                <article
                  key={`${item.finding_id ?? 'term'}-${idx}`}
                  className={`simple-report-card ${item.needs_nurse_confirm ? 'needs-confirm' : ''}`}
                >
                  <div className="sbs-meta">
                    <span className="badge neutral">{item.organ_cn}</span>
                    <strong>{item.location || item.finding_type}</strong>
                    {item.size_note && <span className="sbs-size">{item.size_note}</span>}
                  </div>
                  <ul className="simple-report-bullets">
                    {bullets.map((pt, i) => (
                      <li key={i}>{pt}</li>
                    ))}
                  </ul>
                </article>
              )
            })}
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
        </>
      ) : null}
    </div>
  )
}
