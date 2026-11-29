import type { FollowupCandidate, PublishFollowup, FollowupAction } from './followupTypes'
import type {
  AgentChatResponse,
  AgentHistory,
  AssociationCandidates,
  AuthResponse,
  AuthUser,
  Authorization,
  ClarificationTicket,
  Finding,
  FindingUpdatePayload,
  FollowUpAssessment,
  Health,
  KnowledgeEntry,
  L4StudyResponse,
  L4StudySummary,
  MemoryLink,
  OcrScanDraft,
  Patient,
  PatientMemory,
  Report,
  ReportExplanation,
  ReportIntake,
  Review,
  Role,
  RuleCatalog,
  Task,
  TicketBrief,
  Timeline,
} from './types'

const base = import.meta.env.VITE_API_BASE_URL || ''
const TOKEN_KEY = 'yxh_access_token'

export function getToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setToken(token: string | null) {
  try {
    if (token) window.localStorage.setItem(TOKEN_KEY, token)
    else window.localStorage.removeItem(TOKEN_KEY)
  } catch {
    // ignore storage failures in restricted environments
  }
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

export async function request<T>(path: string, options: RequestInit = {}, timeoutMs = 12000): Promise<T> {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), timeoutMs)
  const headers = new Headers(options.headers || {})
  const token = getToken()
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  try {
    const response = await fetch(`${base}/api${path}`, {
      ...options,
      headers,
      signal: options.signal || controller.signal,
    })
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      const detail =
        typeof body?.detail === 'string'
          ? body.detail
          : Array.isArray(body?.detail)
          ? body.detail
              .map((item: { loc?: unknown[]; msg?: string }) => `${item.loc?.slice(1).join('.') || '输入'}：${item.msg || '格式有误'}`)
              .join('；')
          : `接口请求失败（${response.status}）`
      throw new ApiError(detail, response.status)
    }
    return (await response.json()) as T
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new Error(`请求超时（超过 ${Math.round(timeoutMs / 1000)} 秒），可能是 OCR 或云端模型响应较慢，请稍后重试。`)
    }
    throw err
  } finally {
    clearTimeout(timeout)
  }
}

export type RegisterPayload = {
  role: Role
  username: string
  password: string
  display_name: string
  sex?: '男' | '女' | '其他'
  birth_year?: number
  patient_code?: string
  relation?: string
}

export const api = {
  health: () => request<Health>('/health'),
  login: (username: string, password: string, role?: Role) =>
    request<AuthResponse>('/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, role }),
    }),
  register: (payload: RegisterPayload) =>
    request<AuthResponse>('/auth/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  me: () => request<AuthUser>('/auth/me'),
  patients: () => request<Patient[]>('/patients'),
  reports: (id: number) => request<Report[]>(`/patients/${id}/reports`),
  report: (reportId: number) => request<Report>(`/reports/${reportId}`),
  fetchProtectedBlobUrl: async (fileUrl: string): Promise<{ blobUrl: string; contentType: string }> => {
    const headers = new Headers()
    const token = getToken()
    if (token) headers.set('Authorization', `Bearer ${token}`)
    const fullUrl = fileUrl.startsWith('http') ? fileUrl : `${base}${fileUrl}`
    const response = await fetch(fullUrl, { headers })
    if (!response.ok) {
      throw new ApiError(`无法加载原始报告文件（${response.status}）`, response.status)
    }
    const blob = await response.blob()
    return {
      blobUrl: URL.createObjectURL(blob),
      contentType: response.headers.get('content-type') || blob.type || 'application/octet-stream',
    }
  },
  timeline: (id: number) => request<Timeline>(`/patients/${id}/timeline`),
  tasks: (id: number) => request<Task[]>(`/patients/${id}/tasks`),
  latestFollowupCandidate: (id:number) => request<FollowupCandidate|null>(`/patients/${id}/followup-candidates/latest`),
  generateFollowupCandidate: (id:number) => request<FollowupCandidate>(`/patients/${id}/followup-candidates`,{method:'POST'}),
  publishFollowup: (id:number,body:PublishFollowup) => request<Task>(`/patients/${id}/followup-plans`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),
  followupAction: (id:number,body:FollowupAction) => request<Task>(`/followup-tasks/${id}/actions`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),
  followupQueue: () => request<Task[]>('/followup/work-queue'),
  authorizations: (id: number) => request<Authorization>(`/patients/${id}/authorizations`),
  reviewQueue: () => request<Report[]>('/review-queue'),
  review: (id: number, action: string, note: string) =>
    request<Review>(`/reports/${id}/reviews`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, note }),
    }),
  updateFinding: (findingId: number, payload: FindingUpdatePayload) =>
    request<Finding>(`/findings/${findingId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  updateReportMeta: (
    reportId: number,
    payload: {
      title: string
      institution?: string
      exam_date?: string
      modality?: string
      report_code?: string
      source_text?: string
      note?: string
    }
  ) =>
    request<Report>(`/reports/${reportId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  ruleCatalog: () => request<RuleCatalog>('/rules/review-catalog'),
  ocrScan: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<OcrScanDraft>('/reports/ocr-scan', { method: 'POST', body: form }, 120000)
  },
  intakeReport: (id: number, body: ReportIntake) =>
    request<Report>(
      `/patients/${id}/reports`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      },
      60000
    ),
  associationCandidates: (id: number) => request<AssociationCandidates>(`/patients/${id}/association-candidates`),
  confirmAssociation: (findingId: number, trackId: number, note: string) =>
    request<{ notice: string }>(`/findings/${findingId}/associations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ track_id: trackId, note }),
    }),
  reviewExistingAssociation: (findingId:number,trackId:number,note:string) => request<{notice:string}>(`/findings/${findingId}/association-reviews`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({track_id:trackId,note})}),
  createTrack: (findingId: number, label: string | undefined, note: string) =>
    request<{ notice: string }>(`/findings/${findingId}/tracks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...(label ? { label } : {}), note }),
    }),
  agentHistory: (patientId: number) => request<AgentHistory>(`/patients/${patientId}/agent/history`),
  agentChat: (patientId: number, message: string, page_context: Record<string, unknown> = {}) =>
    request<AgentChatResponse>(
      `/patients/${patientId}/agent/chat`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message, page_context }),
      },
      90000
    ),
  nurseTickets: (status = 'all') => request<ClarificationTicket[]>(`/nurse/tickets?status=${encodeURIComponent(status)}`),
  l4StudySummary: () => request<L4StudySummary>('/nurse/l4-study/summary'),
  triggerL4Study: (payload: { organ?: string; rule_id?: string; max_inquiries?: number } = {}) =>
    request<L4StudyResponse>(
      '/nurse/l4-study',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      120000
    ),
  resolveTicket: (
    ticketId: number,
    payload: {
      status?: 'resolved' | 'dismissed'
      nurse_answer: string
      promote_to_knowledge?: boolean
      knowledge_title?: string
      knowledge_category?: 'glossary' | 'care_sop' | 'learned_faq' | 'synonym'
      knowledge_organ?: string
      knowledge_tags?: string[]
      knowledge_boundaries?: string
      related_rule_ids?: string[]
      verify_memory_status?: 'nurse_confirmed' | 'rejected'
    }
  ) =>
    request<{ ticket: ClarificationTicket; promoted_knowledge: KnowledgeEntry | null }>(
      `/nurse/tickets/${ticketId}/resolve`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      45000
    ),
  patientMemories: (patientId: number) => request<PatientMemory[]>(`/patients/${patientId}/memories`),
  updateMemory: (
    memoryId: number,
    payload: { verification_status: 'unverified' | 'nurse_confirmed' | 'rejected'; verified_note?: string; content?: string }
  ) =>
    request<PatientMemory>(`/memories/${memoryId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  knowledgeEntries: (status = 'all', organ = 'all') =>
    request<KnowledgeEntry[]>(`/knowledge?status=${encodeURIComponent(status)}&organ=${encodeURIComponent(organ)}`),
  createKnowledge: (payload: {
    category: 'glossary' | 'care_sop' | 'learned_faq' | 'synonym'
    organ: string
    title: string
    question_patterns?: string[]
    tags?: string[]
    content: string
    boundaries?: string
    related_rule_ids?: string[]
    status?: 'candidate' | 'approved'
  }) =>
    request<KnowledgeEntry>(
      '/knowledge',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      45000
    ),
  updateKnowledge: (
    entryId: number,
    payload: {
      status?: 'candidate' | 'approved' | 'deprecated'
      category?: 'glossary' | 'care_sop' | 'learned_faq' | 'synonym'
      organ?: string
      title?: string
      content?: string
      boundaries?: string
      tags?: string[]
      endorse?: boolean
    }
  ) =>
    request<KnowledgeEntry>(
      `/knowledge/${entryId}`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
      45000
    ),
  memoryGraph: (patientId?: number) =>
    request<MemoryLink[]>(patientId ? `/memory-graph?patient_id=${patientId}` : '/memory-graph'),
  reportExplanation: (reportId: number) =>
    request<ReportExplanation>(`/reports/${reportId}/patient-explanation`, {}, 90000),
  regenerateReportExplanation: (reportId: number) =>
    request<ReportExplanation>(`/reports/${reportId}/patient-explanation/regenerate`, { method: 'POST' }, 90000),
  askNurseAboutReport: (
    reportId: number,
    payload: { question: string; organ?: string; excerpt?: string }
  ) =>
    request<TicketBrief>(`/reports/${reportId}/ask-nurse`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  followupAssessment: (patientId: number) =>
    request<FollowUpAssessment>(`/patients/${patientId}/followup-assessment`, {}, 90000),
  refreshFollowupAssessment: (patientId: number) =>
    request<FollowUpAssessment>(`/patients/${patientId}/followup-assessment/refresh`, { method: 'POST' }, 90000),
}
