import { useCallback, useEffect, useState } from 'react'
import { ArrowRight, Check, ClipboardCheck, GitBranchPlus, Info, Link2, LoaderCircle, RefreshCw } from 'lucide-react'
import { api } from './api'
import type { AssociationCandidate, AssociationCandidates, UnlinkedFinding } from './types'

const organNames: Record<string, string> = { lung: '肺部', liver: '肝脏', breast: '乳腺', thyroid: '甲状腺' }

export function AssociationWorkbench({
  patientId,
  refreshKey,
  onConfirmed,
  onOpenReport,
}: {
  patientId: number
  refreshKey: string
  onConfirmed: () => void
  onOpenReport: (id: number) => void
}) {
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

  return (
    <section className="association-workspace">
      <div className="workflow-intro">
        <div>
          <span className="workflow-eyebrow">
            <Link2 size={16} /> 跨年记录 · 关联核对与轨迹管理
          </span>
          <h2>相近的记录先核对再关联，首次发现可新建轨迹。</h2>
          <p>位置、类型和检查方式一致时列出跨年候选；新患者首份报告或新病灶可在核对后新建观察轨迹。</p>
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
          {data.items.length > 0 && (
            <div className="association-list">
              {data.items.map(candidate => (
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
                  <div className="association-comparison">
                    <div>
                      <span>新上传观察</span>
                      <strong>
                        {candidate.size_mm}
                        <small> mm</small>
                      </strong>
                      <p>{candidate.exam_date}</p>
                      <small>{candidate.report_code}</small>
                    </div>
                    <ArrowRight size={24} />
                    <div>
                      <span>拟加入的既有轨迹</span>
                      <strong>{candidate.track_label}</strong>
                      <p>
                        最近记录 {candidate.reference_exam_date} · {candidate.reference_size_mm} mm
                      </p>
                      <small>轨迹 #{candidate.track_id}</small>
                    </div>
                  </div>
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
                {data.unlinked_findings.map(item => (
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
            data.items.length === 0 && (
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
