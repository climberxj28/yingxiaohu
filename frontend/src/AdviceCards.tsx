import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, FileText, LoaderCircle, RefreshCw, Sparkles } from 'lucide-react'
import { adviceApi } from './adviceApi'
import type { Advice } from './adviceApi'
import type { Report, Role } from './types'
import { ORGAN_LABELS } from './organs'
import './advice-cards.css'

export function useAdvice(patientId:number,reports:Report[]){
 const [items,setItems]=useState<Advice[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(true)
 const key=reports.map(r=>`${r.id}:${r.review_status}:${r.reviews.length}`).join('|')
 const generation=useRef(0)
 const reload=useCallback(async()=>{if(!patientId){setLoading(false);return}const ticket=++generation.current;try{const next=await adviceApi.list(patientId);if(ticket===generation.current){setItems(next);setError('')}}catch(e){if(ticket===generation.current)setError(e instanceof Error?e.message:'读取随访建议失败')}finally{if(ticket===generation.current)setLoading(false)}},[patientId,key])
 useEffect(()=>{setItems([]);setLoading(true);void reload();return()=>{generation.current++}},[reload])
 useEffect(()=>{if(!items.some(a=>a.status==='pending'))return;const timer=setInterval(()=>{if(document.visibilityState==='visible')void reload()},10000);return()=>clearInterval(timer)},[items,reload])
 return {items,error,loading,reload,setItems}
}

export function AdviceCards({role,patientId,reports,onChanged,onOpenReport,state}:{role:Role;patientId:number;reports:Report[];onChanged?:()=>void;onOpenReport?:(id:number)=>void;state?:ReturnType<typeof useAdvice>}){
 const local=useAdvice(state?0:patientId,state?[]:reports)
 const data=state||local
 const [busy,setBusy]=useState(false),[error,setError]=useState('')
 async function regenerate(){setBusy(true);setError('');try{data.setItems(await adviceApi.refresh(patientId))}catch(e){setError(e instanceof Error?e.message:'更新 Agent 草案失败')}finally{setBusy(false)}}
 return <section className="advice-board" aria-label="下一次随访建议"><div className="advice-board-heading"><div><h2>下一次随访建议</h2><p>每次只确认下一次安排，新报告上传后更新建议。</p></div>{role==='nurse'&&<button className="button secondary" disabled={busy||!reports.length} onClick={()=>void regenerate()}><RefreshCw size={15} className={busy?'spin':''}/>{busy?'Agent正在整理…':'更新 Agent 草案'}</button>}</div>
  {(data.error||error)&&<p role="alert" className="form-error">{data.error||error}<button className="text-button" onClick={()=>void data.reload()}>重新读取</button></p>}
  {data.loading?<p className="advice-loading"><LoaderCircle size={18} className="spin"/>正在读取随访建议…</p>:!data.items.length?<div className="advice-empty">上传报告后，Agent 将依据报告与规则库整理下一次随访建议。</div>:data.items.map(a=><AdviceCard key={a.id} advice={a} role={role} onOpenReport={onOpenReport} onSaved={()=>{void data.reload();onChanged?.()}}/>)}
 </section>
}

const colors={red:'红色 · 优先评估',yellow:'黄色 · 重点复查',blue:'蓝色 · 常规随访',green:'绿色 · 常规健康管理',unclassified:'待核实'}
export function AdviceCard({advice:a,role,onOpenReport,onSaved}:{advice:Advice;role:Role;onOpenReport?:(id:number)=>void;onSaved:()=>void}){
 const [form,setForm]=useState({project:a.project||'',frequency:a.frequency||'',explanation:a.explanation||'',color_level:a.color_level})
 const [dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('')
 const serialized=JSON.stringify([a.project,a.frequency,a.explanation,a.color_level])
 useEffect(()=>{if(!dirty)setForm({project:a.project||'',frequency:a.frequency||'',explanation:a.explanation||'',color_level:a.color_level})},[serialized,dirty])
 const displayColor=role==='nurse'?form.color_level:a.status==='confirmed'?a.color_level:'unclassified'
 const edit=(key:string,value:string)=>{setDirty(true);setForm(v=>({...v,[key]:value}))}
 async function confirm(){setBusy(true);setError('');try{await adviceApi.confirm(a.id,{...form,note:'护士已核对原报告、系统病灶关联和本次随访建议；'+(dirty?'修订后确认。':'确认 Agent 草案。'),report_and_associations_checked:true});setDirty(false);onSaved()}catch(e){setError(e instanceof Error?e.message:'确认失败')}finally{setBusy(false)}}
 return <article className={`next-advice-card advice-${displayColor}`}><header><div><span className="advice-organ">{ORGAN_LABELS[a.organ]||a.organ}</span><h3>下一次随访</h3></div><div className="advice-badges"><strong>{colors[displayColor]}</strong><span>{a.status==='confirmed'?'✓ 护士已确认':'待护士确认'}</span></div></header>
  {role==='nurse'?<div className="advice-edit-grid"><label>随访关注等级<select aria-label="随访关注等级" value={form.color_level} onChange={e=>edit('color_level',e.target.value)}><option value="unclassified">待核实，不默认判绿</option>{Object.entries(colors).filter(([k])=>k!=='unclassified').map(([k,label])=><option key={k} value={k}>{label}</option>)}</select></label><label>随访／复查项目<textarea aria-label="随访复查项目" value={form.project} rows={2} onChange={e=>edit('project',e.target.value)} maxLength={1000} placeholder="Agent 有明确依据时预填，缺失则由护士核实"/></label><label>随访频次／下次复查时间<input aria-label="随访频次" value={form.frequency} onChange={e=>edit('frequency',e.target.value)} maxLength={500} placeholder="例如：本次建议3个月内复查"/></label><label>简短说明<textarea aria-label="随访说明" value={form.explanation} rows={3} onChange={e=>edit('explanation',e.target.value)} maxLength={1500}/></label></div>:<dl className="advice-fields"><div><dt>随访／复查项目</dt><dd>{a.project||'待核实'}</dd></div><div><dt>随访频次</dt><dd>{a.frequency||'待护士核实后确认'}</dd></div><div><dt>说明</dt><dd>{a.explanation||'正在整理本次随访建议。'}</dd></div></dl>}
  <footer><span><Sparkles size={15}/>{a.attribution}</span>{a.status==='pending'&&<small>系统草案尚未确认，不作为正式安排。</small>}</footer>
  {role==='nurse'&&<><div className="advice-controls"><button className="button primary" disabled={busy||form.color_level==='unclassified'||form.project.trim().length<2||form.frequency.trim().length<2||form.explanation.trim().length<2||(a.status==='confirmed'&&!dirty)} onClick={()=>void confirm()}>{busy?<LoaderCircle size={15} className="spin"/>:<Check size={16}/>}{a.status==='confirmed'?'保存修改并确认':'审核通过'}</button><button className="text-button" onClick={()=>onOpenReport?.(a.report_id)}><FileText size={15}/>查看本次报告</button></div><p className="advice-attestation">点击确认即表示已核对原报告、自动关联及本次随访建议。</p><details className="advice-evidence"><summary>规则依据与审核记录</summary><p>规则版本：{a.draft?.rule_version||'待核实'} · {a.draft?.llm_executed?'Agent模型与规则检索':'Agent本地规则检索'}</p>{a.draft?.references.map((r,i)=><p key={i}>{r.rule_id} · {r.title}<br/>{r.reason}</p>)}{a.reviews?.map((r,i)=><p key={i}>{r.created_at} · {r.note}</p>)}</details></>}
  {error&&<p className="form-error" role="alert">{error}</p>}
 </article>
}
