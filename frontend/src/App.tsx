import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import {
  Activity,
  Bell,
  BookOpen,
  CalendarDays,
  ChartNoAxesCombined,
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  ClipboardList,
  Database,
  Edit3,
  FileText,
  Heart,
  HeartHandshake,
  House,
  Info,
  Layers,
  Link2,
  LoaderCircle,
  LogOut,
  Menu,
  Plus,
  RefreshCw,
  ScanLine,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
  Users,
  X,
} from 'lucide-react'
import { api, ApiError, getToken, setToken } from './api'
import { AuthScreen } from './AuthScreen'
import { RuleLibrary } from './RuleLibrary'
import { ExaminationIntake } from './ExaminationIntake'
import { ReportMediaPanel } from './ReportMediaPanel'
import { AutoTracking } from './AutoTracking'
import { AgentChatDrawer } from './AgentChatDrawer'
import { NurseKnowledgeAndMemory, NurseTicketInbox } from './NurseAgentHub'
import { HandDrawnBodyMap, reportMatchesOrgan } from './HandDrawnBodyMap'
import { FINDING_ORGAN_OPTIONS, ORGAN_LABELS } from './organs'
import { PatientReportReader } from './PatientReportReader'
import { PatientWorkspace } from './PatientWorkspace'
import { NurseWorkspace } from './NurseWorkspace'
import { AdviceCards } from './AdviceCards'
import { HealthJourney, confirmedTrack } from './HealthJourney'
import type { AuthUser, Authorization, Finding, FollowUpAssessment, Health, Patient, Report, Role, Task, Timeline, Track, View } from './types'

const roleNames: Record<Role, string> = { patient: '患者端', family: '子女端', nurse: '护士端' }
const organNames: Record<string, string> = ORGAN_LABELS
const statusNames: Record<string, string> = {
  pending: '待护士核对',
  information_checked: '信息已核对',
  needs_correction: '待修正',
  unreviewed: '未审核',
  queued: '已进入队列',
  association_confirmed: '关联信息已核对',
  manual_entered: '已录入报告',
  patient_submitted: '患者已上传',
  finding_corrected: '护士已修正字段',
  report_meta_corrected: '护士已修正报告名称',
  track_created: '已新建观察轨迹',
}

type Data = {
  health: Health
  patients: Patient[]
  patient: Patient | null
  reports: Report[]
  timeline: Timeline | null
  tasks: Task[]
  authorization: Authorization | null
  followupAssessment: FollowUpAssessment | null
  queue: Report[]
  openTicketsCount: number
}

function Badge({ children, tone = 'teal' }: { children: ReactNode; tone?: string }) {
  return <span className={`badge ${tone}`}>{children}</span>
}

function App() {
  const [user, setUser] = useState<AuthUser | null>(null)
  const [authChecking, setAuthChecking] = useState(true)
  const [view, setView] = useState<View>('home')
  const [,setReturnTaskId]=useState<number|null>(null)
  const [selectedPatientId, setSelectedPatientId] = useState<number | null>(null)
  const [data, setData] = useState<Data | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [selected, setSelected] = useState<Report | null>(null)
  const [dialogTab, setDialogTab] = useState<'patient' | 'original'>('patient')
  const [activeReaderReportId, setActiveReaderReportId] = useState<number | null>(null)
  const [refreshingAssessment, setRefreshingAssessment] = useState(false)
  const [organ, setOrgan] = useState('all')
  const [query, setQuery] = useState('')
  const [mobileMenu, setMobileMenu] = useState(false)
  const [info, setInfo] = useState('')
  const [reviewConfirmed, setReviewConfirmed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [notice, setNotice] = useState('')
  const [agentOpen, setAgentOpen] = useState(false)
  useEffect(() => { setAgentOpen(user?.role === 'family' && window.innerWidth >= 1180) }, [user?.id, user?.role])
  const [patientSearch, setPatientSearch] = useState('')
  const [patientDropdownOpen, setPatientDropdownOpen] = useState(false)
  const pickerRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setPatientDropdownOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [])

  // 护士在报告详情弹窗中直接修正病灶字段的状态
  const [editingFindingId, setEditingFindingId] = useState<number | null>(null)
  const [editDraft, setEditDraft] = useState({
    organ: 'lung',
    location: '',
    finding_type: '',
    size: '',
    source_text: '',
    note: '',
  })
  const [editSaving, setEditSaving] = useState(false)
  const [editError, setEditError] = useState('')
  const [editingReportMeta, setEditingReportMeta] = useState(false)
  const [reportDraft, setReportDraft] = useState({
    title: '',
    exam_date: '',
    institution: '',
    modality: '',
    report_code: '',
    source_text: '',
  })
  const [reportMetaSaving, setReportMetaSaving] = useState(false)
  const [reportMetaError, setReportMetaError] = useState('')

  const logout = useCallback((msg = '') => {
    setToken(null)
    setUser(null)
    setData(null)
    setSelected(null)
    setSelectedPatientId(null)
    setView('home')
    if (msg) setNotice(msg)
  }, [])

  useEffect(() => {
    const token = getToken()
    if (!token) {
      setAuthChecking(false)
      return
    }
    api
      .me()
      .then(me => setUser(me))
      .catch(() => {
        setToken(null)
        setUser(null)
      })
      .finally(() => setAuthChecking(false))
  }, [])

  const refresh = useCallback(
    async (targetPatientId?: number | null) => {
      if (!user) return
      setLoading(true)
      setError('')
      try {
        const [health, patients] = await Promise.all([api.health(), api.patients()])
        const desiredId = targetPatientId ?? selectedPatientId
        const activePatient =
          patients.find(p => p.id === desiredId) ||
          (user.patient_id ? patients.find(p => p.id === user.patient_id) : undefined) ||
          patients[0] ||
          null
        if (activePatient && activePatient.id !== selectedPatientId) {
          setSelectedPatientId(activePatient.id)
        }
        const [reports, timeline, tasks, authorization, followupAssessment, queue, openTickets] = await Promise.all([
          activePatient ? api.reports(activePatient.id) : Promise.resolve([]),
          activePatient ? api.timeline(activePatient.id) : Promise.resolve(null),
          activePatient ? api.tasks(activePatient.id) : Promise.resolve([]),
          activePatient ? api.authorizations(activePatient.id) : Promise.resolve(null),
          activePatient ? api.followupAssessment(activePatient.id).catch(() => null) : Promise.resolve(null),
          user.role === 'nurse' ? api.reviewQueue() : Promise.resolve([]),
          user.role === 'nurse' ? api.nurseTickets('open') : Promise.resolve([]),
        ])
        setData({
          health,
          patients,
          patient: activePatient,
          reports,
          timeline,
          tasks,
          authorization,
          followupAssessment,
          queue,
          openTicketsCount: openTickets.length,
        })
        setSelected(prev => {
          if (!prev) return null
          return reports.find(r => r.id === prev.id) || queue.find(r => r.id === prev.id) || prev
        })
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) {
          logout('登录已过期，请重新登录。')
          return
        }
        setError(e instanceof Error ? e.message : '无法连接后端，请检查服务是否启动。')
      } finally {
        setLoading(false)
      }
    },
    [user, selectedPatientId, logout]
  )

  useEffect(() => {
    if (user) {
      void refresh()
    }
  }, [user, refresh])

  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(''), 5000)
    return () => clearTimeout(timer)
  }, [notice])

  const activePatientId = data?.patient?.id ?? null
  const latestReportId = data?.reports[0]?.id ?? null
  const assessmentTriggerId = data?.followupAssessment?.trigger_report_id ?? null

  useEffect(() => {
    if (!user || view !== 'home' || !activePatientId) return
    if (latestReportId !== null && assessmentTriggerId === latestReportId) return
    let cancelled = false
    api
      .followupAssessment(activePatientId)
      .then(updated => {
        if (!cancelled) {
          setData(prev => (prev && prev.patient?.id === activePatientId ? { ...prev, followupAssessment: updated } : prev))
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [user, view, activePatientId, latestReportId, assessmentTriggerId])

  if (authChecking) {
    return (
      <div className="auth-shell">
        <div className="loading-panel" role="status">
          <LoaderCircle className="spin" />
          <p>正在验证登录状态…</p>
        </div>
      </div>
    )
  }

  if (!user) {
    return (
      <AuthScreen
        onSuccess={loggedIn => {
          setUser(loggedIn)
          setView('home')
          setSelectedPatientId(loggedIn.patient_id)
          setNotice(`欢迎回来，${loggedIn.display_name}（${roleNames[loggedIn.role]}）`)
        }}
      />
    )
  }

  const role = user.role
  const navigate = (target: View) => {
    setView(target)
    setQuery('')
    setOrgan('all')
    setMobileMenu(false)
  }

  const openReport = (report: Report, initialTab?: 'patient' | 'original') => {
    setSelected(report)
    setDialogTab(initialTab ?? (role === 'nurse' ? 'original' : 'patient'))
    setReviewConfirmed(false)
    setSaveError('')
    setEditingFindingId(null)
    setEditError('')
    setEditingReportMeta(false)
    setReportDraft({
      title: report.title,
      exam_date: report.exam_date,
      institution: report.institution,
      modality: report.modality,
      report_code: report.report_code,
      source_text: report.source_text,
    })
    setReportMetaError('')
  }

  const handleRefreshAssessment = async () => {
    if (!data?.patient || refreshingAssessment) return
    setRefreshingAssessment(true)
    try {
      const updated = await api.refreshFollowupAssessment(data.patient.id)
      setData(prev => (prev ? { ...prev, followupAssessment: updated } : prev))
      setNotice('已根据医学知识向量检索重新评估复查建议。')
    } catch (e) {
      setNotice(e instanceof Error ? e.message : '重新评估失败，请稍后重试。')
    } finally {
      setRefreshingAssessment(false)
    }
  }

  const openReportById = async (reportId: number) => {
    const cached = data?.reports.find(item => item.id === reportId) || data?.queue.find(item => item.id === reportId)
    if (cached) {
      openReport(cached)
      return
    }
    try {
      const fetched = await api.report(reportId)
      openReport(fetched)
    } catch {
      setNotice('未能打开关联报告，请刷新后重试。')
    }
  }

  const startEditReportMeta = () => {
    if (!selected) return
    setReportDraft({
      title: selected.title,
      exam_date: selected.exam_date,
      institution: selected.institution,
      modality: selected.modality,
      report_code: selected.report_code,
      source_text: selected.source_text,
    })
    setReportMetaError('')
    setEditingReportMeta(true)
  }

  const saveReportMeta = async () => {
    if (!selected || reportMetaSaving) return
    const title = reportDraft.title.trim()
    const institution = reportDraft.institution.trim()
    const modality = reportDraft.modality.trim()
    const reportCode = reportDraft.report_code.trim()
    const sourceText = reportDraft.source_text.trim()
    if (title.length < 2) {
      setReportMetaError('报告名称至少需要 2 个字。')
      return
    }
    if (institution.length < 2) {
      setReportMetaError('检查机构至少需要 2 个字。')
      return
    }
    if (!reportDraft.exam_date) {
      setReportMetaError('请填写检查日期。')
      return
    }
    if (!modality) {
      setReportMetaError('请填写检查方式。')
      return
    }
    if (!reportCode) {
      setReportMetaError('请填写报告编号。')
      return
    }
    if (!sourceText) {
      setReportMetaError('报告原文不能为空。')
      return
    }
    setReportMetaSaving(true)
    setReportMetaError('')
    try {
      const updated = await api.updateReportMeta(selected.id, {
        title,
        exam_date: reportDraft.exam_date,
        institution,
        modality,
        report_code: reportCode,
        source_text: sourceText,
        note: '护士核对原文后修正报告信息',
      })
      setSelected(updated)
      setEditingReportMeta(false)
      setNotice('报告信息已修改并写入核对审计历史。')
      await refresh()
    } catch (e) {
      setReportMetaError(e instanceof Error ? e.message : '修改报告信息失败，请重试。')
    } finally {
      setReportMetaSaving(false)
    }
  }

  const startEditFinding = (f: Finding) => {
    setEditingFindingId(f.id)
    setEditError('')
    setEditDraft({
      organ: f.organ || 'lung',
      location: f.location,
      finding_type: f.finding_type,
      size: String(f.size_mm),
      source_text: f.source_text,
      note: '护士核对原文后修正 OCR 识别字段',
    })
  }

  const saveEditFinding = async (findingId: number) => {
    if (editSaving) return
    const num = Number(editDraft.size)
    if (!Number.isFinite(num) || num <= 0) {
      setEditError('尺寸需为大于 0 的数字（单位 mm）')
      return
    }
    setEditSaving(true)
    setEditError('')
    try {
      const updated = await api.updateFinding(findingId, {
        organ: editDraft.organ,
        location: editDraft.location.trim(),
        finding_type: editDraft.finding_type.trim(),
        size_mm: num,
        source_text: editDraft.source_text.trim(),
        note: editDraft.note.trim() || '护士核对原文后修正病灶字段',
      })
      setSelected(prev =>
        prev
          ? {
              ...prev,
              findings: prev.findings.map(item => (item.id === findingId ? updated : item)),
            }
          : null
      )
      setEditingFindingId(null)
      setNotice('病灶字段已修正并写入审计历史。')
      await refresh()
    } catch (e) {
      setEditError(e instanceof Error ? e.message : '修正失败，请检查引文和尺寸是否与原文一致。')
    } finally {
      setEditSaving(false)
    }
  }

  const submitReview = async (e: FormEvent) => {
    e.preventDefault()
    if (!selected || saving || !reviewConfirmed) return
    setSaving(true)
    setSaveError('')
    try {
      await api.review(selected.id, 'information_checked', '我已确认信息无误')
      setSelected(null)
      setNotice('报告信息核对已保存；随访计划需另行复核并发布。')
      await refresh()
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : '保存失败，请重试。')
    } finally {
      setSaving(false)
    }
  }

  const commonNav = [
    { id: 'home' as View, label: '健康总览', icon: House },
    { id: 'reports' as View, label: '检查报告', icon: FileText },
    { id: 'timeline' as View, label: '健康时间轴', icon: ChartNoAxesCombined },
    { id: 'tasks' as View, label: '复查待办', icon: CalendarDays },
  ]
  const nav =
    role === 'nurse'
      ? [
          { id: 'home' as View, label: '工作总览', icon: House },
          { id: 'patients' as View, label: '患者档案', icon: Users },
          { id: 'knowledge' as View, label: 'AI知识库', icon: Sparkles },
          { id: 'rules' as View, label: '规则资料库', icon: BookOpen },
        ]
      : role === 'family'
      ? [...commonNav, { id: 'authorization' as View, label: '家庭授权', icon: Users }]
      : [
          { id: 'home' as View, label: '健康总览', icon: House },
          { id: 'reports' as View, label: '我的体检', icon: FileText },
          { id: 'tasks' as View, label: '我的复查', icon: CalendarDays },
          { id: 'timeline' as View, label: '病灶追踪', icon: Activity },
        ]

  const tracks = data?.timeline?.tracks.filter(t => organ === 'all' || t.organ === organ) || []
  const reports =
    data?.reports.filter(
      r =>
        reportMatchesOrgan(r, organ) &&
        `${r.title}${r.exam_date}${r.report_code}`.toLowerCase().includes(query.toLowerCase())
    ) || []
  const totalPoints = data?.timeline?.tracks.reduce((sum, t) => sum + t.points.length, 0) || 0
  const years = data?.reports.map(report => report.exam_date.slice(0, 4)).sort() || []
  const heading =
    ({
      home: role === 'nurse' ? '工作总览' : '健康总览',
      reports: role === 'patient' ? '我的体检' : '检查报告',
      timeline: role === 'patient' ? '病灶追踪' : '健康时间轴',
      tasks: role === 'patient' ? '我的复查' : '复查待办',
      actions: '我的复查',
      authorization: '家庭授权',
      review: '报告审核',
      rules: '规则资料库',
      intake: '上传报告',
      associations: '关联核对',
      tickets: 'AI 待确认',
      knowledge: 'AI知识库',
      patients: '患者档案',
    } as Partial<Record<View, string>>)[view]

  const showAgentDock = (role === 'patient' || role === 'family') && Boolean(data?.patient)
  // 仅在围绕特定患者档案的页面显示患者档案条与搜索切换器，全院全局页面（待审核、AI待确认、知识库、规则库）与上传页隐藏
  const showPatientStrip =
    Boolean(data?.patient) &&
    (role === 'nurse'
      ? view === 'home' || view === 'reports' || view === 'timeline' || view === 'associations'
      : view === 'home' || view === 'reports' || view === 'timeline' || view === 'tasks' || view === 'authorization')

  const filteredPatients = (data?.patients || []).filter(p => {
    const kw = patientSearch.trim().toLowerCase()
    if (!kw) return true
    return p.display_name.toLowerCase().includes(kw) || p.patient_code.toLowerCase().includes(kw)
  })

  return (
    <div className={`app-shell role-${role} ${showAgentDock && agentOpen ? 'with-agent-open' : ''}`}>
      <aside className={`sidebar ${mobileMenu ? 'open' : ''}`}>
        <a
          className="brand"
          href="#"
          onClick={e => {
            e.preventDefault()
            navigate('home')
          }}
          aria-label="影小护首页"
        >
          <span className="brand-symbol">
            <ShieldCheck size={27} />
          </span>
          <span>
            <strong>
              影小护<span className="brand-dot">.</span>
            </strong>
          </span>
        </a>
        <div className="workspace-label">
          {roleNames[role]}工作台 <span>v0.2</span>
        </div>
        <nav aria-label="主导航">
          {nav.map(n => (
            <button key={n.id} className={`nav-item ${view === n.id || (role === 'patient' && view === 'intake' && n.id === 'reports') ? 'active' : ''}`} onClick={() => navigate(n.id)}>
              <n.icon size={20} />
              <span>{n.label}</span>
              {n.id === 'review' && data && data.queue.length > 0 && <span className="nav-count">{data.queue.length}</span>}
              {n.id === 'tickets' && data && data.openTicketsCount > 0 && <span className="nav-count">{data.openTicketsCount}</span>}
            </button>
          ))}
        </nav>
        <div className="sidebar-note">
          <button onClick={() => setInfo('about')}>
            <Info size={14} /> 关于影小护 <ChevronRight size={14} />
          </button>
        </div>
        <div className="sidebar-bottom">
          <span className="status-light" />
          <span>已登录 · {roleNames[role]}</span>
          <span className="version">v0.2.0</span>
        </div>
      </aside>

      {mobileMenu && <button className="menu-backdrop" aria-label="关闭菜单" onClick={() => setMobileMenu(false)} />}

      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <button className="mobile-toggle icon-button" aria-label="展开菜单" onClick={() => setMobileMenu(!mobileMenu)}>
              <Menu size={21} />
            </button>
            <span>{roleNames[role]}</span>
            <ChevronRight size={14} />
            <strong>{view === 'intake' ? '我的体检 / 添加体检' : nav.find(n => n.id === view)?.label}</strong>
          </div>
          <div className="header-actions">
            {role === 'nurse' && (
              <button className="icon-button" aria-label="查看通知" onClick={() => setInfo('notifications')}>
                <Bell size={19} />
                {data && data.queue.length > 0 && <span className="notification-dot" />}
              </button>
            )}
            <div className="header-divider" />
            <span className="avatar small">{user.display_name.slice(0, 1)}</span>
            <span className="account-name">
              {user.display_name}
              <small>
                {roleNames[role]} · {user.username}
              </small>
            </span>
            <button className="button secondary logout-button" onClick={() => logout('已退出登录')}>
              <LogOut size={15} /> 退出
            </button>
          </div>
        </header>

        <main>
          <div className="page-heading">
            <div>
              <h1>{heading}</h1>
            </div>
            <button className="button secondary refresh-button" onClick={() => void refresh()} disabled={loading}>
              <RefreshCw size={16} className={loading ? 'spin' : ''} /> 刷新数据
            </button>
          </div>

          {error ? (
            <div className="error-panel" role="alert">
              <Database size={30} />
              <h2>暂时无法读取健康档案</h2>
              <p>{error}</p>
              <button className="button primary" onClick={() => void refresh()}>
                重新连接
              </button>
            </div>
          ) : !data ? (
            <div className="loading-panel" role="status">
              <LoaderCircle className="spin" />
              <p>正在从本地数据库读取健康档案…</p>
            </div>
          ) : (
            <>
              {showPatientStrip && role !== 'nurse' && data.patient && (
                <section className="patient-strip">
                  <div className="patient-identity">
                    <span className="avatar large">
                      {data.patient.display_name.slice(0, 1)}
                      <span className="avatar-heart">
                        <Heart size={11} fill="currentColor" />
                      </span>
                    </span>
                    <div>
                      <div className="patient-name">
                        <h2>{data.patient.display_name}</h2>
                        <Badge tone="neutral">{data.patient.is_synthetic ? '预置演示档案' : '患者健康档案'}</Badge>
                      </div>
                      <p>
                        {data.patient.sex}
                        <span>·</span>
                        {data.patient.birth_year} 年出生
                      </p>
                    </div>
                  </div>
                  {data.patients.length > 1 ? (
                    <div className="patient-search-picker" ref={pickerRef}>
                      <span className="patient-picker-label">
                        查找/切换患者（共 {data.patients.length} 位）
                      </span>
                      <div className="patient-search-input-wrap">
                        <Search size={15} />
                        <input
                          type="text"
                          aria-label="按姓名或档案编号查找患者"
                          placeholder={`当前：${data.patient.display_name}（${data.patient.patient_code}）· 输入姓名或编号`}
                          value={patientSearch}
                          onFocus={() => setPatientDropdownOpen(true)}
                          onChange={e => {
                            setPatientSearch(e.target.value)
                            setPatientDropdownOpen(true)
                          }}
                          onKeyDown={e => {
                            if (e.key === 'Escape') setPatientDropdownOpen(false)
                          }}
                        />
                        {patientSearch && (
                          <button
                            type="button"
                            className="patient-search-clear"
                            aria-label="清空搜索"
                            onClick={() => {
                              setPatientSearch('')
                              setPatientDropdownOpen(true)
                            }}
                          >
                            <X size={13} />
                          </button>
                        )}
                      </div>
                      {patientDropdownOpen && (
                        <div className="patient-search-dropdown" role="listbox" aria-label="匹配的患者列表">
                          {filteredPatients.length === 0 ? (
                            <div className="patient-search-empty">未找到匹配「{patientSearch}」的患者</div>
                          ) : (
                            filteredPatients.map(p => {
                              const active = p.id === data.patient?.id
                              return (
                                <button
                                  type="button"
                                  role="option"
                                  aria-selected={active}
                                  key={p.id}
                                  className={`patient-search-option ${active ? 'active' : ''}`}
                                  onClick={() => {
                                    setSelectedPatientId(p.id)
                                    setPatientSearch('')
                                    setPatientDropdownOpen(false)
                                    void refresh(p.id)
                                  }}
                                >
                                  <div>
                                    <strong>{p.display_name}</strong>
                                    <small>
                                      {p.patient_code} · {p.sex} · {p.birth_year}年
                                    </small>
                                  </div>
                                  {active && <Check size={15} />}
                                </button>
                              )
                            })
                          )}
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="patient-meta">
                      <strong className="patient-meta-code">{data.patient.patient_code}</strong>
                      <small>档案编号 · 子女绑定</small>
                    </div>
                  )}
                  <button className="text-button" onClick={() => setInfo('patient')}>
                    档案说明 <ChevronRight size={16} />
                  </button>
                </section>
              )}

              {role === 'patient' && view !== 'intake' && (
                <PatientWorkspace patientId={data.patient?.id||0} onRefresh={()=>void refresh()} view={view} reports={data.reports} timeline={data.timeline} tasks={data.tasks}
                  assessment={data.followupAssessment} navigate={navigate}

                  renderTrack={(track, onSelect) => <TimelineChart track={track} onSelect={onSelect} />}
                  onOpenOriginal={report => openReport(report, 'original')} />
              )}

              {role === 'nurse' && (
                <NurseWorkspace
                  view={view}
                  patients={data.patients}
                  patient={data.patient}
                  reports={data.reports}
                  timeline={data.timeline}
                  tasks={data.tasks}
                  queue={data.queue}
                  openTicketsCount={data.openTicketsCount}

                  navigate={navigate}
                  onSelectPatient={id => {
                    setSelectedPatientId(id)
                    void refresh(id)
                  }}
                  onOpenReport={id => void openReportById(id)}
                  refresh={() => void refresh()}
                  renderTrack={track => <TimelineChart track={track} onSelect={id => void openReportById(id)} />}
                />
              )}
              {(['family'] as string[]).includes(role) && <>
              {(view === 'home' || view === 'timeline') && <section className="panel"><HealthJourney reports={data.reports} timeline={data.timeline} tasks={data.tasks} onOpenReport={id=>void openReportById(id)} renderTrack={track=><TimelineChart track={track} onSelect={id=>void openReportById(id)}/>}/></section>}
              {view === 'home' && (
                <>
                  <section className="hero-card">
                    <div className="hero-copy">
                      <h2>
                        {role === 'nurse'
                          ? `待核对报告 ${data.queue.length} 份`
                          : role === 'family'
                          ? '家人健康档案'
                          : '我的健康档案'}
                      </h2>
                      <p>
                        {role === 'nurse'
                          ? '核对原文与病灶字段，维护跨年轨迹。'
                          : role === 'family'
                          ? '查看已绑定家人的报告与复查状态。'
                          : '上传检查报告，查看通俗解读与复查建议。'}
                      </p>
                      <button
                        className="button hero-button"
                        onClick={() => navigate(role === 'nurse' ? 'review' : role === 'patient' ? 'intake' : 'reports')}
                      >
                        {role === 'nurse' ? (
                          <ClipboardCheck size={17} />
                        ) : role === 'patient' ? (
                          <ScanLine size={17} />
                        ) : (
                          <FileText size={17} />
                        )}{' '}
                        {role === 'nurse' ? '进入审核工作台' : role === 'patient' ? '上传新检查报告' : '查看家人报告'}
                      </button>
                    </div>
                    <HealthIllustration />
                  </section>
                  <section className="stat-grid" aria-label="档案概览">
                    {[
                      { label: '当前患者报告', value: data.reports.length, unit: '份', note: '记录每一次检查', icon: FileText, color: 'teal' },
                      {
                        label: '观察记录轨迹',
                        value: data.timeline?.tracks.length || 0,
                        unit: '条',
                        note: '按部位与位置串联',
                        icon: Activity,
                        color: 'blue',
                      },
                      {
                        label: '跨年观察时间点',
                        value: totalPoints,
                        unit: '个',
                        note: years.length ? `覆盖 ${years[0]} — ${years[years.length - 1]} 年` : '等待上传与核对',
                        icon: Layers,
                        color: 'purple',
                      },
                      {
                        label: role === 'nurse' ? '全院待核对报告' : '待人工确认事项',
                        value: role === 'nurse' ? data.queue.length : data.tasks.length,
                        unit: '项',
                        note: '等待人工确认后继续',
                        icon: ClipboardList,
                        color: 'amber',
                      },
                    ].map(s => (
                      <div className="stat-card" key={s.label}>
                        <div>
                          <span>{s.label}</span>
                          <strong>
                            {s.value}
                            <small>{s.unit}</small>
                          </strong>
                          <p>{s.note}</p>
                        </div>
                        <span className={`stat-icon ${s.color}`}>
                          <s.icon size={22} />
                        </span>
                      </div>
                    ))}
                  </section>
                </>
              )}

              {role === 'family' && data.authorization && (view === 'home' || view === 'authorization') && (
                <AuthorizationCard authorization={data.authorization} expanded={view === 'authorization'} />
              )}

              {role === 'family' && view === 'home' && (
                <FollowUpAssessmentCard
                  assessment={data.followupAssessment}
                  role={role}
                  hasPendingReports={data.reports.some(r => r.review_status !== 'information_checked')}
                  refreshing={refreshingAssessment}
                  onRefresh={() => void handleRefreshAssessment()}
                  onOpenRules={() => setInfo('rules')}
                />
              )}

              {(view === 'home' || view === 'timeline') && role !== 'family' && (
                <div className="dashboard-grid">
                  <section className="panel timeline-panel">
                      <div className="panel-heading">
                        <div>
                          <h2>
                            <span className="section-accent" />
                            健康时间轴
                          </h2>
                        </div>
                        <Badge tone="neutral">尺寸记录</Badge>
                      </div>
                    <div className="organ-tabs">
                      {Object.entries(organNames).map(([id, label]) => (
                        <button key={id} className={organ === id ? 'selected' : ''} onClick={() => setOrgan(id)}>
                          {label}
                        </button>
                      ))}
                    </div>
                    {tracks.length ? (
                      tracks.map(track => (
                        <TimelineChart
                          key={track.id}
                          track={track}
                          onSelect={id => {
                            const r = data.reports.find(item => item.id === id)
                            if (r) openReport(r)
                          }}
                        />
                      ))
                    ) : (
                      <EmptyState
                        text="该部位暂无观察轨迹"
                        detail={
                          role === 'patient'
                            ? '上传检查报告并由护士核对建轨后，时间轴会自动展示尺寸变化。'
                            : '请先在「报告审核」与「关联核对」中核对报告并新建或加入轨迹。'
                        }
                      />
                    )}
                    {data.timeline && (
                      <div className="panel-footnote">
                        <Info size={15} />
                        {data.timeline.disclaimer}
                      </div>
                    )}
                  </section>
                  <aside className="right-stack">
                    <FollowUpAssessmentCard
                      assessment={data.followupAssessment}
                      role={role}
                      hasPendingReports={data.reports.some(r => r.review_status !== 'information_checked')}
                      refreshing={refreshingAssessment}
                      onRefresh={() => void handleRefreshAssessment()}
                      onOpenRules={() => (role === 'nurse' ? navigate('rules') : setInfo('rules'))}
                    />
                  </aside>
                </div>
              )}

              {view === 'reports' && role !== 'nurse' && (
                <section className="patient-reports-hub">
                  <div className="patient-reports-top">
                    <HandDrawnBodyMap
                      reports={data.reports}
                      selectedOrgan={organ}
                      onSelectOrgan={nextOrgan => {
                        setOrgan(nextOrgan)
                        const nextList = data.reports.filter(r => reportMatchesOrgan(r, nextOrgan))
                        setActiveReaderReportId(nextList[0]?.id ?? null)
                      }}
                      organStatuses={data.followupAssessment?.organ_statuses}
                    />
                    <div className="panel bodymap-reports-panel">
                      <div className="panel-heading">
                        <div>
                          <h2>
                            <span className="section-accent" />
                            {organ === 'all' ? '全部器官检查报告' : `${organNames[organ]}相关报告`}
                          </h2>
                          <p>点击下方任意一份报告，即可查看影小护基于自身记忆生成的通俗对照版</p>
                        </div>
                        {role === 'patient' && (
                          <button className="button primary" onClick={() => navigate('intake')}>
                            <Upload size={16} /> 上传检查报告
                          </button>
                        )}
                      </div>
                      <div className="report-filters">
                        <label className="search-field">
                          <Search size={17} />
                          <input
                            aria-label="搜索报告"
                            placeholder="搜索报告名称、年份或编号"
                            value={query}
                            onChange={e => setQuery(e.target.value)}
                          />
                        </label>
                        <span>{reports.length} 份关联报告</span>
                      </div>
                      <div className="bodymap-report-cards">
                        {reports.length ? (
                          reports.map(r => {
                            const activeId =
                              activeReaderReportId && reports.some(item => item.id === activeReaderReportId)
                                ? activeReaderReportId
                                : reports[0]?.id
                            const isSelected = r.id === activeId
                            return (
                              <button
                                key={r.id}
                                type="button"
                                className={`bodymap-report-item ${isSelected ? 'active' : ''}`}
                                onClick={() => setActiveReaderReportId(r.id)}
                              >
                                <div className="bodymap-report-item-top">
                                  <strong>{r.title}</strong>
                                  <Badge tone={r.review_status === 'information_checked' ? 'teal' : 'amber'}>
                                    {statusNames[r.review_status] || r.review_status}
                                  </Badge>
                                </div>
                                <p>
                                  {r.exam_date} · {r.modality} · {r.institution}
                                </p>
                                <div className="bodymap-report-findings">
                                  {r.findings.map(f => (
                                    <span key={f.id}>
                                      {organNames[f.organ] || f.organ} · {f.location} {f.size_mm}mm
                                    </span>
                                  ))}
                                </div>
                              </button>
                            )
                          })
                        ) : (
                          <EmptyState
                            text={organ === 'all' ? '暂无检查报告' : `${organNames[organ]}暂无关联检查报告`}
                            detail={
                              organ === 'all'
                                ? '点击上方「上传检查报告」拍照或上传 PDF。'
                                : '可点击人体图中的其他器官，或点击「全部部位」查看全部报告。'
                            }
                          />
                        )}
                      </div>
                    </div>
                  </div>
                  {(() => {
                    const activeReport =
                      reports.find(item => item.id === activeReaderReportId) || reports[0] || null
                    if (!activeReport) return null
                    return (
                      <section className="panel">
                        <PatientReportReader
                          report={activeReport}
                          onOpenOriginalDialog={() => openReport(activeReport, 'original')}
                          onTicketCreated={id => setNotice(`已向护理团队发起核实工单 #${id}，核实后会同步更新。`)}
                        />
                      </section>
                    )
                  })()}
                </section>
              )}

              {(view === 'home' || (view === 'reports' && role === 'nurse')) && (
                <section className="panel report-panel">
                  <div className="panel-heading">
                    <div>
                      <h2>
                        <span className="section-accent" />
                        {view === 'home' ? '最近检查报告' : '检查报告档案'}
                      </h2>
                      <p>来源可追溯，历年可回看</p>
                    </div>
                    {view === 'home' ? (
                      <button className="text-button" onClick={() => navigate('reports')}>
                        {role === 'nurse' ? '全部报告' : '器官导览与通俗解读'} <ChevronRight size={16} />
                      </button>
                    ) : null}
                  </div>
                  {view === 'reports' && (
                    <div className="report-filters">
                      <label className="search-field">
                        <Search size={17} />
                        <input
                          aria-label="搜索报告"
                          placeholder="搜索报告名称、年份或编号"
                          value={query}
                          onChange={e => setQuery(e.target.value)}
                        />
                      </label>
                      <label className="select-wrapper">
                        <select aria-label="筛选报告部位" value={organ} onChange={e => setOrgan(e.target.value)}>
                          {Object.entries(organNames).map(([id, label]) => (
                            <option key={id} value={id}>
                              {label}
                            </option>
                          ))}
                        </select>
                        <ChevronDown size={15} />
                      </label>
                      <span>{reports.length} 份报告</span>
                    </div>
                  )}
                  <div className="report-list">
                    {reports.length ? (
                      reports.map(r => <ReportRow key={r.id} report={r} onClick={() => openReport(r)} />)
                    ) : (
                      <EmptyState
                        text="暂无检查报告"
                        detail={role === 'patient' ? '点击上方「上传检查报告」拍照或上传 PDF。' : '试试其他年份、报告编号或切换患者。'}
                      />
                    )}
                  </div>
                </section>
              )}

              {(view === 'tasks' || view === 'home') && data.patient && <AdviceCards key={data.patient.id} role="family" patientId={data.patient.id} reports={data.reports} onChanged={()=>void refresh()} onOpenReport={id=>void openReportById(id)}/>}

              {view === 'review' && role === 'nurse' && (
                <section className="panel">
                  <div className="panel-heading">
                    <div>
                      <h2>
                        <span className="section-accent" />
                        全院待审核报告
                      </h2>
                      <p>核对患者上传的 OCR 原文与结构化病灶字段，支持直接修正识别偏差</p>
                    </div>
                    <Badge tone="amber">{data.queue.length} 份待处理</Badge>
                  </div>
                  <div className="notice-box">
                    <Info size={17} />
                    <p>「信息已核对」仅表示报告文字与尺寸核对无误，不会自动批准医学规则或生成随访计划。</p>
                  </div>
                  {data.queue.length ? (
                    data.queue.map(r => <ReportRow key={r.id} report={r} showPatient onClick={() => openReport(r)} />)
                  ) : (
                    <EmptyState text="当前没有待核对报告" detail="患者上传新报告后会自动出现在此队列。" />
                  )}
                </section>
              )}

              {view === 'rules' && role === 'nurse' && <RuleLibrary onGoToTickets={() => navigate('tickets')} />}

              {view === 'tickets' && role === 'nurse' && (
                <NurseTicketInbox
                  onResolved={() => void refresh()}
                  onOpenReport={id => void openReportById(id)}
                />
              )}

              {view === 'knowledge' && role === 'nurse' && (
                <NurseKnowledgeAndMemory onGoToTickets={() => navigate('tickets')} />
              )}
              </>}

              {view === 'intake' && role === 'patient' && data.patient && (
                <ExaminationIntake patientId={data.patient.id} onCreated={()=>{navigate('reports');setReturnTaskId(null);setNotice('体检已保存，多份报告与连续页面已归档，等待护士核对。');void refresh()}}/>

              )}

              {view === 'associations' && role === 'nurse' && data.patient && (
                <AutoTracking key={data.patient.id} patientId={data.patient.id} reports={data.reports} timeline={data.timeline} onChanged={()=>void refresh()} onOpenReport={id=>void openReportById(id)} renderTrack={track=><TimelineChart track={track} onSelect={id=>void openReportById(id)}/>}/>
              )}

              <footer className="page-footer">
                <span>
                  <ShieldCheck size={15} /> 影小护
                </span>
                <span className="api-state">
                  <span className="status-light" /> API 已连接
                </span>
              </footer>
            </>
          )}
        </main>
      </div>

      {showAgentDock && data?.patient && (
        <AgentChatDrawer
          patientId={data.patient.id}
          patientName={data.patient.display_name}
          role={role}
          currentView={view}
          focusedReportId={selected?.id ?? null}
          open={agentOpen}
          onToggle={setAgentOpen}
          onOpenReport={id => void openReportById(id)}
        />
      )}

      {notice && (
        <div className="toast" role="status">
          <Check size={18} />
          {notice}
        </div>
      )}

      {selected && (
        <Dialog title={role === 'nurse' ? '报告详情与来源证据' : '检查报告查看'} onClose={() => setSelected(null)} wide>
          {role !== 'nurse' && (
            <div className="dialog-mode-tabs" role="tablist" aria-label="报告查看模式">
              <button
                type="button"
                role="tab"
                aria-selected={dialogTab === 'patient'}
                className={dialogTab === 'patient' ? 'active' : ''}
                onClick={() => setDialogTab('patient')}
              >
                <Sparkles size={15} /> 患者观看版（通俗对照）
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={dialogTab === 'original'}
                className={dialogTab === 'original' ? 'active' : ''}
                onClick={() => setDialogTab('original')}
              >
                <FileText size={15} /> 原报告与核对证据
              </button>
            </div>
          )}

          {role !== 'nurse' && dialogTab === 'patient' ? (
            <PatientReportReader
              report={selected}
              onTicketCreated={id => setNotice(`已向护理团队发起核实工单 #${id}，核实后会同步更新。`)}
            />
          ) : (
            <>
              <div className="detail-title">
            <div>
              {selected.patient_name && (
                <Badge tone="neutral">
                  患者：{selected.patient_name}（{selected.patient_code}）
                </Badge>
              )}
              <div className="detail-title-row">
                <h2>{selected.title}</h2>
                {role === 'nurse' && !editingReportMeta && (
                  <button
                    type="button"
                    className="text-button"
                    onClick={startEditReportMeta}
                  >
                    <Edit3 size={14} /> 编辑报告信息
                  </button>
                )}
              </div>
              <p>
                {selected.exam_date} · {selected.institution} · {selected.modality} · {selected.report_code}
              </p>
            </div>
            <Badge tone={selected.review_status === 'information_checked' ? 'teal' : 'amber'}>
              {statusNames[selected.review_status] || selected.review_status}
            </Badge>
          </div>

          {role === 'nurse' && editingReportMeta && (
            <div className="finding-edit-form">
              <div className="form-grid">
                <label className="form-span-2">
                  报告名称
                  <input
                    aria-label="修改报告名称"
                    maxLength={120}
                    value={reportDraft.title}
                    onChange={e => setReportDraft({ ...reportDraft, title: e.target.value })}
                    placeholder="例如 低剂量胸部CT平扫+薄层扫描"
                  />
                </label>
                <label>
                  检查日期
                  <input
                    type="date"
                    aria-label="修改检查日期"
                    value={reportDraft.exam_date}
                    onChange={e => setReportDraft({ ...reportDraft, exam_date: e.target.value })}
                  />
                </label>
                <label>
                  检查方式
                  <input
                    aria-label="修改检查方式"
                    maxLength={40}
                    value={reportDraft.modality}
                    onChange={e => setReportDraft({ ...reportDraft, modality: e.target.value })}
                    placeholder="例如 CT / B超 / MRI"
                  />
                </label>
                <label>
                  检查机构
                  <input
                    aria-label="修改检查机构"
                    maxLength={120}
                    value={reportDraft.institution}
                    onChange={e => setReportDraft({ ...reportDraft, institution: e.target.value })}
                  />
                </label>
                <label>
                  报告编号
                  <input
                    aria-label="修改报告编号"
                    maxLength={60}
                    value={reportDraft.report_code}
                    onChange={e => setReportDraft({ ...reportDraft, report_code: e.target.value })}
                  />
                </label>
                <label className="form-span-2">
                  报告原文（OCR / 录入文字）
                  <textarea
                    rows={5}
                    aria-label="修改报告原文"
                    value={reportDraft.source_text}
                    onChange={e => setReportDraft({ ...reportDraft, source_text: e.target.value })}
                  />
                </label>
              </div>
              {reportMetaError && (
                <p className="form-error" role="alert">
                  {reportMetaError}
                </p>
              )}
              <div className="finding-edit-actions">
                <button
                  type="button"
                  className="button secondary"
                  disabled={reportMetaSaving}
                  onClick={() => {
                    setEditingReportMeta(false)
                    setReportMetaError('')
                  }}
                >
                  取消
                </button>
                <button
                  type="button"
                  className="button primary"
                  disabled={reportMetaSaving}
                  onClick={() => void saveReportMeta()}
                >
                  {reportMetaSaving ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />} 保存报告信息
                </button>
              </div>
            </div>
          )}

          <ReportMediaPanel report={selected} isNurse={role === 'nurse'} />

          <div className="detail-title-row">
            <h3 className="detail-label">报告原文（OCR / 录入文字）</h3>
            {role === 'nurse' && !editingReportMeta && (
              <button type="button" className="text-button" onClick={startEditReportMeta}>
                <Edit3 size={14} /> 修正原文
              </button>
            )}
          </div>
          <blockquote>{selected.source_text}</blockquote>

          <h3 className="detail-label">病灶观察字段</h3>
          {selected.findings.map(f => (
            <div className="finding-detail" key={f.id}>
              <div className="finding-data">
                <span>
                  部位<strong>{organNames[f.organ] || f.organ}</strong>
                </span>
                <span>
                  位置<strong>{f.location}</strong>
                </span>
                <span>
                  类型<strong>{f.finding_type}</strong>
                </span>
                <span>
                  报告尺寸<strong>{f.size_mm} mm</strong>
                </span>
                {role === 'nurse' && editingFindingId !== f.id && (
                  <button className="text-button" type="button" onClick={() => startEditFinding(f)}>
                    <Edit3 size={14} /> 修正字段
                  </button>
                )}
              </div>

              {role === 'nurse' && editingFindingId === f.id && (
                <div className="finding-edit-form">
                  <div className="form-grid">
                    <label>
                      部位
                      <select
                        value={editDraft.organ}
                        onChange={e =>
                          setEditDraft({ ...editDraft, organ: e.target.value })
                        }
                      >
                        {FINDING_ORGAN_OPTIONS.map(opt => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      病灶类型
                      <input
                        value={editDraft.finding_type}
                        onChange={e => setEditDraft({ ...editDraft, finding_type: e.target.value })}
                      />
                    </label>
                    <label>
                      位置
                      <input
                        value={editDraft.location}
                        onChange={e => setEditDraft({ ...editDraft, location: e.target.value })}
                      />
                    </label>
                    <label>
                      尺寸（mm）
                      <input
                        type="number"
                        step="any"
                        min="0.01"
                        max="1000"
                        value={editDraft.size}
                        onChange={e => setEditDraft({ ...editDraft, size: e.target.value })}
                      />
                    </label>
                    <label className="form-span-2">
                      原文引文（须逐字存在于上方原文）
                      <textarea
                        rows={2}
                        value={editDraft.source_text}
                        onChange={e => setEditDraft({ ...editDraft, source_text: e.target.value })}
                      />
                    </label>
                    <label className="form-span-2">
                      修正说明
                      <input
                        value={editDraft.note}
                        onChange={e => setEditDraft({ ...editDraft, note: e.target.value })}
                      />
                    </label>
                  </div>
                  {editError && (
                    <p className="form-error" role="alert">
                      {editError}
                    </p>
                  )}
                  <div className="finding-edit-actions">
                    <button className="button secondary" type="button" disabled={editSaving} onClick={() => setEditingFindingId(null)}>
                      取消
                    </button>
                    <button className="button primary" type="button" disabled={editSaving} onClick={() => void saveEditFinding(f.id)}>
                      {editSaving ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />} 保存修正
                    </button>
                  </div>
                </div>
              )}

              <div className="evidence-quote">
                <Link2 size={16} />
                <span>原文证据：{String(f.evidence.quote || f.source_text)}</span>
              </div>
              <p className="muted">
                来源：{String(f.evidence.locator || `第 ${f.evidence.page || 1} 页`)} · {selected.parser_version}
              </p>
              {f.assessments.map(a => (
                <div className="assessment-line" key={a.id}>
                  <Badge tone="amber">规则未审核</Badge>
                  <span>{a.summary}</span>
                  <small>{a.rule_version}</small>
                </div>
              ))}
            </div>
          ))}

          <h3 className="detail-label">
            流转与核对记录 <span>({selected.reviews.length})</span>
          </h3>
          {selected.reviews.length ? (
            selected.reviews.map(r => (
              <div className="review-record" key={r.id}>
                <ClipboardCheck size={17} />
                <div>
                  <strong>{statusNames[r.action] || r.action}</strong>
                  <p>{r.note}</p>
                  <small>
                    {new Date(r.created_at.endsWith('Z') ? r.created_at : `${r.created_at}Z`).toLocaleString('zh-CN')} ·{' '}
                    {r.reviewer_name || '系统记录'}
                  </small>
                </div>
              </div>
            ))
          ) : (
            <p className="muted">尚无人工信息核对记录。</p>
          )}

          {role === 'nurse' && (
            <form className="review-form" onSubmit={e => void submitReview(e)}>
              <h3>新增信息核对记录</h3>
              <p>核对原文、病灶字段和自动关联后勾选确认；唯一匹配的病灶将一并确认，疑点可到「病灶追踪」更正。</p>
              <div className="review-actions">
                <label>
                  <input
                    type="checkbox"
                    checked={reviewConfirmed}
                    onChange={e => setReviewConfirmed(e.target.checked)}
                  />{' '}
                  我已确认信息无误
                </label>
              </div>
              {saveError && (
                <p role="alert" className="form-error">
                  {saveError}
                </p>
              )}
              <button className="button primary" disabled={saving || !reviewConfirmed}>
                {saving ? <LoaderCircle className="spin" size={17} /> : <ClipboardCheck size={17} />}
                保存核对记录
              </button>
            </form>
          )}
            </>
          )}
        </Dialog>
      )}

      {info && (
        <Dialog
          title={
            {
              about: '关于影小护',
              notifications: '工作台通知',
              patient: '患者健康档案',
              rules: '医学规则与审核边界',
            }[info] || '说明'
          }
          onClose={() => setInfo('')}
        >
          <div className="info-content">
            {info === 'about' ? (
              <>
                <span className="info-symbol">
                  <HeartHandshake size={36} />
                </span>
                <h2>让每一次关怀，有迹可循</h2>
                <p>影小护面向肺、肝、乳腺、甲状腺四类病灶，连接患者报告上传、护士信息核对与跨年健康时间轴。</p>
                <p>当前支持三端独立登录、患者端本地 OCR/PDF 扫描上传、护士端字段修正与跨年轨迹管理；医学规则仍处于未审核禁用状态。</p>
              </>
            ) : info === 'notifications' ? (
              <>
                <ClipboardList size={30} />
                <h2>待处理事项</h2>
                <p>当前全院有 {data?.queue.length || 0} 份患者报告等待信息核对。</p>
                <button
                  className="button primary"
                  onClick={() => {
                    setInfo('')
                    navigate('review')
                  }}
                >
                  前往审核队列
                </button>
              </>
            ) : info === 'patient' && data?.patient ? (
              <>
                <Badge tone="neutral">{data.patient.is_synthetic ? '预置演示档案' : '注册患者档案'}</Badge>
                <h2>
                  {data.patient.display_name} · {data.patient.patient_code}
                </h2>
                <p>家属注册子女端时，输入档案编号「{data.patient.patient_code}」即可建立只读绑定，同步查看历年检查报告与健康时间轴。</p>
                <p>所有数据存储于本地 SQLite 数据库；医学规则尚未启用，界面展示不代替医生诊断。</p>
              </>
            ) : (
              <>
                <Badge tone="amber">全部医学规则未审核</Badge>
                <h2>当前只呈现观察记录</h2>
                <p>尺寸变化是对报告字段的算术比较，不是诊断。没有启用任何风险阈值、风险分级或复查间隔。</p>
                <p>护士的信息核对仅确保报告字段与原文一致，不会自动发布临床建议。</p>
              </>
            )}
          </div>
        </Dialog>
      )}
    </div>
  )
}

function FollowUpAssessmentCard({
  assessment,
  role,
  hasPendingReports,
  refreshing,
  onRefresh,
  onOpenRules,
}: {
  assessment: FollowUpAssessment | null
  role: Role
  hasPendingReports: boolean
  refreshing: boolean
  onRefresh: () => void
  onOpenRules: () => void
}) {
  const colorMeta: Record<string, { label: string; short: string; cls: string }> = {
    red: { label: '🔴 红色 · 建议尽快线下评估', short: '🔴红', cls: 'tier-high color-red' },
    yellow: { label: '🟡 黄色 · 建议缩短间隔复查', short: '🟡黄', cls: 'tier-moderate color-yellow' },
    blue: { label: '🔵 蓝色 · 常规年度随访', short: '🔵蓝', cls: 'tier-blue color-blue' },
    green: { label: '🟢 绿色 · 阴性/明确良性', short: '🟢绿', cls: 'tier-low color-green' },
    unclassified: { label: '⚪ 待人工核实信息', short: '⚪待核', cls: 'tier-uncertain color-unclassified' },
  }
  const tierFallbackColor: Record<string, string> = {
    high: 'red',
    moderate: 'yellow',
    low: 'blue',
    uncertain: 'unclassified',
  }
  const modeLabelMap: Record<string, string> = {
    embedding_llm: 'Embedding 向量检索 + AI 精判',
    embedding_hybrid: 'Embedding 向量混合检索',
    local_hybrid_llm: '本地混合检索 + AI 精判',
    local_hybrid: '本地混合检索',
  }

  if (!assessment) {
    return (
      <section className="panel risk-card">
        <div className="panel-heading">
          <h2>{role === 'nurse' ? 'AI 知识检索复查研判' : 'AI 复查评估面板'}</h2>
          <span className="small-icon amber">
            <ShieldCheck size={19} />
          </span>
        </div>
        <Badge tone="amber">等待评估</Badge>
        <h3>暂未生成复查研判</h3>
        <p>上传检查报告后，影小护会自动通过医学知识向量检索为您评估四级颜色分级、复查紧迫度与参考周期。</p>
      </section>
    )
  }

  const resolvedColor = assessment.color_level || tierFallbackColor[assessment.risk_tier] || 'unclassified'
  const meta = colorMeta[resolvedColor] || colorMeta.unclassified
  const organList = Object.values(assessment.organ_statuses || {})
  const modeLabel = modeLabelMap[assessment.retrieval_mode || ''] || '新报告自动更新'

  return (
    <section className={`panel risk-card followup-card ${meta.cls}`}>
      <div className="panel-heading">
        <h2>{role === 'nurse' ? 'AI 向量检索复查研判' : 'AI 复查评估面板'}</h2>
        <button
          type="button"
          className="icon-button"
          title="重新通过知识向量检索评估"
          aria-label="重新通过知识向量检索评估"
          onClick={onRefresh}
          disabled={refreshing}
        >
          <RefreshCw size={15} className={refreshing ? 'spin' : ''} />
        </button>
      </div>
      <div className="followup-badge-row">
        <span className={`followup-tier-pill ${meta.cls}`}>{meta.label}</span>
        <span className="followup-auto-tag">{modeLabel}</span>
      </div>
      <h3>{assessment.headline}</h3>
      <p>{assessment.summary}</p>
      {assessment.recommended_interval && (
        <div className="followup-interval-box">
          <strong>参考复查频率：</strong>
          <span>{assessment.recommended_interval}</span>
        </div>
      )}
      {assessment.recommended_action && (
        <div className="followup-action-box">
          <strong>下一步建议：</strong>
          <span>{assessment.recommended_action}</span>
        </div>
      )}

      {assessment.matched_rules.length > 0 && (
        <div className="followup-rules-wrap">
          <span className="followup-sub-label">检索命中的知识与指南依据</span>
          <div className="followup-rule-chips">
            {assessment.matched_rules.slice(0, 4).map(r => (
              <span key={r.rule_id} className={`followup-rule-chip ${r.severity}`} title={r.reason}>
                {r.source_layer && (
                  <em className={`followup-chip-layer layer-${r.source_layer.toLowerCase()}`}>
                    {r.source_layer === 'L3' ? 'L3本院' : r.source_layer === 'L4' ? 'L4指南' : '安全'}
                  </em>
                )}
                {r.color_level && colorMeta[r.color_level] && (
                  <span className={`color-pill-mini color-pill-${r.color_level}`}>{colorMeta[r.color_level].short}</span>
                )}
                <b>{r.rule_id}</b> {r.title}
                {typeof r.score === 'number' && r.source_layer !== 'SAFETY' && (
                  <small className="followup-chip-score">
                    {r.used_dense_embedding && typeof r.semantic_score === 'number'
                      ? `向量 ${r.semantic_score.toFixed(2)}`
                      : `匹配 ${r.score.toFixed(2)}`}
                  </small>
                )}
              </span>
            ))}
          </div>
        </div>
      )}

      {organList.length > 0 && (
        <div className="followup-organ-list">
          {organList.map(item => {
            const itemColor = item.color_level || tierFallbackColor[item.risk_tier] || 'unclassified'
            const itemMeta = colorMeta[itemColor] || colorMeta.unclassified
            return (
              <div key={item.organ} className="mini-row">
                <span>
                  <span className={`color-pill-mini color-pill-${itemColor}`} style={{ marginRight: 6 }}>
                    {itemMeta.short}
                  </span>
                  {item.organ_cn}最新记录
                </span>
                <strong>
                  {item.latest_size_mm} mm
                  {item.delta_mm !== null ? ` (${item.delta_mm >= 0 ? '+' : ''}${item.delta_mm}mm)` : ''}
                </strong>
              </div>
            )
          })}
        </div>
      )}

      {assessment.unknown_gaps.length > 0 && (
        <div className="followup-gap-alert">
          <Info size={14} />
          <span>
            遇到 {assessment.unknown_gaps.length} 项知识盲区或待核实信息，已自动转请护士核实并沉淀 L3 向量库
            {assessment.ticket_ids.length > 0 ? `（工单 ${assessment.ticket_ids.map(id => `#${id}`).join('、')}）` : ''}。
          </span>
        </div>
      )}

      <div className="risk-divider" />
      <div className="mini-row">
        <span>报告核对</span>
        <strong>{hasPendingReports ? '有待核对报告' : '全部已核对'}</strong>
      </div>
      <div className="mini-row">
        <span>更新于</span>
        <strong>
          {new Date(assessment.created_at.endsWith('Z') ? assessment.created_at : `${assessment.created_at}Z`).toLocaleString('zh-CN', {
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
          })}
        </strong>
      </div>
      <button className="text-button" onClick={onOpenRules}>
        {role === 'nurse' ? '查看规则与知识依据' : '查看评估依据与边界'} <ChevronRight size={15} />
      </button>
    </section>
  )
}

function ReportRow({
  report: r,
  showPatient = false,
  onClick,
}: {
  report: Report
  showPatient?: boolean
  onClick: () => void
}) {
  const hasOriginal = Boolean(
    r.evidence?.original_file && typeof r.evidence.original_file === 'object' && 'file_url' in r.evidence.original_file
  )
  const figureCount = Array.isArray(r.evidence?.figures) ? r.evidence.figures.length : 0
  const ocrMinConf =
    typeof r.evidence?.ocr_min_confidence === 'number' ? r.evidence.ocr_min_confidence : null
  const isLowConf = Boolean(r.evidence?.ocr_executed) && ocrMinConf !== null && ocrMinConf < 0.85

  return (
    <button className="report-row" onClick={onClick}>
      <span className="report-file">
        <FileText size={24} />
        <small>{r.modality}</small>
      </span>
      <div className="report-row-title">
        <h3>
          {r.title}
          {showPatient && r.patient_name && (
            <Badge tone="neutral">
              {r.patient_name} · {r.patient_code}
            </Badge>
          )}
        </h3>
        <p>
          {r.institution}
          <span>·</span>
          {r.report_code}
          {hasOriginal && <span className="report-attach-pill">含原件</span>}
          {figureCount > 0 && <span className="report-attach-pill fig">附图 {figureCount} 张</span>}
          {isLowConf && ocrMinConf !== null && (
            <span className="report-attach-pill warn">OCR {(ocrMinConf * 100).toFixed(0)}% · 重点核对</span>
          )}
        </p>
      </div>
      <span className="report-date">{r.exam_date}</span>
      <span className="report-size">
        {r.findings.map(f => `${f.size_mm} mm`).join(' / ')}
        <small>报告记录尺寸</small>
      </span>
      <Badge tone={r.review_status === 'information_checked' ? 'teal' : 'amber'}>
        {statusNames[r.review_status] || r.review_status}
      </Badge>
      <ChevronRight className="report-chevron" size={18} />
    </button>
  )
}

function TimelineChart({ track, onSelect }: { track: Track; onSelect: (id: number) => void }) {
  const [active, setActive] = useState<number | null>(null)
  const points = confirmedTrack(track).points
  const max = Math.max(20, ...points.map(p => p.size_mm))
  const y = (size: number) => 168 - (size / max) * 126
  const x = (i: number) => (points.length === 1 ? 326 : 86 + i * (480 / (points.length - 1)))
  const coords = points.map((p, i) => `${x(i)},${y(p.size_mm)}`).join(' ')
  return (
    <div className="track">
      <div className="track-heading">
        <div className="track-title">
          <span className="lung-icon">
            <Activity size={22} />
          </span>
          <div>
            <h3>
              {track.location} <span>观察记录</span>
            </h3>
            <p>
              {track.label} ·{' '}
              {points.some(point => point.link_review_status === 'association_confirmed')
                ? '已含护士核对确认记录'
                : '初始预设关联，待核对'}
            </p>
          </div>
        </div>
        <span className="chart-legend">
          <span /> 尺寸 (mm)
        </span>
      </div>
      <div className="chart-container">
        <svg
          viewBox="0 0 650 220"
          role="img"
          aria-label={`历次病灶尺寸：${points.map(p => `${p.exam_date.slice(0, 4)}年${p.size_mm}毫米`).join('，')}`}
        >
          <defs>
            <linearGradient id={`area-${track.id}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#20a7a0" stopOpacity=".18" />
              <stop offset="100%" stopColor="#20a7a0" stopOpacity="0" />
            </linearGradient>
          </defs>
          {[0, max / 2, max].map(t => (
            <g key={t}>
              <line x1="48" y1={y(t)} x2="618" y2={y(t)} stroke="#e7eeee" strokeDasharray="4 5" />
              <text x="34" y={y(t) + 5} textAnchor="end" fill="#92a0a4" fontSize="12">
                {t}
              </text>
            </g>
          ))}
          {points.length > 1 && (
            <>
              <polygon points={`${x(0)},168 ${coords} ${x(points.length - 1)},168`} fill={`url(#area-${track.id})`} />
              <polyline points={coords} fill="none" stroke="#159b95" strokeWidth="3" strokeLinejoin="round" />
            </>
          )}
          {points.map((p, i) => (
            <g key={p.finding_id}>
              <line x1={x(i)} x2={x(i)} y1={y(p.size_mm) + 8} y2="168" stroke="#bbdeda" strokeDasharray="3 5" />
              <circle cx={x(i)} cy={y(p.size_mm)} r="8" fill="#fff" stroke="#159b95" strokeWidth="3" />
              <text x={x(i)} y={y(p.size_mm) - 19} textAnchor="middle" fill="#147a78" fontWeight="650" fontSize="17">
                {p.size_mm}
                <tspan fontSize="12" dx="4">
                  mm
                </tspan>
              </text>
              <text x={x(i)} y="204" textAnchor="middle" fill="#64787c" fontSize="13">
                {p.exam_date.slice(0, 4)} 年
              </text>
            </g>
          ))}
        </svg>
      </div>
      <div className="timepoint-grid">
        {points.map((p, i) => (
          <button
            key={p.finding_id}
            className={`timepoint ${active === i ? 'active' : ''}`}
            onClick={() => {
              setActive(i)
              onSelect(p.report_id)
            }}
          >
            <span className="timepoint-date">
              <span />
              {p.exam_date.replaceAll('-', '.')}
            </span>
            <strong>
              {p.size_mm} <small>mm</small>
            </strong>
            <span className="delta">
              {p.delta_mm === null ? '首次观察记录' : `较上次 ${p.delta_mm >= 0 ? '+' : ''}${p.delta_mm} mm`}
            </span>
            <span className={`timepoint-association ${p.link_review_status === 'association_confirmed' ? 'confirmed' : ''}`}>
              {p.link_review_status === 'association_confirmed' ? '护士已核对关联' : '预设关联待核对'}
            </span>
            <span className="timepoint-link">
              查看原文 <ChevronRight size={12} />
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}

function AuthorizationCard({ authorization, expanded }: { authorization: Authorization; expanded: boolean }) {
  return (
    <section className="authorization-card">
      <span className="authorization-icon">
        <Users size={27} />
      </span>
      <div>
        <h2>
          家人相伴，信息有界 <Badge tone="teal">已绑定只读权限</Badge>
        </h2>
        <p>{authorization.notice}</p>
        {expanded &&
          authorization.items.map(a => (
            <div key={a.id} className="authorization-details">
              <strong>
                {a.grantee_name} · {a.relation}
              </strong>
              <p>查看范围：检查报告、健康时间轴、复查待办（只读）</p>
              <p>状态：{a.status === 'active' ? '已生效' : a.status}</p>
            </div>
          ))}
      </div>
      <ShieldCheck size={26} />
    </section>
  )
}

function EmptyState({ text, detail }: { text: string; detail: string }) {
  return (
    <div className="empty-state">
      <FileText size={32} />
      <h3>{text}</h3>
      <p>{detail}</p>
    </div>
  )
}

function Dialog({
  title,
  onClose,
  children,
  wide = false,
}: {
  title: string
  onClose: () => void
  children: ReactNode
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = ref.current
    el?.showModal()
    return () => el?.close()
  }, [])
  return (
    <dialog
      ref={ref}
      className={`dialog ${wide ? 'wide' : ''}`}
      onCancel={onClose}
      onClick={e => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="dialog-header">
        <h2>{title}</h2>
        <button className="icon-button" aria-label="关闭对话框" onClick={onClose}>
          <X size={21} />
        </button>
      </div>
      <div className="dialog-body">{children}</div>
    </dialog>
  )
}

function HealthIllustration() {
  return (
    <div className="health-art" aria-hidden="true">
      <div className="art-orbit one" />
      <div className="art-orbit two" />
      <span className="art-spark spark-one">
        <Plus size={20} />
      </span>
      <span className="art-spark spark-two">
        <Plus size={12} />
      </span>
      <div className="art-document">
        <div className="art-doc-header">
          <span>
            <ShieldCheck size={21} />
          </span>
          <div>
            <i />
            <i />
          </div>
          <Check size={17} />
        </div>
        <div className="art-doc-line" />
        <div className="art-doc-line short" />
        <div className="art-graph">
          <svg viewBox="0 0 200 80">
            <path d="M0 63H200M0 36H200M0 10H200" stroke="#e2eeeb" strokeDasharray="3 4" />
            <path d="M10 60 70 46 132 36 190 14" stroke="#47aaa2" strokeWidth="3" fill="none" />
            {[
              [10, 60],
              [70, 46],
              [132, 36],
              [190, 14],
            ].map(([cx, cy]) => (
              <circle key={cx} cx={cx} cy={cy} r="5" fill="white" stroke="#47aaa2" strokeWidth="3" />
            ))}
          </svg>
        </div>
        <div className="art-doc-footer">
          <span />
          <i />
          <i />
        </div>
      </div>
      <div className="art-shield">
        <ShieldCheck size={61} strokeWidth={1.5} />
      </div>
      <div className="art-pill">
        <span>
          <Heart size={14} fill="currentColor" />
        </span>
        <div>
          <strong>用心记录</strong>
          <small>让陪伴，看得见</small>
        </div>
        <Sparkles size={17} />
      </div>
    </div>
  )
}

export default App
