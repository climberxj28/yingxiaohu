import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { ArrowLeft, ArrowUpRight, CalendarDays, Check, ChevronRight, ClipboardList, FileText, Plus, Search } from 'lucide-react'
import { HandDrawnBodyMap, reportMatchesOrgan } from './HandDrawnBodyMap'
import { FollowupBoard } from './FollowupBoard'
import { HealthJourney } from './HealthJourney'
import { PatientReportReader } from './PatientReportReader'
import { ReportMediaPanel } from './ReportMediaPanel'
import type { FollowUpAssessment, Report, Task, Timeline, Track, View } from './types'
import './patient-workspace.css'

const organs: Record<string, string> = { lung: '肺部', liver: '肝脏', breast: '乳腺', thyroid: '甲状腺' }
const reportStatus = (r: Report) => r.review_status === 'information_checked' ? '信息已核对' : r.review_status === 'needs_correction' ? '待修正' : '待护士核对'
const formalStatuses = new Set(['published', 'scheduled', 'in_progress', 'performed', 'result_submitted', 'completed'])

export function PatientWorkspace({ view, reports, timeline, tasks, assessment, navigate, renderTrack, onOpenOriginal, onRefresh, onResultUpload, patientId }: {
  patientId:number; onRefresh:()=>void; onResultUpload:(taskId:number)=>void
  view: View; reports: Report[]; timeline: Timeline | null; tasks: Task[]; assessment: FollowUpAssessment | null
  navigate: (view: View) => void; renderTrack: (track: Track, onSelect: (reportId: number) => void) => ReactNode; onOpenOriginal: (report: Report) => void
}) {
  const [organ, setOrgan] = useState('all')
  const [query, setQuery] = useState('')
  const [oldestFirst, setOldestFirst] = useState(false)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [showExplanation, setShowExplanation] = useState(false)
  useEffect(() => { if (view !== 'reports') setSelectedId(null) }, [view])
  const sorted = [...reports].sort((a, b) => (oldestFirst ? 1 : -1) * (a.exam_date.localeCompare(b.exam_date) || a.id - b.id))
  const filtered = sorted.filter(r => `${r.title} ${r.exam_date} ${r.report_code}`.toLowerCase().includes(query.toLowerCase()))
  const selected = reports.find(r => r.id === selectedId)
  const tracks = (timeline?.tracks || []).filter(t => organ === 'all' || t.organ === organ)
  const activeTasks = tasks.filter(t => t.workflow && formalStatuses.has(t.status) && t.status !== 'completed')
  const myTasks = activeTasks.filter(t=>['published','scheduled','performed'].includes(t.status))
  const pendingTasks = tasks.filter(t => t.status === 'awaiting_review')
  const needsUpload = !reports.length
  const trackFor = (findingId: number) => timeline?.tracks.find(t => t.points.some(p => p.finding_id === findingId && p.link_review_status === 'association_confirmed'))
  const openReport = (id: number) => { setSelectedId(id); setShowExplanation(false); navigate('reports') }

  const followup = <section className="pw-followup" aria-label="复查建议">
    <div className="pw-section-head"><div><span className="pw-eyebrow">下一步 · 随访管理</span><h2>复查建议与安排</h2></div><span className="pw-badge">{activeTasks.length ? `${activeTasks.length} 项已确认安排` : '待护士确认'}</span></div>
    <h3>{activeTasks.length ? '按已确认的计划，安排下一次检查' : tasks.some(t=>t.workflow&&t.status==='completed') ? '本轮复查已完成，后续安排见任务记录' : reports.length ? '报告已归档，等待护士确认复查计划' : '先上传报告，建立你的健康记录'}</h3>
    <p>{activeTasks.length ? '复查项目与计划日期以护士发布的任务为准，点击查看每一项的办理进度。' : '当前没有已发布的复查安排。报告信息核对、候选评估和正式随访计划分别记录；未审核建议不会作为正式医嘱展示。'}</p>
    {activeTasks.map(t => <div className="pw-plan-brief" key={t.id}><strong>{t.title}</strong><span>{t.due_date ? `计划日期：${t.due_date}` : '具体日期待补充'}</span></div>)}
    <div className="pw-inline-actions"><button className="button primary" onClick={() => navigate(needsUpload ? 'intake' : 'tasks')}>{needsUpload ? '上传首份报告' : '查看我的复查'}<ChevronRight size={16}/></button><small>规则与个体计划均需审核后使用</small></div>
    {assessment && <details className="pw-source-note"><summary>查看候选评估记录信息</summary><p>记录时间：{new Date(assessment.created_at).toLocaleString('zh-CN')} · 规则版本：{assessment.rule_version}。候选结果待护士审核，尚不能据此确认关注等级或复查间隔。</p></details>}
  </section>

  return <div className="patient-workspace">
    {view === 'home' && <>
      <div className="pw-welcome"><div><span className="pw-eyebrow">YOUR HEALTH, ONE STEP AT A TIME</span><h2>把每一次检查，连成清晰的健康记录。</h2><p>看看身体的变化，也知道下一步该做什么。</p></div><button className="button primary" onClick={() => navigate('intake')}><Plus size={17}/>上传新报告</button></div>
      <div className="pw-shortcuts" aria-label="快捷功能">
        {[{ title: '我的报告', value: reports.length, unit: '份报告', icon: FileText, target: 'reports' as View, note: '查看原件与提取结果' }, { title: '我的复查', value: activeTasks.length, unit: '项进行中', icon: CalendarDays, target: 'tasks' as View, note: '计划日期与当前进度' }, { title: '待我处理', value: (needsUpload ? 1 : 0) + myTasks.length, unit: '项需要操作', icon: ClipboardList, target: 'actions' as View, note: '上传资料与办理指引' }].map(c => <button className="pw-shortcut" key={c.title} onClick={() => navigate(c.target)}><span className="pw-shortcut-top"><c.icon size={21}/><ArrowUpRight size={17}/></span><strong>{c.title}</strong><span><b>{c.value}</b> {c.unit}</span><small>{c.note}</small></button>)}
      </div>
      <div className="pw-overview-grid"><aside className="pw-body"><HandDrawnBodyMap reports={reports} selectedOrgan={organ} onSelectOrgan={setOrgan}/><p className="pw-caption">器官示意与报告检索入口，不代表真实影像位置。数量表示相关报告数，不表示病灶数。</p><button className="text-button" onClick={() => { setQuery(''); navigate('reports') }}>查看全部报告<ChevronRight size={15}/></button></aside>
        <div className="pw-overview-stack">{followup}<section className="panel pw-tracking"><div className="pw-section-head"><div><span className="pw-eyebrow">跨年记录 · 逐个观察</span><h2>病灶追踪与健康时间轴</h2></div><span className="pw-badge">{tracks.length} 条记录</span></div><p className="pw-muted">点击左侧器官筛选。追踪编号用于串联观察，跨年关联状态单独标注。</p>
          <HealthJourney reports={reports} timeline={timeline} tasks={tasks} organ={organ} onOpenReport={openReport} renderTrack={track=>renderTrack(track,openReport)}/>

          {organ !== 'all' && <div className="pw-related"><h3>这个部位的相关报告</h3>{reports.filter(r => reportMatchesOrgan(r, organ)).map(r => <button key={r.id} onClick={() => openReport(r.id)}>{r.exam_date} · {r.title}<ChevronRight size={14}/></button>)}</div>}
        </section></div></div>
    </>}

    {view === 'reports' && <>
      {!selected ? <><div className="pw-section-head"><div><h2>我的报告档案</h2><p className="pw-muted">按检查日期整理，点击卡片对照原报告与逐项提取结果。</p></div><button className="button primary" onClick={() => navigate('intake')}><Plus size={17}/>上传报告</button></div><div className="pw-report-tools"><label className="search-field"><Search size={17}/><input aria-label="搜索我的报告" placeholder="搜索年份、报告名称或编号" value={query} onChange={e => setQuery(e.target.value)}/></label><select aria-label="报告排序" value={oldestFirst ? 'asc' : 'desc'} onChange={e => setOldestFirst(e.target.value === 'asc')}><option value="desc">最近检查优先</option><option value="asc">最早检查优先</option></select><span>{filtered.length} 份报告</span></div><div className="pw-report-grid">{filtered.map(r => <button className="pw-report-card" key={r.id} onClick={() => {setSelectedId(r.id); setShowExplanation(false)}}><div className="pw-section-head"><span className="pw-report-date">{r.exam_date}</span><span className="pw-badge">{reportStatus(r)}</span></div><FileText size={29}/><h3>{r.title}</h3><p>{r.institution} · {r.modality}</p><div className="pw-findings">{r.findings.map(f => <span key={f.id}>观察 #{f.id} · {organs[f.organ] || f.organ} · {f.size_mm} mm</span>)}</div><small>{r.report_code}</small><span className="pw-card-footer">对照原报告与提取结果<ArrowUpRight size={17}/></span></button>)}</div>{!filtered.length && <div className="pw-empty"><FileText size={30}/><h3>{reports.length ? '没有匹配的报告' : '还没有检查报告'}</h3><p>上传 PDF 或报告照片，提取后由护士核对。</p><button className="button primary" onClick={() => navigate('intake')}>上传报告</button></div>}</> : <>
        <button className="text-button" onClick={() => setSelectedId(null)}><ArrowLeft size={16}/>返回报告列表</button>
        <div className="pw-section-head"><div><h2>{selected.title}</h2><p className="pw-muted">{selected.exam_date} · {selected.institution} · {selected.report_code}</p></div><span className="pw-badge">{reportStatus(selected)}</span></div>
        <div className="pw-comparison"><section className="panel"><h3>原报告 · 来源凭据</h3><ReportMediaPanel report={selected} isNurse={false}/>{!selected.evidence?.original_file && <p className="pw-caption">此记录未附原始文件，以下为保存的报告原文。</p>}<pre className="pw-original">{selected.source_text}</pre><button className="text-button" onClick={() => onOpenOriginal(selected)}>查看原件及审核记录<ChevronRight size={14}/></button></section><section className="panel"><h3>提取结果 · 逐项核对</h3><p className="pw-muted">观察编号与跨年追踪编号分别保留。信息核对不代表医学评估已批准。</p>{selected.findings.map(f => { const track = trackFor(f.id); return <article className="pw-extraction" key={f.id}><div className="pw-section-head"><strong>观察 #{f.id} · {organs[f.organ] || f.organ}</strong><span className="pw-badge">{f.size_mm} mm</span></div><h4>{f.location} · {f.finding_type}</h4><blockquote>{f.source_text}</blockquote><p>{track ? `已确认追踪 #${track.id} · ${track.label}` : '尚未关联跨年追踪，等待护士核对'}</p></article>})}{!selected.findings.length && <p className="pw-muted">尚无结构化病灶记录，等待护士核对原报告。</p>}</section></div>
        <section className="panel"><button className="text-button" aria-expanded={showExplanation} onClick={() => setShowExplanation(!showExplanation)}>通俗解读与咨询护士<ChevronRight size={16}/></button>{showExplanation && <PatientReportReader key={selected.id} report={selected} onOpenOriginalDialog={() => onOpenOriginal(selected)}/>}</section>
      </>}
    </>}

    {view === 'tasks' && <FollowupBoard role="patient" patientId={patientId} reports={reports} timeline={timeline} tasks={tasks} onChanged={onRefresh} onUpload={onResultUpload} onOpenReport={openReport}/>}

    {view === 'actions' && <><div className="pw-section-head"><div><h2>待我处理</h2><p className="pw-muted">需要你操作的事项，与等待护士处理的事项分开展示。</p></div><ClipboardList size={24}/></div><section className="panel"><h3>需要我操作</h3>{needsUpload ? <div className="pw-action-row"><div><strong>上传首份报告</strong><p>拍照或上传 PDF，建立第一份健康记录。</p></div><button className="button primary" onClick={() => navigate('intake')}>去上传</button></div> : myTasks.length ? myTasks.map(t=><div className="pw-action-row" key={t.id}><div><strong>{t.title}</strong><p>{t.status==='performed'?'检查已登记，请上传并回传报告':t.workflow?.overdue?'计划已逾期，请更新进度或反馈情况':'查看安排并登记办理进度'}</p></div><button className="button primary" onClick={()=>navigate('tasks')}>去办理</button></div>) : <div className="pw-empty"><Check size={28}/><h3>暂时没有需要你操作的事项</h3><p>新报告可以随时上传；正式复查安排请查看“我的复查”。</p></div>}</section><section className="panel"><h3>等待护理团队处理</h3>{reports.filter(r => r.review_status !== 'information_checked').map(r => <div className="pw-action-row" key={r.id}><div><strong>{r.title}</strong><p>{r.exam_date} · {reportStatus(r)}</p></div><button className="text-button" onClick={() => openReport(r.id)}>查看报告<ChevronRight size={15}/></button></div>)}{tasks.filter(t=>t.status==='result_submitted'||t.status==='awaiting_review').map(t => <div className="pw-action-row" key={t.id}><div><strong>{t.title}</strong><p>{t.status==='result_submitted'?'复查结果已回传，等待护士核对':'等待确认复查内容及计划日期'}</p></div><button className="text-button" onClick={() => navigate('tasks')}>查看进度<ChevronRight size={15}/></button></div>)}{!pendingTasks.length && !reports.some(r => r.review_status !== 'information_checked') && <p className="pw-muted">暂无待处理记录。</p>}</section></>}
  </div>
}
