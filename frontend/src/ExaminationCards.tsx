import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronRight, RefreshCw } from 'lucide-react'
import { examinationApi } from './examinationApi'
import type { Examination } from './examinationApi'
import type { Advice } from './adviceApi'
import { adviceApi } from './adviceApi'
import { AdviceCard } from './AdviceCards'
import { ORGAN_LABELS } from './organs'
import type { Report, Role, Task } from './types'
import './examinations.css'
export const PRIORITY_LABELS:Record<Advice['color_level'],string>={red:'红色 · 优先评估',yellow:'黄色 · 重点复查',blue:'蓝色 · 常规随访',green:'绿色 · 常规健康管理',unclassified:'待核实'}
export function useExaminations(patientId:number,reports:Report[]){
 const [items,setItems]=useState<Examination[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(true)
 const revision=reports.map(r=>`${r.id}:${r.review_status}:${r.reviews.length}:${r.findings.map(f=>`${f.id}-${f.size_mm}`).join()}`).join('|')
 const generation=useRef(0)
 const reload=useCallback(async()=>{if(!patientId)return;const ticket=++generation.current;try{const rows=await examinationApi.list(patientId);if(ticket===generation.current){setItems(rows);setError('')}}catch(e){if(ticket===generation.current)setError(e instanceof Error?e.message:'体检读取失败')}finally{if(ticket===generation.current)setLoading(false)}},[patientId,revision])
 useEffect(()=>{setItems([]);setLoading(true);void reload();return()=>{generation.current++}},[reload])
 useEffect(()=>{if(!items.some(e=>e.card.status!=='confirmed'))return;const id=setInterval(()=>{if(document.visibilityState==='visible')void reload()},10000);return()=>clearInterval(id)},[reload,items])
 return {items,error,loading,reload}
}
export function ExaminationFollowupCard({exam,role='patient',tasks=[],onOpenReport,onTrack,onReload}:{exam:Examination;role?:Role;tasks?:Task[];onOpenReport:(id:number)=>void;onTrack?:(id:number|null)=>void;onReload:()=>void;onUpload?:()=>void}){
 const [busy,setBusy]=useState(false),[error,setError]=useState('')
 const card=exam.card
 const relatedTasks=tasks.filter(t=>t.workflow&&exam.report_ids.includes(t.workflow.report_id)&&!['completed','cancelled'].includes(t.status))
 async function refresh(){setBusy(true);setError('');try{await adviceApi.refresh(exam.patient_id);onReload()}catch(e){setError(e instanceof Error?e.message:'更新草案失败')}finally{setBusy(false)}}
 return <section className={`exam-followup next-advice-card advice-${card.priority}`} aria-label={`${exam.exam_date}综合随访卡片`}><header><div><span className="advice-organ">{exam.exam_date} · 体检随访</span><h2>综合随访卡片</h2></div><div className="advice-badges"><strong>{PRIORITY_LABELS[card.priority]}</strong><span>{card.status==='confirmed'?'✓ 护士已确认':card.status==='pending'?'待护士审核':'暂无随访评估'}</span></div></header>
 {card.status!=='confirmed'&&card.confirmed_priority!=='unclassified'&&<p className="exam-card-note">已确认部分最高：{PRIORITY_LABELS[card.confirmed_priority]}；其余项目待核实，整体暂未定级。</p>}
 {card.items.length?<div className={`exam-followup-items${role==='nurse'?' is-grid':''}`}>{card.items.map(item=><article className="exam-followup-item" key={item.id}><div className="exam-item-top"><strong>{ORGAN_LABELS[item.organ]} · {item.location}</strong></div><p className="exam-source-line">{item.source_medical_grade?`原报告分类：${item.source_medical_grade} · `:''}{item.finding_type} · {item.size_mm} mm · 来源：<button className="text-button" onClick={()=>onOpenReport(item.report_id)}>{item.report_title}</button></p>
 {role==='nurse'?<AdviceCard advice={item} role="nurse" onOpenReport={onOpenReport} onSaved={onReload}/>:<><div className="exam-item-badges"><span className={`exam-priority-chip advice-${item.color_level}`}>{PRIORITY_LABELS[item.color_level]}</span><span>{item.status==='confirmed'?'护士已确认':'待护士审核'}</span></div><dl className="advice-fields"><div><dt>{item.status==='confirmed'?'复查频次':'候选复查频次'}</dt><dd>{item.frequency||'条件不足，待护士核实'}</dd></div><div><dt>{item.status==='confirmed'?'下一步任务':'候选下一步任务'}</dt><dd>{item.project||'等待护士核对报告与随访条件'}</dd></div><div><dt>说明</dt><dd>{item.explanation}</dd></div></dl>{item.status!=='confirmed'&&<p className="exam-card-note">以上为 Agent 草案，待护士复核；确认后才作为正式随访安排。</p>}{onTrack&&<button className="text-button" onClick={()=>onTrack(item.track_id)}>查看这个病灶的历年记录<ChevronRight size={14}/></button>}</>}
 </article>)}</div>:<div className="advice-empty">本次尚无范围内的随访病灶，原报告已保留。仅管理肺、甲状腺、乳腺结节及肝、肾囊肿。</div>}
 {(card.pending_report_ids.length>0||relatedTasks.length>0)&&<div className="exam-todo"><h3>本次相关事项</h3>{card.pending_report_ids.map(id=><button className="text-button" key={id} onClick={()=>onOpenReport(id)}>报告 #{id} · 等待护士核对<ChevronRight size={14}/></button>)}{relatedTasks.map(t=><article key={t.id}><strong>{t.title}</strong><p>{t.description}</p><small>既有任务 · {t.status}</small></article>)}</div>}
 {role==='nurse'&&<div className="advice-controls"><button className="button secondary" disabled={busy} onClick={()=>void refresh()}><RefreshCw size={15}/>{busy?'Agent正在整理…':'更新 Agent 草案'}</button></div>}{error&&<p className="form-error" role="alert">{error}</p>}
 </section>
}
export function ExaminationFollowups({patientId,reports,tasks,onOpenReport,onChanged}:{patientId:number;reports:Report[];tasks:Task[];onOpenReport:(id:number)=>void;onChanged:()=>void}){
 const state=useExaminations(patientId,reports)
 const reload=()=>{void state.reload();onChanged()}
 const isReviewed=(exam:Examination)=>exam.card.status==='confirmed'&&exam.card.pending_report_ids.length===0
 const pending=state.items.filter(e=>!isReviewed(e))
 const reviewed=state.items.filter(isReviewed)
 return <div className="exam-card-list">{state.error&&<p role="alert" className="form-error">{state.error}</p>}{state.loading?<p>正在读取体检随访…</p>:<>
  <section className="exam-review-group" aria-label="未审核随访">
   <div className="exam-review-group-head"><h3>未审核随访</h3><span>{pending.length} 次体检</span></div>
   {pending.length?pending.map(exam=><ExaminationFollowupCard key={exam.id} exam={exam} role="nurse" tasks={tasks} onOpenReport={onOpenReport} onReload={reload}/>):<p className="exam-review-empty">当前没有未审核的体检随访。</p>}
  </section>
  <section className="exam-review-group" aria-label="已审核随访">
   <div className="exam-review-group-head"><h3>已审核随访</h3><span>{reviewed.length} 次体检</span></div>
   {reviewed.length?reviewed.map(exam=><details className="panel exam-reviewed-details" key={exam.id}><summary>{exam.exam_date} · 已审核随访 · {PRIORITY_LABELS[exam.card.priority]}</summary><ExaminationFollowupCard exam={exam} role="nurse" tasks={tasks} onOpenReport={onOpenReport} onReload={reload}/></details>):<p className="exam-review-empty">暂无已审核的体检随访。</p>}
  </section>
 </>}</div>
}
