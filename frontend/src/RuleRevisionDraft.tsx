import { useState } from 'react'
import type { MedicalRule } from './types'

export function RuleRevisionDraft({ rule, version }: { rule: MedicalRule; version: string }) {
  const key = `yxh-rule-proposal:${version}:${rule.id}`
  const [draft, setDraft] = useState(() => {
    try { const stored = localStorage.getItem(key); if (stored) return JSON.parse(stored) as {handling:string;condition:string;reason:string} } catch { /* 本机存储不可用时保留编辑能力 */ }
    return { handling: rule.draft_handling, condition: JSON.stringify(rule.condition,null,2), reason: '' }
  })
  const [notice, setNotice] = useState('')
  function save(exportFile = false) {
    try {
      if (draft.reason.trim().length < 5) { setNotice('请填写至少5字修订理由和依据。'); return }
      const condition = JSON.parse(draft.condition)
      localStorage.setItem(key, JSON.stringify(draft))
      if (exportFile) {
        const blob = new Blob([JSON.stringify({rule_id:rule.id,base_version:version,proposed_handling:draft.handling,proposed_condition:condition,reason:draft.reason,status:'local_draft',enabled:false,saved_at:new Date().toISOString()},null,2)],{type:'application/json'})
        const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=`${rule.id}-revision-draft.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
      }
      setNotice('修订草稿已保存在本机浏览器；原规则包未改变，未审核、未启用。')
    } catch { setNotice('请检查条件是否为合法JSON，以及浏览器是否允许本机存储。') }
  }
  return <details className="care-local-draft"><summary>拟订规则修订（仅本机草稿）</summary><p className="care-muted">基于 {version} · {rule.id}。用于整理待审修改，不直接覆盖或启用医学规则。</p><label>建议处理文字<textarea aria-label="规则处理文字草稿" rows={3} value={draft.handling} onChange={e=>setDraft({...draft,handling:e.target.value})}/></label><label>条件表达草稿（JSON）<textarea aria-label="规则条件草稿" rows={6} value={draft.condition} onChange={e=>setDraft({...draft,condition:e.target.value})}/></label><label>修订理由与依据<textarea aria-label="规则修订理由" rows={3} value={draft.reason} onChange={e=>setDraft({...draft,reason:e.target.value})}/></label><div className="care-toolbar"><button className="button secondary" onClick={()=>save()}>保存本机草稿</button><button className="text-button" onClick={()=>save(true)}>导出待审草稿</button></div>{notice&&<p role="status" className="care-muted">{notice}</p>}</details>
}
