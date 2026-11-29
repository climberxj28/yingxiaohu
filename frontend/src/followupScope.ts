export const TARGET_ORGANS = new Set(['lung', 'thyroid', 'breast', 'liver', 'kidney'])
export const SCOPE_NOTICE = '仅追踪肺结节、甲状腺结节、乳腺结节、肝囊肿和肾囊肿；其他检查内容保留在原报告。'

export function isTargetFinding(finding: { organ: string; finding_type: string }): boolean {
  const kind = (finding.finding_type || '').normalize('NFKC').toLowerCase()
  if (!TARGET_ORGANS.has(finding.organ)) return false
  if (finding.organ === 'liver' || finding.organ === 'kidney') {
    return /囊肿|\bcysts?\b/.test(kind) && !/结石|肿瘤|血管瘤|占位|[/／]/.test(kind)
  }
  return /结节|nodul/.test(kind) && !/淋巴结|[/／]/.test(kind)
}
