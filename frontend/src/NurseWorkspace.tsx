import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { ArrowLeft, ArrowUpRight, BookOpen, CalendarDays, ChevronRight, FileText, Search, Sparkles, Users } from 'lucide-react'
import { AutoTracking } from './AutoTracking'
import { NurseKnowledgeAndMemory, NurseTicketInbox } from './NurseAgentHub'
import { adviceApi } from './adviceApi'
import type { Advice } from './adviceApi'
import { ExaminationFollowups } from './ExaminationCards'
import { RuleLibrary } from './RuleLibrary'
import type { Patient, Report, Task, Timeline, Track, View } from './types'
import './care-workspace.css'

export function NurseWorkspace({ view, patients, patient, reports, timeline, tasks, queue, openTicketsCount, navigate, onSelectPatient, onOpenReport, refresh, renderTrack }: {
 view:View;patients:Patient[];patient:Patient|null;reports:Report[];timeline:Timeline|null;tasks:Task[];queue:Report[];openTicketsCount:number
 navigate:(view:View)=>void;onSelectPatient:(id:number)=>void;onOpenReport:(id:number)=>void;refresh:()=>void;renderTrack:(track:Track)=>ReactNode
}) {
 const [patientQuery,setPatientQuery]=useState('')
 const [patientOpen,setPatientOpen]=useState<number|null>(null)
 const [patientTab,setPatientTab]=useState<'reports'|'associations'|'followup'|'history'>('reports')
 const [knowledgeTab,setKnowledgeTab]=useState<'tickets'|'cards'>('tickets')
 const [ticketId,setTicketId]=useState<number|null>(null)
 const [knowledgeVersion,setKnowledgeVersion]=useState(0)
 const [queueOnly,setQueueOnly]=useState(false)
 const [followupQueue,setFollowupQueue]=useState<Advice[]|null>(null)
 const [queueError,setQueueError]=useState('')
 useEffect(()=>{adviceApi.queue().then(v=>{setFollowupQueue(v);setQueueError('')}).catch(e=>setQueueError(e.message))},[tasks,reports])
 const goPatient=(id:number, tab:typeof patientTab='reports')=>{setPatientOpen(id);setPatientTab(tab);onSelectPatient(id);navigate('patients')}
 const pendingAdvice=(followupQueue||[]).filter(t=>t.status==='pending')
 const patientGroup=<section className="care-work-group"><div className="care-heading"><div><span className="care-eyebrow">01 · 患者服务</span><h2>围绕患者，处理每一步随访</h2><p>核对报告、确认病灶归属、跟进复查安排。</p></div><Users size={28}/></div><div className="care-subtasks">
   <button className={queue.length>0?'has-todo':undefined} onClick={()=>{setPatientOpen(null);setQueueOnly(true);navigate('patients')}}><FileText size={20}/><strong>报告待核对</strong><b>{queue.length}<small> 份报告</small></b></button>
   <button onClick={()=>{setPatientOpen(null);setQueueOnly(false);setPatientTab('associations');navigate('patients')}}><Users size={20}/><strong>病灶追踪</strong><p>自动归档，疑点再核实</p></button>
   <button onClick={()=>{setPatientOpen(null);setQueueOnly(false);setPatientTab('followup');navigate('patients')}}><CalendarDays size={20}/><strong>随访与复查</strong><p>Agent 草案与护士确认</p></button>
   <button className={pendingAdvice.length>0?'has-todo':undefined} onClick={()=>{if(pendingAdvice.length>0){goPatient(pendingAdvice[0].patient_id,'followup')}else{setPatientOpen(null);setQueueOnly(false);setPatientTab('followup');navigate('patients')}}}><CalendarDays size={20}/><strong>确认随访方案</strong><b>{followupQueue===null?'…':pendingAdvice.length}<small> 项待确认</small></b></button>
 </div>{queueError&&<p className="form-error">{queueError}</p>}</section>
 return <div className="nurse-workspace">
  {view==='home'&&<><div className="care-welcome"><span className="care-eyebrow">NURSING WORKSPACE</span><h2>把待办归到业务里，让每一步有据可查。</h2><p>从下方工作分区进入处理，操作记录回到患者档案与知识卡片。</p></div>{patientGroup}<div className="care-work-columns"><section className="care-work-group"><div className="care-heading"><div><span className="care-eyebrow">02 · AI知识处理</span><h2>问题核实，沉淀为可追溯的知识</h2></div><Sparkles size={24}/></div><button className={`care-jump${openTicketsCount>0?' has-todo':''}`} onClick={()=>{setKnowledgeTab('tickets');navigate('knowledge')}}><strong>待确认问题</strong><span>{openTicketsCount} 项 <ChevronRight size={16}/></span></button><button className="care-jump" onClick={()=>{setKnowledgeTab('cards');navigate('knowledge')}}><strong>知识卡片与审核</strong><ArrowUpRight size={17}/></button><p className="care-muted">答复可定向回到原会话，经审核的通用内容再进入知识库。</p></section><section className="care-work-group"><div className="care-heading"><div><span className="care-eyebrow">03 · 医学依据维护</span><h2>规则资料与版本</h2></div><BookOpen size={24}/></div><button className="care-jump" onClick={()=>navigate('rules')}><strong>查看规则、来源与待审问题</strong><ArrowUpRight size={17}/></button><p className="care-muted">来源核查与医学审批分别保留，未审核规则不会因知识入库自动启用。</p></section></div></>}
  {view==='patients'&&<>
   {patientOpen===null?<><div className="care-heading"><div><h2>患者档案</h2><p>选择患者后，集中处理报告、病灶追踪与随访。</p></div><span className="care-chip">{patients.length} 位患者</span></div><div className="care-toolbar"><label className="search-field"><Search size={16}/><input aria-label="搜索患者档案" placeholder="姓名或档案编号" value={patientQuery} onChange={e=>setPatientQuery(e.target.value)}/></label><label><input type="checkbox" checked={queueOnly} onChange={e=>setQueueOnly(e.target.checked)}/> 仅看有待核对报告的患者</label></div><div className="care-patient-grid">{patients.filter(p=>(!queueOnly||queue.some(r=>r.patient_id===p.id))&&`${p.display_name} ${p.patient_code}`.toLowerCase().includes(patientQuery.toLowerCase())).map(p=>{const pendingCount=queue.filter(r=>r.patient_id===p.id).length;return <button className={`care-patient-card${pendingCount>0?' has-todo':''}`} key={p.id} onClick={()=>goPatient(p.id,patientTab)}><div className="care-heading"><span className="avatar">{p.display_name.slice(0,1)}</span><ChevronRight size={18}/></div><h3>{p.display_name}</h3><p>{p.sex} · {p.birth_year} 年出生</p><p>{p.patient_code}</p><span className={`care-chip${pendingCount>0?' has-todo':''}`}>{pendingCount} 份待核对报告</span>{p.is_synthetic&&<small>合成演示数据</small>}</button>})}</div>{!patients.length&&<div className="care-empty">暂无患者档案。</div>}</>:<>
    <button className="text-button" onClick={()=>setPatientOpen(null)}><ArrowLeft size={15}/>返回患者列表</button>
    {patient?.id!==patientOpen?<div className="care-empty">正在读取患者档案…</div>:<><div className="care-heading"><div><h2>{patient.display_name}的档案</h2><p>{patient.patient_code} · {patient.sex} · {patient.birth_year} 年出生 {patient.is_synthetic?'· 合成演示数据':''}</p></div><span className="care-chip">{reports.length} 份报告</span></div><div className="care-tabs" role="tablist" aria-label="患者档案分区">{([['reports','报告核对'],['associations','病灶追踪'],['followup','随访计划'],['history','处理记录']] as const).map(([id,label])=><button role="tab" aria-selected={patientTab===id} className={patientTab===id?'active':''} key={id} onClick={()=>setPatientTab(id)}>{label}</button>)}</div>
     {patientTab==='reports'&&<section className="panel"><h3>报告与提取记录</h3><p className="care-muted">点击报告，左右核对原文及提取病灶，保存信息审核记录。</p>{[...reports].sort((a,b)=>b.exam_date.localeCompare(a.exam_date)).map(r=><button className="care-report-row" key={r.id} onClick={()=>onOpenReport(r.id)}><FileText size={22}/><div><strong>{r.title}</strong><p>{r.exam_date} · {r.modality} · {r.findings.length} 条病灶观察</p></div><span className="care-chip">{r.review_status==='information_checked'?'信息已核对':r.review_status==='needs_correction'?'待修正':'待护士核对'}</span><ChevronRight size={16}/></button>)}{!reports.length&&<div className="care-empty">尚未上传报告。</div>}</section>}
     {patientTab==='associations'&&<AutoTracking key={patient.id} patientId={patient.id} reports={reports} timeline={timeline} onChanged={refresh} onOpenReport={onOpenReport} renderTrack={renderTrack}/>}
     {patientTab==='followup'&&<ExaminationFollowups key={patient.id} patientId={patient.id} reports={reports} tasks={tasks} onChanged={refresh} onOpenReport={onOpenReport}/>}
     {patientTab==='history'&&<section className="panel"><h3>审核与处理记录</h3>{reports.flatMap(r=>r.reviews.map(v=>({...v,title:r.title}))).sort((a,b)=>b.created_at.localeCompare(a.created_at)).map(v=><article className="care-task-card" key={v.id}><strong>{v.title} · {v.action==='information_checked'?'信息已核对':v.action==='followup_advice_confirmed'?'随访建议已确认':v.action==='association_confirmed'?'关联已核对':v.action==='followup_plan_published'?'已发布随访计划':v.action==='followup_result_checked'?'复查结果已核对':v.action}</strong><p>{v.note}</p><small>{new Date(v.created_at).toLocaleString('zh-CN')} · {v.reviewer_name||`审核人 #${v.reviewer_id}`}</small></article>)}</section>}
    </>}
   </>}
  </>}
  {(view==='knowledge'||view==='tickets')&&<><div className="care-heading"><div><span className="care-eyebrow">AI KNOWLEDGE</span><h2>AI知识库</h2><p>问题核实 → 护士答复 → 审核沉淀 → 知识复用</p></div><span className="care-chip">来源随卡片保留</span></div><div className="care-tabs" role="tablist" aria-label="AI知识库分区"><button role="tab" aria-selected={knowledgeTab==='tickets'} className={knowledgeTab==='tickets'?'active':''} onClick={()=>setKnowledgeTab('tickets')}>待确认问题 · {openTicketsCount}</button><button role="tab" aria-selected={knowledgeTab==='cards'} className={knowledgeTab==='cards'?'active':''} onClick={()=>setKnowledgeTab('cards')}>知识卡片</button></div>{knowledgeTab==='tickets'?<NurseTicketInbox initialTicketId={ticketId} onResolved={()=>{refresh();setKnowledgeVersion(v=>v+1)}} onOpenReport={onOpenReport}/>:<NurseKnowledgeAndMemory key={knowledgeVersion} onGoToTickets={()=>setKnowledgeTab('tickets')} onOpenTicket={id=>{setTicketId(id);setKnowledgeTab('tickets')}}/>}</>}
  {view==='rules'&&<RuleLibrary onGoToTickets={()=>{setKnowledgeTab('tickets');navigate('knowledge')}}/>}
 </div>
}
