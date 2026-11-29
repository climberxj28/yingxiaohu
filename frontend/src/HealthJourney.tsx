import { useState } from 'react'
import type { ReactNode } from 'react'
import { CalendarDays, ChevronDown, FileText, ShieldCheck } from 'lucide-react'
import type { Report, Task, Timeline, Track } from './types'
import './care-workspace.css'
import { reportMatchesOrgan } from './HandDrawnBodyMap'

export function confirmedTrack(track: Track): Track {
  const points = track.points.filter(p => p.link_review_status === 'association_confirmed').filter((p,_,rows)=>!rows.some(other=>other.exam_date===p.exam_date&&other.finding_id>p.finding_id))
    .sort((a, b) => a.exam_date.localeCompare(b.exam_date) || a.finding_id - b.finding_id)
    .map((p, index, list) => ({ ...p, delta_mm: index ? Math.round((p.size_mm - list[index - 1].size_mm) * 100) / 100 : null }))
  return { ...track, points }
}

export function HealthJourney({ reports, timeline, tasks, organ = 'all', onOpenReport, renderTrack }: {
  reports: Report[]; timeline: Timeline | null; tasks: Task[]; organ?: string
  onOpenReport: (reportId: number) => void; renderTrack: (track: Track) => ReactNode
}) {
  const [expanded, setExpanded] = useState<number | null>(null)
  const tracks = (timeline?.tracks || []).filter(t => organ === 'all' || t.organ === organ)
  const matchingReports = reports.filter(r => reportMatchesOrgan(r, organ))
  const pending = matchingReports.flatMap(r => r.findings.filter(f => {
    const link = tracks.flatMap(t => t.points).find(p => p.finding_id === f.id)
    return !link || link.link_review_status !== 'association_confirmed'
  }).map(f => ({ report: r, finding: f })))
  const events = matchingReports.flatMap(r => [
    { key: `report-${r.id}`, date: r.exam_date, type: 'report', title: tasks.some(t=>t.workflow?.result_report_id===r.id) ? `复查结果：${r.title}` : r.title, detail: `${r.modality} · ${r.institution}`, report: r },
    ...r.reviews.filter(v => ['information_checked','followup_advice_confirmed'].includes(v.action)).map(v => ({ key: `review-${v.id}`, date: v.created_at, type: v.action==='followup_advice_confirmed'?'plan':'review', title: v.action==='followup_advice_confirmed'?'护士已确认下一次随访建议':'护士完成报告信息核对', detail: `${v.reviewer_name || '护理团队'} · ${v.note}`, report: r })),
  ]).concat(organ === 'all' ? tasks.filter(t => ['published','scheduled','in_progress','performed','result_submitted','completed'].includes(t.status) && t.due_date).map(t => ({key:`task-${t.id}`,date:t.workflow?.published_at||t.due_date!,type:'plan',title:`已确认安排：${t.title}`,detail:`计划日期：${t.due_date}（不表示检查已完成）`,report:null as unknown as Report})) : [])
    .sort((a,b) => a.date.localeCompare(b.date) || a.key.localeCompare(b.key))
  return <div className="health-journey">
    <div className="care-heading"><div><h2>健康时间轴</h2><p>按日期查看报告、核对记录与已确认安排，点击病灶展开历年趋势。</p></div><span className="care-chip">{events.length} 条事件</span></div>
    <p className="journey-legend">检查报告 → 护士核对 → 已确认的复查安排 → 新检查结果</p>
    <p className="care-muted">仅展示实际记录。上传报告后更新下一次随访建议，护士确认的安排会留在时间轴中。</p>
    <ol className="journey-events">{events.map(event => <li key={event.key} className={`journey-event ${event.type}`}>
      <span className="journey-dot">{event.type === 'review' ? <ShieldCheck size={15}/> : event.type === 'plan' ? <CalendarDays size={15}/> : <FileText size={15}/>}</span>
      <time>{event.date.slice(0,10)}</time><article><div className="care-heading"><h3>{event.title}</h3><span className="care-chip">{event.type === 'report' ? event.report.review_status === 'information_checked' ? '信息已核对' : '待护士核对' : event.type === 'review' ? '核对记录' : '已确认安排'}</span></div><p>{event.detail}</p>
      {event.type === 'report' && <><button className="text-button" onClick={() => onOpenReport(event.report.id)}>查看报告原文</button><div className="journey-findings">{event.report.findings.filter(f => organ === 'all' || f.organ === organ).map(f => {
        const track = tracks.find(t => t.points.some(p => p.finding_id === f.id && p.link_review_status === 'association_confirmed'))
        return <button key={f.id} onClick={() => setExpanded(expanded === f.id ? null : f.id)} aria-expanded={expanded === f.id}>观察 #{f.id} · {f.location} · {f.size_mm} mm <span>{track ? `追踪 #${track.id}` : '关联待核实'}</span><ChevronDown size={14}/></button>
      })}</div>{event.report.findings.filter(f => expanded === f.id).map(f => {
        const track = tracks.find(t => t.points.some(p => p.finding_id === f.id && p.link_review_status === 'association_confirmed'))
        return <div className="journey-trend" key={f.id}>{track ? <><p className="care-muted">仅连接已确认的观察点；尺寸变化不等同于医学诊断。</p>{confirmedTrack(track).points.length>=2?renderTrack(confirmedTrack(track)):<p>已记录该病灶，目前只有一次已确认记录，暂不绘制变化曲线。</p>}</> : <p>这条观察的跨年归属尚未核实，暂不接入已有曲线。原文：{f.source_text}</p>}</div>
      })}</>}
      </article></li>)}</ol>
    {!events.length && <div className="care-empty">暂无该部位的健康事件，上传报告后会在这里显示。</div>}
    <section className="journey-pending"><h3>独立观察 · 关联待核实 <span className="care-chip">{pending.length} 条</span></h3><p className="care-muted">以下记录单独展示，不参与任何已确认病灶的曲线或尺寸差值计算。</p>{pending.map(({finding:f,report:r}) => <button key={f.id} onClick={() => onOpenReport(r.id)}><span>{r.exam_date} · 观察 #{f.id}</span><strong>{f.location} · {f.size_mm} mm</strong><small>关联待核实 · 查看报告</small></button>)}{!pending.length && <p className="care-muted">当前没有待核实的独立观察。</p>}</section>
  </div>
}
