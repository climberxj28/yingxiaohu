import type {
  AssociationCandidates,
  AuthResponse,
  AuthUser,
  Authorization,
  Finding,
  FindingUpdatePayload,
  Health,
  OcrScanDraft,
  Patient,
  Report,
  ReportIntake,
  Review,
  Role,
  RuleCatalog,
  Task,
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
  timeline: (id: number) => request<Timeline>(`/patients/${id}/timeline`),
  tasks: (id: number) => request<Task[]>(`/patients/${id}/tasks`),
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
  ruleCatalog: () => request<RuleCatalog>('/rules/review-catalog'),
  ocrScan: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<OcrScanDraft>('/reports/ocr-scan', { method: 'POST', body: form }, 120000)
  },
  intakeReport: (id: number, body: ReportIntake) =>
    request<Report>(`/patients/${id}/reports`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  associationCandidates: (id: number) => request<AssociationCandidates>(`/patients/${id}/association-candidates`),
  confirmAssociation: (findingId: number, trackId: number, note: string) =>
    request<{ notice: string }>(`/findings/${findingId}/associations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ track_id: trackId, note }),
    }),
  createTrack: (findingId: number, label: string | undefined, note: string) =>
    request<{ notice: string }>(`/findings/${findingId}/tracks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...(label ? { label } : {}), note }),
    }),
}
