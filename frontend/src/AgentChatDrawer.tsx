import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import {
  AlertCircle,
  BookOpen,
  Bot,
  CheckCircle2,
  FileText,
  LoaderCircle,
  PanelRightClose,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Stethoscope,
} from 'lucide-react'
import { api } from './api'
import type { ChatMessage, Role, View } from './types'

const viewLabels: Partial<Record<View, string>> = {
  home: '健康总览',
  intake: '上传报告',
  reports: '检查报告',
  timeline: '健康时间轴',
  tasks: '复查待办',
  actions: '待我处理',
  authorization: '家庭授权',
}

export function AgentChatDrawer({
  patientId,
  patientName,
  role,
  currentView,
  focusedReportId,
  open,
  onToggle,
  onOpenReport,
}: {
  patientId: number
  patientName: string
  role: Role
  currentView: View
  focusedReportId: number | null
  open: boolean
  onToggle: (next: boolean) => void
  onOpenReport: (reportId: number) => void
}) {
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [openTicketCount, setOpenTicketCount] = useState(0)
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const endRef = useRef<HTMLDivElement>(null)

  const loadHistory = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const history = await api.agentHistory(patientId)
      setMessages(history.messages)
      setOpenTicketCount(history.open_ticket_count)
    } catch (e) {
      setError(e instanceof Error ? e.message : '无法加载对话历史')
    } finally {
      setLoading(false)
    }
  }, [patientId])

  useEffect(() => {
    void loadHistory()
  }, [loadHistory])

  useEffect(() => {
    if (open) {
      endRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [messages, open])

  const sendMessage = async (textOverride?: string) => {
    const content = (textOverride ?? input).trim()
    if (!content || sending) return
    setSending(true)
    setError('')
    if (textOverride === undefined) setInput('')
    try {
      const res = await api.agentChat(patientId, content, {
        view: currentView,
        ...(focusedReportId ? { report_id: focusedReportId } : {}),
      })
      setMessages(prev => [...prev, res.user_message, res.assistant_message])
      if (res.created_ticket?.is_new) {
        setOpenTicketCount(c => c + 1)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '发送失败，请稍后重试')
      if (textOverride === undefined) setInput(content)
    } finally {
      setSending(false)
    }
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    void sendMessage()
  }

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void sendMessage()
    }
  }

  const quickPrompts =
    currentView === 'intake'
      ? [
          '报告里写“长径约4mm”或“0.6cm”该怎么填？',
          '上传报告后护士端会怎么核对？',
          '什么是肺部实性小结节？',
        ]
      : role === 'family'
      ? [
          '帮我总结家人历年的结节尺寸变化',
          '家人现在的复查待办安排到哪一步了？',
          '什么是肺部磨玻璃结节（GGO）？',
        ]
      : [
          '帮我汇总我历年的结节尺寸变化',
          '什么是肺部磨玻璃结节（GGO）？',
          '报告里写的“副脾”是什么意思？',
        ]

  return (
    <>
      {!open && (
        <button
          type="button"
          className="agent-dock-tab"
          onClick={() => onToggle(true)}
          aria-label="展开影小护智能助手"
        >
          <Sparkles size={18} />
          <span>影小护助手</span>
          {openTicketCount > 0 && <em className="agent-tab-badge">{openTicketCount}</em>}
        </button>
      )}

      <aside className={`agent-drawer ${open ? 'open' : ''}`} aria-label="影小护随访助手对话栏">
        <header className="agent-drawer-head">
          <div className="agent-drawer-title">
            <span className="agent-avatar">
              <Bot size={19} />
            </span>
            <div>
              <h2>影小护随访助手</h2>
              <p>
                {role === 'family' ? `子女端 · 已按授权同步 ${patientName}` : `${patientName} · 随时随页答疑`}
              </p>
            </div>
          </div>
          <div className="agent-drawer-actions">
            <button
              type="button"
              className="icon-button"
              title="刷新护士核实回复"
              aria-label="刷新对话与护士回复"
              onClick={() => void loadHistory()}
              disabled={loading}
            >
              <RefreshCw size={16} className={loading ? 'spin' : ''} />
            </button>
            <button
              type="button"
              className="icon-button"
              title="收起助手栏"
              aria-label="收起影小护智能助手"
              onClick={() => onToggle(false)}
            >
              <PanelRightClose size={18} />
            </button>
          </div>
        </header>

        <div className="agent-context-strip">
          <span>
            <ShieldCheck size={13} /> 当前界面：{viewLabels[currentView] || '工作台'}
          </span>
          {openTicketCount > 0 && <span className="agent-pending-pill">待护士核实 {openTicketCount} 项</span>}
        </div>

        <div className="agent-messages">
          {messages.length === 0 && !loading && (
            <div className="agent-welcome">
              <Sparkles size={24} />
              <h3>有什么看不懂的，随时问我</h3>
              <p>
                我可以结合{role === 'family' ? '您家人' : '您'}的 L1 权威档案解释报告、汇总跨年变化，并优先依据本院已核准的 L3 医学知识库作答。<strong>您的私密对话与个人备忘绝不对医护端公开</strong>；未收录进 L3 的日常健康问题会明确标注为通用科普参考，仅在涉及本院专属流程时才匿名向护理团队求证。
              </p>
              <div className="agent-quick-list">
                {quickPrompts.map(prompt => (
                  <button
                    type="button"
                    key={prompt}
                    className="agent-quick-chip"
                    disabled={sending}
                    onClick={() => void sendMessage(prompt)}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map(msg => (
            <div key={msg.id} className={`agent-msg ${msg.sender}`}>
              {msg.sender === 'nurse_sync' && (
                <div className="agent-nurse-tag">
                  <Stethoscope size={13} /> 护理团队核实回流
                </div>
              )}
              <div className="agent-bubble">{msg.content}</div>

              {msg.citations && msg.citations.length > 0 && (
                <div className="agent-citations">
                  {msg.citations.map((cite, idx) =>
                    cite.kind === 'report' && cite.report_id ? (
                      <button
                        type="button"
                        key={idx}
                        className="agent-citation-pill clickable"
                        onClick={() => onOpenReport(cite.report_id!)}
                      >
                        <FileText size={12} /> {cite.title}
                      </button>
                    ) : cite.kind === 'knowledge' ? (
                      <span key={idx} className="agent-citation-pill l3-approved" title={cite.snippet}>
                        <ShieldCheck size={12} /> {cite.title}
                      </span>
                    ) : cite.kind === 'general_ref' ? (
                      <span key={idx} className="agent-citation-pill general-ref" title={cite.snippet}>
                        <BookOpen size={12} /> {cite.title}
                      </span>
                    ) : cite.kind === 'safety_notice' ? (
                      <span key={idx} className="agent-citation-pill safety-notice" title={cite.snippet}>
                        <AlertCircle size={12} /> {cite.title}
                      </span>
                    ) : (
                      <span key={idx} className="agent-citation-pill" title={cite.snippet}>
                        <BookOpen size={12} /> {cite.title}
                      </span>
                    )
                  )}
                </div>
              )}

              {msg.sender === 'assistant' && msg.ticket_id && (
                <div className="agent-msg-footer">
                  <span className="agent-ticket-chip">
                    <CheckCircle2 size={12} /> AI 已自动提交护理团队确认 #{msg.ticket_id}
                  </span>
                </div>
              )}
            </div>
          ))}

          {sending && (
            <div className="agent-msg assistant">
              <div className="agent-bubble typing">
                <LoaderCircle size={15} className="spin" /> 正在查询档案与已核准知识库…
              </div>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {messages.length > 0 && (
          <div className="agent-quick-strip">
            {quickPrompts.slice(0, 2).map(prompt => (
              <button
                type="button"
                key={prompt}
                className="agent-quick-mini"
                disabled={sending}
                onClick={() => void sendMessage(prompt)}
              >
                {prompt}
              </button>
            ))}
          </div>
        )}

        {error && (
          <div className="agent-error" role="alert">
            <AlertCircle size={14} /> <span>{error}</span>
          </div>
        )}

        <form className="agent-composer" onSubmit={onSubmit}>
          <textarea
            rows={2}
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="输入想问的报告词汇、变化情况或填表疑问…（Enter 发送）"
            maxLength={2000}
            disabled={sending}
          />
          <button type="submit" className="button primary agent-send-btn" disabled={sending || !input.trim()} aria-label="发送消息">
            {sending ? <LoaderCircle size={16} className="spin" /> : <Send size={16} />}
          </button>
        </form>
        <div className="agent-disclaimer">私密对话不对医护公开 · 辅助理解不代替医生诊断</div>
      </aside>
    </>
  )
}
