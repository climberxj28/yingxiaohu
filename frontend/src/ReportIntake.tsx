import { useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { AlertTriangle, Check, FileSearch, Image as ImageIcon, Info, LoaderCircle, Plus, ScanLine, Trash2 } from 'lucide-react'
import { api } from './api'
import type {
  ExtractedFigure,
  IntakeFinding,
  OcrScanDraft,
  Report,
  ReportIntake as ReportIntakeBody,
  UploadedOriginalFile,
} from './types'

type DraftFinding = Omit<IntakeFinding, 'size_mm'> & {
  size: string
  key: number
  warnings?: string[]
  ocrConfidence?: number | null
  needsNurseConfirmation?: boolean
}

const sourceKindLabels: Record<OcrScanDraft['source_kind'], string> = {
  native_pdf_text: '电子 PDF 无损提取',
  ocr_text: 'RapidOCR 本地扫描识别',
  mixed_pdf_ocr: '电子文本 + OCR 混合提取',
  low_text_image: '低文字/纯影像拦截',
}

const newFinding = (key: number): DraftFinding => ({
  key,
  organ: 'lung',
  location: '',
  finding_type: '结节',
  size: '',
  source_text: '',
  evidence_locator: '第1页',
  measurement_kind: 'unspecified',
  source_unit: 'mm',
})

export function ReportIntake({ patientId, onCreated }: { patientId: number; onCreated: (report: Report) => void }) {
  const [meta, setMeta] = useState({
    report_code: '',
    title: '',
    exam_date: '',
    modality: 'CT' as ReportIntakeBody['modality'],
    institution: '',
  })
  const [source, setSource] = useState('')
  const [fileName, setFileName] = useState('')
  const [findings, setFindings] = useState<DraftFinding[]>([newFinding(1)])
  const [nextKey, setNextKey] = useState(2)
  const [saving, setSaving] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [ocrDraft, setOcrDraft] = useState<OcrScanDraft | null>(null)
  const [figures, setFigures] = useState<ExtractedFigure[]>([])
  const [originalFile, setOriginalFile] = useState<UploadedOriginalFile | null>(null)
  const [scanError, setScanError] = useState('')
  const [error, setError] = useState('')
  const apiBase = import.meta.env.VITE_API_BASE_URL || ''

  const setField = <K extends keyof DraftFinding>(key: number, field: K, value: DraftFinding[K]) =>
    setFindings(items => items.map(item => (item.key === key ? { ...item, [field]: value } : item)))

  const scanDocument = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setError('')
    setScanError('')
    if (!/\.(pdf|png|jpe?g|webp|bmp)$/i.test(file.name)) {
      setScanError('仅支持 PDF、PNG、JPG、JPEG、WEBP 或 BMP 格式的报告文件。')
      return
    }
    if (file.size > 10 * 1024 * 1024) {
      setScanError('上传文件请控制在 10MB 以内。')
      return
    }
    setScanning(true)
    setOcrDraft(null)
    setFigures([])
    setOriginalFile(null)
    try {
      const draft = await api.ocrScan(file)
      setOcrDraft(draft)
      setFigures(draft.extracted_figures || [])
      setOriginalFile(draft.original_file || null)
      setFileName(draft.filename)
      if (draft.raw_text) {
        setSource(draft.raw_text)
      }
      if (draft.source_kind !== 'low_text_image') {
        const sm = draft.suggested_meta
        setMeta(prev => ({
          report_code: prev.report_code || sm.report_code || '',
          title: sm.title || prev.title || '影像检查报告',
          exam_date: sm.exam_date || prev.exam_date,
          modality: sm.modality || prev.modality,
          institution: sm.institution || prev.institution || '检查医院',
        }))
        if (draft.findings.length > 0) {
          let cursor = nextKey
          const mapped: DraftFinding[] = draft.findings.map(item => ({
            key: cursor++,
            organ: item.organ,
            location: item.location,
            finding_type: item.finding_type,
            size: item.size_mm !== null ? String(item.size_mm) : '',
            source_text: item.source_text,
            evidence_locator: item.evidence_locator || '第1页',
            measurement_kind: item.measurement_kind,
            source_unit: 'mm',
            warnings: item.warnings,
            ocrConfidence: item.ocr_confidence,
            needsNurseConfirmation: item.needs_nurse_confirmation,
          }))
          setFindings(mapped)
          setNextKey(cursor)
        }
      }
    } catch (e) {
      setScanError(e instanceof Error ? e.message : 'OCR 扫描失败，请确认后端服务已启动并重试。')
    } finally {
      setScanning(false)
    }
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setError('')
    if (source.trim().length < 10) {
      setError('请先上传报告扫描，或在原文框中填写完整的检查报告文字。')
      return
    }
    if (findings.some(f => !f.source_text.trim() || !source.includes(f.source_text.trim()))) {
      setError('每条病灶的原文引文必须逐字出现在报告原文中，请核对后再提交。')
      return
    }
    if (findings.some(f => !Number.isFinite(Number(f.size)) || Number(f.size) <= 0)) {
      setError('病灶尺寸需为大于 0 的数字（单位 mm）。')
      return
    }
    setSaving(true)
    try {
      const hasValidOcrMeta = ocrDraft && ocrDraft.source_kind !== 'low_text_image'
      const body: ReportIntakeBody = {
        dataset: 'patient_upload',
        ...(meta.report_code.trim() ? { report_code: meta.report_code.trim() } : {}),
        title: meta.title.trim(),
        exam_date: meta.exam_date,
        modality: meta.modality,
        institution: meta.institution.trim(),
        source_text: source,
        findings: findings.map(({ size, key: _, warnings: _w, ocrConfidence: _c, needsNurseConfirmation: _n, ...f }) => ({
          ...f,
          size_mm: Number(size),
          source_text: f.source_text.trim(),
        })),
        entry_method: hasValidOcrMeta ? 'ocr_assisted' : 'manual_entry',
        ...(hasValidOcrMeta
          ? {
              ocr_metadata: {
                filename: ocrDraft.filename,
                source_kind: ocrDraft.source_kind as 'native_pdf_text' | 'ocr_text' | 'mixed_pdf_ocr',
                ocr_engine: ocrDraft.ocr_engine,
                parser_version: ocrDraft.parser_version,
                llm_executed: ocrDraft.llm_executed,
                min_confidence: ocrDraft.min_confidence,
                page_count: ocrDraft.page_count,
                figures: figures.map(fig => ({
                  figure_id: fig.figure_id,
                  image_url: fig.image_url,
                  page: fig.page,
                  width: fig.width,
                  height: fig.height,
                  source: fig.source,
                  caption: fig.caption,
                  ruler_note: fig.ruler_note,
                  diagnostic_claim: false as const,
                })),
                ...(originalFile ? { original_file: originalFile } : {}),
              },
            }
          : {}),
      }
      const report = await api.intakeReport(patientId, body)
      onCreated(report)
    } catch (e) {
      setError(e instanceof Error ? e.message : '提交失败，请重试。')
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="intake-workspace" onSubmit={event => void submit(event)}>
      <div className="workflow-intro">
        <div>
          <span className="workflow-eyebrow">
            <ScanLine size={16} /> 患者端 · 拍照或上传 PDF 报告
          </span>
          <h2>上传检查报告，自动识别并交给护士核对。</h2>
          <p>
            上传电子 PDF 或手机拍摄的书面检查报告单，系统会自动提取原文与病灶尺寸；确认后提交给护士审核并纳入您的跨年健康时间轴。
          </p>
        </div>
      </div>

      <div className="notice-box">
        <Info size={18} />
        <p>
          请上传医院出具的书面文字报告单（非纯胶片原图）。提交后报告会进入护士审核队列，由护士逐项核对原文与尺寸，不自动生成医学诊断或复查日期。
        </p>
      </div>

      <section className="panel intake-section">
        <div className="workflow-section-heading">
          <span>01</span>
          <div>
            <h2>上传 PDF 或报告图片扫描</h2>
            <p>电子 PDF 无损直提，纸质报告照片经本地 RapidOCR 识别并自动预填下方内容。</p>
          </div>
        </div>

        <label className={`text-file-picker ocr-file-picker ${scanning ? 'is-busy' : ''}`}>
          {scanning ? <LoaderCircle size={24} className="spin" /> : <ScanLine size={24} />}
          <span>
            <strong>{scanning ? '正在执行 OCR 扫描与字段识别…' : '点击选择或拍照上传检查报告（PDF / 图片）'}</strong>
            <small>支持 PDF / PNG / JPG / WEBP / BMP · 最大 10MB · 识别后自动回填下方信息</small>
          </span>
          <input
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,application/pdf,image/*"
            aria-label="上传 PDF 或图片执行 OCR 扫描"
            disabled={scanning}
            onChange={event => void scanDocument(event)}
          />
        </label>

        {scanError && (
          <p className="form-error" role="alert">
            {scanError}
          </p>
        )}

        {ocrDraft && (
          <div className={`ocr-summary-card ${ocrDraft.needs_nurse_confirmation ? 'has-warning' : ''}`}>
            <div className="ocr-summary-head">
              <div>
                <strong>
                  <FileSearch size={16} /> {ocrDraft.filename}
                </strong>
                <span>
                  {sourceKindLabels[ocrDraft.source_kind]} · 引擎：{ocrDraft.ocr_engine} · 共 {ocrDraft.page_count} 页 ·{' '}
                  {ocrDraft.llm_executed ? '已启用智能文本抽取' : '离线规则预填'}
                </span>
              </div>
              <span className={`ocr-conf-pill ${ocrDraft.min_confidence < 0.85 ? 'low' : 'high'}`}>
                最低置信度 {(ocrDraft.min_confidence * 100).toFixed(1)}%
              </span>
            </div>

            {ocrDraft.image_triage && (
              <div className="ocr-triage-box">
                <AlertTriangle size={17} />
                <div>
                  <strong>图像分诊提示（{ocrDraft.image_triage.modality_hint} · 非诊断结论）</strong>
                  <p>{ocrDraft.image_triage.patient_notice}</p>
                </div>
              </div>
            )}

            {ocrDraft.warnings.length > 0 && (
              <ul className="ocr-warning-list">
                {ocrDraft.warnings.map((w, idx) => (
                  <li key={idx}>
                    <AlertTriangle size={14} /> <span>{w}</span>
                  </li>
                ))}
              </ul>
            )}

            {figures.length > 0 && (
              <div className="figure-section">
                <div className="figure-section-head">
                  <strong>
                    <ImageIcon size={15} /> 已自动截取报告附图（{figures.length} 张 · 提交后随报告一起保存）
                  </strong>
                  <span>仅供查阅对照，不构成 AI 影像诊断</span>
                </div>
                <div className="figure-gallery">
                  {figures.map(fig => (
                    <figure className="figure-card" key={fig.figure_id}>
                      <a href={`${apiBase}${fig.image_url}`} target="_blank" rel="noreferrer" title="新窗口查看原图">
                        <img
                          className="figure-thumb"
                          src={`${apiBase}${fig.image_url}`}
                          alt={fig.caption || '报告附图'}
                        />
                      </a>
                      <figcaption className="figure-caption">
                        <div className="figure-meta-row">
                          <span>
                            第 {fig.page} 页 · {fig.width}×{fig.height}
                          </span>
                          <button
                            type="button"
                            className="text-button"
                            onClick={() => setFigures(items => items.filter(item => item.figure_id !== fig.figure_id))}
                          >
                            <Trash2 size={13} /> 移除
                          </button>
                        </div>
                        <p>{fig.caption}</p>
                        {fig.ruler_note && <p className="figure-ruler-note">图中标尺文字：{fig.ruler_note}</p>}
                      </figcaption>
                    </figure>
                  ))}
                </div>
              </div>
            )}

            {fileName && (
              <p className="ocr-summary-notice">
                {originalFile
                  ? `原报告文件（${originalFile.filename}）已暂存，提交后护士端可直接对照原件与截取附图核对。`
                  : ocrDraft.notice}
              </p>
            )}
          </div>
        )}
      </section>

      <section className="panel intake-section">
        <div className="workflow-section-heading">
          <span>02</span>
          <div>
            <h2>核对报告基本信息与原文</h2>
            <p>OCR 扫描后已自动填入，如日期或医院名称有误可直接修改。</p>
          </div>
        </div>
        <div className="form-grid">
          <label>
            报告名称
            <input
              required
              maxLength={120}
              value={meta.title}
              onChange={e => setMeta({ ...meta, title: e.target.value })}
              placeholder="例如 胸部 CT 检查报告"
            />
          </label>
          <label>
            检查日期
            <input type="date" required value={meta.exam_date} onChange={e => setMeta({ ...meta, exam_date: e.target.value })} />
          </label>
          <label>
            检查方式
            <select
              value={meta.modality}
              onChange={e => setMeta({ ...meta, modality: e.target.value as ReportIntakeBody['modality'] })}
            >
              <option value="CT">CT</option>
              <option value="MRI">MRI</option>
              <option value="US">超声（US）</option>
              <option value="MG">乳腺X线（MG）</option>
              <option value="other">其他</option>
            </select>
          </label>
          <label>
            报告编号（可选，留空自动生成）
            <input
              maxLength={60}
              value={meta.report_code}
              onChange={e => setMeta({ ...meta, report_code: e.target.value })}
              placeholder="可留空，系统自动编号"
            />
          </label>
          <label className="form-span-2">
            检查医院 / 机构
            <input
              required
              maxLength={120}
              value={meta.institution}
              onChange={e => setMeta({ ...meta, institution: e.target.value })}
              placeholder="例如 中山大学附属医院体检中心"
            />
          </label>
        </div>

        {fileName && (
          <p className="file-read-note">
            <Check size={14} /> 已识别文件：{fileName}，提交后护士将与原文逐项复核
          </p>
        )}

        <label className="form-label source-editor" style={{ marginTop: 14 }}>
          报告完整原文
          <textarea
            aria-label="报告完整原文"
            required
            minLength={10}
            maxLength={20000}
            rows={7}
            value={source}
            onChange={e => setSource(e.target.value)}
            placeholder="上传上方 PDF/图片后自动识别填充，也可直接粘贴报告文字…"
          />
        </label>
        <p className="form-helper">{source.length.toLocaleString()} / 20,000 字。</p>
      </section>

      <section className="panel intake-section">
        <div className="workflow-section-heading">
          <span>03</span>
          <div>
            <h2>确认识别出的病灶记录</h2>
            <p>系统已尝试从原文提取关键尺寸；如识别有偏差可先修改，提交后护士也会再次复核修正。</p>
          </div>
        </div>
        {findings.map((finding, index) => (
          <div className={`intake-finding ${finding.needsNurseConfirmation ? 'needs-check' : ''}`} key={finding.key}>
            <div className="intake-finding-heading">
              <div className="finding-heading-meta">
                <h3>病灶观察 {index + 1}</h3>
                {finding.ocrConfidence !== undefined && finding.ocrConfidence !== null && (
                  <span className={`ocr-conf-pill ${finding.ocrConfidence < 0.85 ? 'low' : 'high'}`}>
                    OCR {(finding.ocrConfidence * 100).toFixed(0)}%
                  </span>
                )}
              </div>
              {findings.length > 1 && (
                <button
                  className="text-button"
                  type="button"
                  onClick={() => setFindings(items => items.filter(item => item.key !== finding.key))}
                >
                  <Trash2 size={14} /> 移除此条
                </button>
              )}
            </div>

            {finding.warnings && finding.warnings.length > 0 && (
              <ul className="finding-warning-list">
                {finding.warnings.map((warn, idx) => (
                  <li key={idx}>
                    <AlertTriangle size={14} /> <span>{warn}</span>
                  </li>
                ))}
              </ul>
            )}

            <div className="form-grid">
              <label>
                部位
                <select
                  value={finding.organ}
                  onChange={e => setField(finding.key, 'organ', e.target.value as IntakeFinding['organ'])}
                >
                  <option value="lung">肺部</option>
                  <option value="liver">肝脏</option>
                  <option value="breast">乳腺</option>
                  <option value="thyroid">甲状腺</option>
                </select>
              </label>
              <label>
                病灶类型
                <input
                  required
                  maxLength={80}
                  value={finding.finding_type}
                  onChange={e => setField(finding.key, 'finding_type', e.target.value)}
                  placeholder="例如 结节 / 囊肿"
                />
              </label>
              <label>
                具体位置
                <input
                  required
                  maxLength={120}
                  value={finding.location}
                  onChange={e => setField(finding.key, 'location', e.target.value)}
                  placeholder="按报告原文填写，如右肺上叶尖段"
                />
              </label>
              <label>
                报告尺寸（mm）
                <input
                  required
                  type="number"
                  min="0.01"
                  max="1000"
                  step="any"
                  value={finding.size}
                  onChange={e => setField(finding.key, 'size', e.target.value)}
                  placeholder="单位为 mm（如 1.2cm 填 12）"
                />
              </label>
              <label className="form-span-2">
                对应原文句子（用于护士对照核验）
                <textarea
                  required
                  maxLength={2000}
                  rows={2}
                  value={finding.source_text}
                  onChange={e => setField(finding.key, 'source_text', e.target.value)}
                  placeholder="对应上方报告原文中的原话"
                />
              </label>
            </div>
          </div>
        ))}
        <button
          className="button secondary"
          type="button"
          disabled={findings.length >= 10}
          onClick={() => {
            setFindings(items => [...items, newFinding(nextKey)])
            setNextKey(key => key + 1)
          }}
        >
          <Plus size={16} /> 增加一条病灶记录
        </button>
      </section>

      <section className="panel intake-submit">
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <div>
          <p>下一步：提交后将进入护士审核队列，核对无误后纳入跨年健康时间轴</p>
          <button className="button primary" type="submit" disabled={saving || scanning}>
            {saving ? <LoaderCircle size={17} className="spin" /> : <Check size={17} />} {saving ? '正在提交…' : '提交报告给护士审核'}
          </button>
        </div>
      </section>
    </form>
  )
}
