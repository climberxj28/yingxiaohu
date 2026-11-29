import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { adviceApi } from './adviceApi'
import type { TrackingRecord } from './adviceApi'
import type { Report, Timeline, Track } from './types'
import { confirmedTrack } from './HealthJourney'
import { ORGAN_LABELS } from './organs'
import './advice-cards.css'

export function AutoTracking({patientId,reports,timeline,onOpenReport,onChanged,renderTrack}:{patientId:number;reports:Report[];timeline:Timeline|null;onOpenReport:(id:number)=>void;onChanged:()=>void;renderTrack:(track:Track)=>ReactNode}){
 const [rows,setRows]=useState<TrackingRecord[]>([]),[error,setError]=useState(''),[version,setVersion]=useState(0)
 const [focus,setFocus]=useState<number|null>(null),[target,setTarget]=useState('new'),[note,setNote]=useState(''),[busy,setBusy]=useState(false)
 const key=reports.map(r=>`${r.id}:${r.review_status}:${r.reviews.length}`).join('|')
 useEffect(()=>{let active=true;setRows([]);setFocus(null);adviceApi.tracking(patientId).then(v=>{if(active){setRows(v);setError('')}}).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[patientId,key,version])
 const selected=rows.find(r=>r.finding_id===focus)
 const candidates=(timeline?.tracks||[]).filter(t=>t.organ===selected?.organ&&t.id!==selected?.track_id&&!t.points.some(p=>p.report_id===selected?.report_id))
 async function correct(){if(!selected)return;setBusy(true);setError('');try{await adviceApi.correct(selected.finding_id,target==='new'?null:Number(target),note);setFocus(null);setNote('');setVersion(v=>v+1);onChanged()}catch(e){setError(e instanceof Error?e.message:'更正失败')}finally{setBusy(false)}}
 const comparison=target==='new'?null:candidates.find(t=>t.id===Number(target))
 return <section className="panel auto-tracking"><div className="care-heading"><div><h2>病灶自动追踪</h2><p>依据患者、器官、具体位置、病灶名称和检查方式自动归档；尺寸不作为身份条件。</p></div><span className="care-chip">{rows.length} 条观察</span></div><p className="care-muted">唯一匹配的记录已自动关联，护士核对报告时一并确认。位置不清或有多个候选时独立展示，仅疑点需要更正。</p>
 {error&&<p className="form-error" role="alert">{error}</p>}
 {rows.map(r=><article className="auto-tracking-row" key={r.finding_id}><div><strong>{r.exam_date} · {ORGAN_LABELS[r.organ]||r.organ} · {r.location}</strong><p>观察 #{r.finding_id} · {r.finding_type} · {r.size_mm} mm · {r.modality}</p><small>{r.track_id?`追踪 #${r.track_id} · `:''}{r.status==='association_confirmed'?'关联已确认':r.track_id?'已自动归档，待报告核对':'关联待核实'} · {r.basis}</small></div><div><button className="text-button" onClick={()=>onOpenReport(r.report_id)}>查看报告</button><button className="text-button" onClick={()=>{setFocus(r.finding_id);setTarget('new');setNote('')}}>{r.track_id?'更正关联':'核实归属'}</button></div></article>)}
 {!rows.length&&<p className="care-muted">上传报告后自动整理病灶记录。</p>}
 {selected&&<section className="auto-tracking-correction"><h3>核实或更正观察 #{selected.finding_id}</h3><label>历史轨迹<select aria-label="更正目标轨迹" value={target} onChange={e=>setTarget(e.target.value)}><option value="new">单独建立追踪，不合并其他病灶</option>{candidates.map(t=><option key={t.id} value={t.id}>追踪 #{t.id} · {t.location}</option>)}</select></label><div className="auto-tracking-compare"><article><h4>当前报告</h4><p>{selected.exam_date} · {selected.modality}</p><p>{selected.location} · {selected.finding_type} · {selected.size_mm} mm</p><blockquote>{selected.source_text}</blockquote></article><article><h4>历史记录</h4>{comparison?comparison.points.map(p=><div key={p.finding_id}><p>{p.exam_date} · {p.size_mm} mm</p><blockquote>{p.source_text}</blockquote></div>):<p>独立追踪，保留当前原文与更正依据。</p>}</article></div><label>核实依据<textarea aria-label="关联更正说明" value={note} onChange={e=>setNote(e.target.value)} minLength={5} maxLength={1000}/></label><p className="care-muted">请先核对原报告；更正会保存原关联与审核记录。</p><button className="button primary" disabled={busy||note.trim().length<5} onClick={()=>void correct()}>保存关联更正</button><button className="text-button" onClick={()=>setFocus(null)}>取消</button></section>}
 <h3>已确认病灶的变化时间轴</h3><p className="care-muted">只连接已确认的记录，关联待核实的观察不加入曲线。</p>{(timeline?.tracks||[]).map(confirmedTrack).filter(t=>t.points.length).map(t=><article key={t.id}><span className="care-chip">追踪 #{t.id}</span>{t.points.length>=2?renderTrack(t):<p>已记录该病灶 · {t.points[0].size_mm} mm · 单次已确认记录，暂不绘制曲线。</p>}</article>)}
 </section>
}
