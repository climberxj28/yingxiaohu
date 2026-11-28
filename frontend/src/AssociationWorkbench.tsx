import { useCallback, useEffect, useState } from 'react'
import { Check, ClipboardCheck, GitBranchPlus, Info, Link2, LoaderCircle, RefreshCw } from 'lucide-react'
import { api } from './api'
import type { AssociationCandidate, AssociationCandidates, UnlinkedFinding, Report, Timeline } from './types'

const organNames: Record<string, string> = { lung: '肺部', liver: '肝脏', breast: '乳腺', thyroid: '甲状腺' }

export function AssociationWorkbench({
  reports = [],
  timeline = null,
  patientId,
  refreshKey,
  onConfirmed,
  onOpenReport,
}: {
  reports?: Report[]
  timeline?: Timeline | null
  patientId: number
  refreshKey: string
  onConfirmed: () => void
  onOpenReport: (id: number) => void
}) {
  const [focusId, setFocusId] = useState<number|null>(null)
  const [pendingReviewId, setPendingReviewId] = useState<number|null>(null)
  const [data, setData] = useState<AssociationCandidates | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<AssociationCandidate | null>(null)
  const [creatingFor, setCreatingFor] = useState<UnlinkedFinding | null>(null)
  const [trackLabel, setTrackLabel] = useState('')
  const [note, setNote] = useState('')
  const [checked, setChecked] = useState(false)
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      setData(await api.associationCandidates(patientId))
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取候选失败')
    } finally {
      setLoading(false)
    }
  }, [patientId])

  useEffect(() => {
    void load()
  }, [load, refreshKey])

  const confirm = async () => {
    if (!selected || saving || !checked || note.trim().length < 5) return
    setSaving(true)
    setError('')
    try {
      const result = await api.confirmAssociation(selected.finding_id, selected.track_id, note.trim())
      setNotice(result.notice || '关联信息已核对，已加入观察轨迹；医学评估与随访计划仍未启用。')
      setSelected(null)
      setNote('')
      setChecked(false)
      await load()
      onConfirmed()
    } catch (e) {
      setError(e instanceof Error ? e.message : '确认失败，请重试。')
    } finally {
      setSaving(false)
    }
  }

  const createTrack = async () => {
    if (!creatingFor || saving || note.trim().length < 5) return
    setSaving(true)
    setError('')
    try {
      const result = await api.createTrack(creatingFor.finding_id, trackLabel.trim() || undefined, note.trim())
      setNotice(result.notice || '已新建观察轨迹并加入时间轴。')
      setCreatingFor(null)
      setTrackLabel('')
      setNote('')
      await load()
      onConfirmed()
    } catch (e) {
      setError(e instanceof Error ? e.message : '新建轨迹失败，请重试。')
    } finally {
      setSaving(false)
    }
  }

  const pendingLinks = (timeline?.tracks || []).flatMap(t=>t.points.filter(p=>p.link_review_status!=='association_confirmed').map(p=>({track:t,point:p})))
  const evidencePair = (findingId:number, referenceId?:number) => {
    const newReport=reports.find(r=>r.findings.some(f=>f.id===findingId))
    const oldReport=reports.find(r=>r.findings.some(f=>f.id===referenceId))
    return <div className="care-association-pair">{[{r:newReport,id:findingId,title:'新报告中的记录'},{r:oldReport,id:referenceId,title:'历史候选记录'}].map(({r,id,title})=>{const f=r?.findings.find(f=>f.id===id);return <section key={title}><h3>{title}</h3>{r&&f&&<span className="care-chip">{title==='历史候选记录' ? (timeline?.tracks.flatMap(t=>t.points).find(p=>p.finding_id===id)?.link_review_status==='association_confirmed' ? '历史关联已核对' : '历史关联待核实') : (r.review_status==='information_checked'?'报告信息已核对':'报告待信息核对')}</span>}{r&&f?<><p>{r.exam_date} · {organNames[f.organ]||f.organ} · {r.modality}</p><strong>{f.location}</strong><p>{f.finding_type} · {f.size_mm} mm</p><blockquote>{f.source_text}</blockquote><button className="text-button" onClick={()=>onOpenReport(r.id)}>查看完整报告与核对记录</button></>:<p>此轨迹尚无更早观察，可作为首条记录核对；不虚构历史对照。</p>}</section>})}</div>
  }
  return (
    <section className="association-workspace">
      <div className="workflow-intro">
        <div>
          <h2>待关联记录与病灶时间轴</h2>
        </div>
        <button className="button secondary" disabled={loading} onClick={() => void load()}>
          <RefreshCw size={16} className={loading ? 'spin' : ''} /> 刷新候选
        </button>
      </div>

      <div className="notice-box">
        <Info size={18} />
        <p>报告须先完成「信息已核对」，才可人工确认加入已有轨迹或新建观察轨迹。确认操作仅用于信息归档，不代表医学诊断。</p>
      </div>

      {notice && (
        <div className="workflow-success" role="status">
          <Check size={18} />
          {notice}
        </div>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      {loading ? (
        <div className="loading-panel" role="status">
          <LoaderCircle className="spin" />
          <p>正在检查未归轨的病灶观察…</p>
        </div>
      ) : !data ? (
        <button className="button secondary" onClick={() => void load()}>
          重新读取
        </button>
      ) : (
        <>
          <div className="care-pending-roster"><h3>待关联记录</h3><p className="care-muted">先选择一条观察，再逐项核对新报告与历史候选。</p>{[...data.unlinked_findings.map(f=>({id:f.finding_id,date:f.exam_date,label:f.location,size:f.size_mm})),...pendingLinks.filter(p=>!data.unlinked_findings.some(f=>f.finding_id===p.point.finding_id)).map(p=>({id:p.point.finding_id,date:p.point.exam_date,label:p.track.location,size:p.point.size_mm}))].map(f=><button className={focusId===f.id?'selected':''} key={f.id} onClick={()=>{setFocusId(f.id);setPendingReviewId(null);setNote('');setChecked(false)}}><span>{f.date} · 观察 #{f.id}</span><strong>{f.label} · {f.size} mm</strong><small>关联待核实</small></button>)}</div>
          {focusId!==null&&pendingLinks.filter(p=>p.point.finding_id===focusId).map(({track,point})=>{const previous=[...track.points].filter(p=>p.exam_date<point.exam_date).sort((a,b)=>b.exam_date.localeCompare(a.exam_date))[0];return <article className="panel" key={point.finding_id}><h3>已有待核实关联 · 追踪 #{track.id}</h3>{evidencePair(point.finding_id,previous?.finding_id)}<p className="care-muted">既有关联尚未确认，不进入患者尺寸曲线。核对后保留原关联证据和本次审核记录。</p>{pendingReviewId===point.finding_id?<div className="association-confirm"><label>核对说明<textarea aria-label="已有关联核对说明" value={note} maxLength={1000} onChange={e=>setNote(e.target.value)}/></label><label><input type="checkbox" checked={checked} onChange={e=>setChecked(e.target.checked)}/>已核对原文、位置、类型和检查方式</label><button className="button primary" disabled={saving||!checked||note.trim().length<5} onClick={async()=>{setSaving(true);setError('');try{const result=await api.reviewExistingAssociation(point.finding_id,track.id,note.trim());setNotice(result.notice);setPendingReviewId(null);await load();onConfirmed()}catch(e){setError(e instanceof Error?e.message:'复核失败')}finally{setSaving(false)}}}>确认已有信息关联</button></div>:<button className="button secondary" disabled={reports.find(r=>r.id===point.report_id)?.review_status!=='information_checked'} onClick={()=>{setPendingReviewId(point.finding_id);setNote('');setChecked(false)}}>复核这条关联</button>}</article>})}
          {focusId!==null && data.items.length > 0 && (
            <div className="association-list">
              {data.items.filter(candidate=>candidate.finding_id===focusId).map(candidate => (
                <article className="panel association-card" key={`${candidate.finding_id}-${candidate.track_id}`}>
                  <div className="association-card-heading">
                    <span className="workflow-eyebrow">跨年候选关联 · 需人工确认</span>
                    <span className={`badge ${candidate.requires_information_check ? 'amber' : 'teal'}`}>
                      {candidate.requires_information_check ? '报告待信息核对' : '报告信息已核对'}
                    </span>
                  </div>
                  <h3>
                    {candidate.location} · {candidate.finding_type}
                  </h3>
                  {evidencePair(candidate.finding_id,candidate.reference_finding_id)}
                  <div className="association-reasons">
                    {candidate.reasons.map((reason, i) => (
                      <span key={i}>
                        <Check size={13} />
                        {reason}
                      </span>
                    ))}
                  </div>
                  <div className="association-card-actions">
                    <button className="text-button" onClick={() => onOpenReport(candidate.report_id)}>
                      <ClipboardCheck size={16} /> 查看原文 / 信息核对
                    </button>
                    <button
                      className="button secondary"
                      disabled={candidate.requires_information_check}
                      onClick={() => {
                        setCreatingFor(null)
                        setSelected(candidate)
                        setNote('')
                        setChecked(false)
                        setError('')
                      }}
                    >
                      <Link2 size={16} /> 核对并加入轨迹
                    </button>
                  </div>
                  {candidate.requires_information_check && (
                    <p className="form-helper">请先打开报告核对原文和字段，保存「信息已核对」后再确认关联。</p>
                  )}
                  {selected?.finding_id === candidate.finding_id && selected?.track_id === candidate.track_id && (
                    <div className="association-confirm">
                      <h4>记录本次关联核对</h4>
                      <p>请核对侧别、具体位置、类型、前后报告与时间，不仅凭尺寸相近确认。</p>
                      <label className="form-label">
                        关联核对说明（5–1000字）
                        <textarea
                          aria-label="关联核对说明（5–1000字）"
                          rows={3}
                          minLength={5}
                          maxLength={1000}
                          value={note}
                          onChange={e => setNote(e.target.value)}
                          placeholder="记录支持关联的原文依据和已核对项目…"
                        />
                      </label>
                      <label className="synthetic-consent">
                        <input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)} />
                        <span>已核对这两条记录的关联信息；此操作仅用于随访信息管理。</span>
                      </label>
                      <div>
                        <button className="button secondary" disabled={saving} onClick={() => setSelected(null)}>
                          取消
                        </button>
                        <button
                          className="button primary"
                          disabled={!checked || note.trim().length < 5 || saving}
                          onClick={() => void confirm()}
                        >
                          {saving ? <LoaderCircle size={16} className="spin" /> : <Check size={16} />} 确认关联并保留记录
                        </button>
                      </div>
                    </div>
                  )}
                </article>
              ))}
            </div>
          )}

          {data.unlinked_findings.length > 0 ? (
            <div className="unlinked-section">
              <h3 className="unlinked-heading">
                <GitBranchPlus size={18} /> 未归轨的病灶观察（可新建观察轨迹）
              </h3>
              <div className="association-list">
                {data.unlinked_findings.filter(item=>item.finding_id===focusId).map(item => (
                  <article className="panel association-card" key={item.finding_id}>
                    <div className="association-card-heading">
                      <span className="workflow-eyebrow">
                        {organNames[item.organ] || item.organ} · {item.modality} · {item.exam_date}
                      </span>
                      <span className={`badge ${item.requires_information_check ? 'amber' : 'teal'}`}>
                        {item.requires_information_check ? '报告待信息核对' : '可新建轨迹'}
                      </span>
                    </div>
                    <h3>
                      {item.location} · {item.finding_type}（{item.size_mm} mm）
                    </h3>
                    <p className="muted">
                      来自报告 {item.report_code}
                      {item.has_candidate_track ? '（上方已有匹配的既有轨迹，通常建议直接加入已有轨迹）' : '（当前患者尚无匹配的既有轨迹，可新建独立观察轨迹）'}
                    </p>
                    <div className="association-card-actions">
                      <button className="text-button" onClick={() => onOpenReport(item.report_id)}>
                        <ClipboardCheck size={16} /> 查看原文 / 信息核对
                      </button>
                      <button
                        className="button secondary"
                        disabled={item.requires_information_check}
                        onClick={() => {
                          setSelected(null)
                          setCreatingFor(item)
                          setTrackLabel(`${organNames[item.organ] || item.organ}观察记录 · ${item.location}`)
                          setNote('')
                          setError('')
                        }}
                      >
                        <GitBranchPlus size={16} /> 新建观察轨迹
                      </button>
                    </div>
                    {creatingFor?.finding_id === item.finding_id && (
                      <div className="association-confirm">
                        <h4>为该观察新建独立轨迹</h4>
                        <label className="form-label">
                          轨迹名称
                          <input
                            maxLength={100}
                            value={trackLabel}
                            onChange={e => setTrackLabel(e.target.value)}
                            placeholder="例如 肺部观察记录 · 右肺上叶尖段"
                          />
                        </label>
                        <label className="form-label" style={{ marginTop: 10 }}>
                          建轨说明（5–1000字）
                          <textarea
                            rows={2}
                            minLength={5}
                            maxLength={1000}
                            value={note}
                            onChange={e => setNote(e.target.value)}
                            placeholder="说明为何作为新轨迹起点（如首次基线检查或新部位病灶）…"
                          />
                        </label>
                        <div>
                          <button className="button secondary" disabled={saving} onClick={() => setCreatingFor(null)}>
                            取消
                          </button>
                          <button
                            className="button primary"
                            disabled={note.trim().length < 5 || saving}
                            onClick={() => void createTrack()}
                          >
                            {saving ? <LoaderCircle size={16} className="spin" /> : <Check size={16} />} 确认新建轨迹
                          </button>
                        </div>
                      </div>
                    )}
                  </article>
                ))}
              </div>
            </div>
          ) : (
            data.items.length === 0 && pendingLinks.length === 0 && (
              <div className="panel empty-state">
                <Link2 size={32} />
                <h3>暂无未归轨的病灶观察</h3>
                <p>当前患者的所有已上传观察均已归属观察轨迹，或等待患者上传新报告。</p>
              </div>
            )
          )}
        </>
      )}

      {data && (
        <p className="catalog-version">
          {data.notice} · 候选方法 {data.matcher_version}
        </p>
      )}
    </section>
  )
}
