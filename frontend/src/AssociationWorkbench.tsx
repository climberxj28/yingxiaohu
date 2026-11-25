import { useCallback, useEffect, useState } from 'react'
import { ArrowRight, Check, ClipboardCheck, Info, Link2, LoaderCircle, RefreshCw } from 'lucide-react'
import { api } from './api'
import type { AssociationCandidate, AssociationCandidates } from './types'

export function AssociationWorkbench({patientId,refreshKey,onConfirmed,onOpenReport}:{patientId:number;refreshKey:string;onConfirmed:()=>void;onOpenReport:(id:number)=>void}) {
  const [data,setData]=useState<AssociationCandidates|null>(null)
  const [error,setError]=useState('')
  const [loading,setLoading]=useState(true)
  const [selected,setSelected]=useState<AssociationCandidate|null>(null)
  const [note,setNote]=useState('')
  const [checked,setChecked]=useState(false)
  const [saving,setSaving]=useState(false)
  const [notice,setNotice]=useState('')
  const load=useCallback(async()=>{setLoading(true);setError('');try{setData(await api.associationCandidates(patientId))}catch(e){setError(e instanceof Error?e.message:'读取候选失败')}finally{setLoading(false)}},[patientId])
  useEffect(()=>{void load()},[load,refreshKey])
  const confirm=async()=>{
    if (!selected||saving||!checked||note.trim().length<5) return
    setSaving(true);setError('')
    try{const result=await api.confirmAssociation(selected.finding_id,selected.track_id,note.trim());setNotice(result.notice || '关联信息已核对，已加入轨迹；医学评估和随访计划仍未启用。');setSelected(null);setNote('');setChecked(false);await load();onConfirmed()}
    catch(e){setError(e instanceof Error?e.message:'确认失败，请重试。')}
    finally{setSaving(false)}
  }
  return <section className="association-workspace"><div className="workflow-intro"><div><span className="workflow-eyebrow"><Link2 size={16}/> 跨年记录 · 关联核对</span><h2>相近的记录，先核对再关联。</h2><p>位置、类型和检查方式一致时，列出供人工核对的候选；尺寸变化不用于推断病灶性质。</p></div><button className="button secondary" disabled={loading} onClick={()=>void load()}><RefreshCw size={16} className={loading?'spin':''}/> 刷新候选</button></div><div className="notice-box"><Info size={18}/><p>本轮仅支持向已有轨迹追加更晚日期的合成观察。候选不代表已确认同一临床病灶；报告信息核对后，才能人工确认关联。这里的确认不会批准医学评估或随访安排。</p></div>
    {notice&&<div className="workflow-success" role="status"><Check size={18}/>{notice}</div>}{error&&<p className="form-error" role="alert">{error}</p>}
    {loading?<div className="loading-panel" role="status"><LoaderCircle className="spin"/><p>正在检查未关联的合成观察…</p></div>:!data?<button className="button secondary" onClick={()=>void load()}>重新读取</button>:data.items.length===0?<div className="panel empty-state"><Link2 size={32}/><h3>暂无可核对的关联候选</h3><p>可先录入一份更晚日期、位置与类型一致的合成报告。已有预设关联不会重复列出。</p></div>:<div className="association-list">{data.items.map(candidate=><article className="panel association-card" key={`${candidate.finding_id}-${candidate.track_id}`}><div className="association-card-heading"><span className="workflow-eyebrow">候选关联 · 需人工确认</span><span className={`badge ${candidate.requires_information_check?'amber':'teal'}`}>{candidate.requires_information_check?'报告待信息核对':'报告信息已核对'}</span></div><h3>{candidate.location} · {candidate.finding_type}</h3><div className="association-comparison"><div><span>新录入观察</span><strong>{candidate.size_mm}<small> mm</small></strong><p>{candidate.exam_date}</p><small>{candidate.report_code}</small></div><ArrowRight size={24}/><div><span>拟加入的既有轨迹</span><strong>{candidate.track_label}</strong><p>最近记录 {candidate.reference_exam_date} · {candidate.reference_size_mm} mm</p><small>轨迹 #{candidate.track_id}</small></div></div><div className="association-reasons">{candidate.reasons.map((reason,i)=><span key={i}><Check size={13}/>{reason}</span>)}</div><div className="association-card-actions"><button className="text-button" onClick={()=>onOpenReport(candidate.report_id)}><ClipboardCheck size={16}/> 查看原文 / 信息核对</button><button className="button secondary" disabled={candidate.requires_information_check} onClick={()=>{setSelected(candidate);setNote('');setChecked(false);setError('')}}><Link2 size={16}/> 核对关联信息</button></div>{candidate.requires_information_check&&<p className="form-helper">请先打开报告，核对原文和人工录入字段，再保存“信息已核对”。</p>}{selected?.finding_id===candidate.finding_id&&selected.track_id===candidate.track_id&&<div className="association-confirm"><h4>记录本次关联核对</h4><p>请核对侧别、具体位置、类型、前后报告与时间，不仅凭尺寸相近确认。</p><label className="form-label">关联核对说明（5–1000字）<textarea aria-label="关联核对说明（5–1000字）" rows={3} minLength={5} maxLength={1000} value={note} onChange={e=>setNote(e.target.value)} placeholder="记录支持关联的合成原文依据和已核对项目…"/></label><label className="synthetic-consent"><input type="checkbox" checked={checked} onChange={e=>setChecked(e.target.checked)}/><span>已核对这两条合成记录的关联信息；此操作仅用于信息管理。</span></label><div><button className="button secondary" disabled={saving} onClick={()=>setSelected(null)}>取消</button><button className="button primary" disabled={!checked||note.trim().length<5||saving} onClick={()=>void confirm()}>{saving?<LoaderCircle size={16} className="spin"/>:<Check size={16}/>} 确认关联并保留记录</button></div></div>}</article>)}</div>}{data&&<p className="catalog-version">{data.notice} · 候选方法 {data.matcher_version}</p>}</section>
}
