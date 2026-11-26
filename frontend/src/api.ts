import type {AssociationCandidates, Authorization, Health, OcrScanDraft, Patient, Report, ReportIntake, Review, RuleCatalog, Task, Timeline} from './types'

const base = import.meta.env.VITE_API_BASE_URL || ''
export async function request<T>(path:string, options:RequestInit = {}, timeoutMs = 12000):Promise<T> {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(`${base}/api${path}`, {...options, signal: options.signal || controller.signal})
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      const detail = typeof body?.detail === 'string' ? body.detail : Array.isArray(body?.detail) ? body.detail.map((item:{loc?:unknown[];msg?:string})=>`${item.loc?.slice(1).join('.') || '输入'}：${item.msg || '格式有误'}`).join('；') : `接口请求失败（${response.status}）`
      throw new Error(detail)
    }
    return await response.json() as T
  } finally { clearTimeout(timeout) }
}
export const api = {
  health: () => request<Health>('/health'),
  patients: () => request<Patient[]>('/patients'),
  reports: (id:number) => request<Report[]>(`/patients/${id}/reports`),
  timeline: (id:number) => request<Timeline>(`/patients/${id}/timeline`),
  tasks: (id:number) => request<Task[]>(`/patients/${id}/tasks`),
  authorizations: (id:number) => request<Authorization>(`/patients/${id}/authorizations`),
  reviewQueue: () => request<Report[]>('/review-queue'),
  review: (id:number, action:string, note:string) => request<Review>(`/reports/${id}/reviews`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({action,note})}),
  ruleCatalog: () => request<RuleCatalog>('/rules/review-catalog'),
  ocrScan: (file:File) => {
    const form = new FormData()
    form.append('file', file)
    return request<OcrScanDraft>('/reports/ocr-scan', {method:'POST', body:form}, 45000)
  },
  intakeReport: (id:number,body:ReportIntake) => request<Report>(`/patients/${id}/reports`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),
  associationCandidates: (id:number) => request<AssociationCandidates>(`/patients/${id}/association-candidates`),
  confirmAssociation: (findingId:number,trackId:number,note:string) => request<{notice:string}>(`/findings/${findingId}/associations`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({track_id:trackId,note})}),
}
