import { useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { AlertTriangle, Check, FileSearch, FileText, FlaskConical, Info, LoaderCircle, Plus, ScanLine, Trash2, Upload } from 'lucide-react'
import { api } from './api'
import type { IntakeFinding, OcrScanDraft, Report, ReportIntake as ReportIntakeBody } from './types'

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
  evidence_locator: '第1段',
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
  const [confirmed, setConfirmed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [ocrDraft, setOcrDraft] = useState<OcrScanDraft | null>(null)
  const [error, setError] = useState('')

  const setField = <K extends keyof DraftFinding>(key: number, field: K, value: DraftFinding[K]) =>
    setFindings(items => items.map(item => (item.key === key ? { ...item, [field]: value } : item)))

  const example = () => {
    const quote = '右肺上叶尖段见一结节，直径约19mm'
    setMeta({
      report_code: `SYN-2025-${Date.now().toString().slice(-7)}`,
      title: '胸部CT合成文字报告',
      exam_date: '2025-06-18',
      modality: 'CT',
      institution: '虚构健康中心',
    })
    setSource(
      `【合成演示数据】胸部CT文字报告：${quote}。本报告为人工构造的虚构样本，仅用于软件流程测试，不含临床诊断或复查建议。`
    )
    setFindings([{ ...newFinding(nextKey), location: '右肺上叶尖段', size: '19', source_text: quote }])
    setNextKey(key => key + 1)
    setFileName('')
    setOcrDraft(null)
    setError('')
    setConfirmed(false)
  }

  const readFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setError('')
    if (!/\.(txt|md)$/i.test(file.name)) {
      setError('此入口仅支持 UTF-8 编码的 .txt / .md 文本文件；PDF 或图片请使用上方“OCR 扫描预填”。')
      return
    }
    if (file.size > 100 * 1024) {
      setError('文字文件请控制在 100KB 以内。')
      return
    }
    try {
      const content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
      if (content.length > 20000) throw new Error('报告正文最多 20,000 字，请仅保留本份合成报告内容。')
      setSource(content)
      setFileName(file.name)
      setOcrDraft(null)
    } catch (e) {
      setError(
        e instanceof TypeError
          ? '文件无法按 UTF-8 读取，请另存为 UTF-8 格式后重试。'
          : e instanceof Error
          ? e.message
          : '文件读取失败。'
      )
    }
  }

  const scanDocument = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setError('')
    if (!/\.(pdf|png|jpe?g|webp|bmp)$/i.test(file.name)) {
      setError('OCR 扫描仅支持 PDF、PNG、JPG、JPEG、WEBP 或 BMP 文件。')
      return
    }
    if (file.size > 10 * 1024 * 1024) {
      setError('上传文件请控制在 10MB 以内。')
      return
    }
    setScanning(true)
    try {
      const draft = await api.ocrScan(file)
      setOcrDraft(draft)
      setFileName(draft.filename)
      setConfirmed(false)
      if (draft.raw_text) {
        setSource(draft.raw_text)
      }
      if (draft.source_kind !== 'low_text_image') {
        const sm = draft.suggested_meta
        setMeta(prev => ({
          report_code: prev.report_code || sm.report_code || `SYN-OCR-${Date.now().toString().slice(-6)}`,
          title: sm.title || prev.title || 'OCR 扫描合成检查报告',
          exam_date: sm.exam_date || prev.exam_date,
          modality: sm.modality || prev.modality,
          institution: sm.institution || prev.institution || '虚构健康中心',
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
      setError(e instanceof Error ? e.message : 'OCR 扫描失败，请确认后端服务已启动并重试。')
    } finally {
      setScanning(false)
    }
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setError('')
    if (!confirmed) {
      setError('请先确认内容仅为合成演示数据。')
      return
    }
    if (!source.includes('合成演示数据')) {
      setError('报告原文必须明确包含“合成演示数据”标记。')
      return
    }
    if (findings.some(f => !f.source_text.trim() || !source.includes(f.source_text.trim()))) {
      setError('每条病灶的证据引文必须逐字出现在报告原文中，请核对后再保存。')
      return
    }
    if (findings.some(f => !Number.isFinite(Number(f.size)) || Number(f.size) <= 0)) {
      setError('报告尺寸需为明确的正数，单位必须已确认为 mm。')
      return
    }
    setSaving(true)
    try {
      const hasValidOcrMeta = ocrDraft && ocrDraft.source_kind !== 'low_text_image'
      const body: ReportIntakeBody = {
        dataset: 'synthetic',
        ...meta,
        source_text: source,
        findings: findings.map(({ size, key: _, warnings: _w, ocrConfidence: _c, needsNurseConfirmation: _n, ...f }) => ({
          ...f,
          size_mm: Number(size),
          source_text: f.source_text.trim(),
        })),
        ...(hasValidOcrMeta
          ? {
              entry_method: 'ocr_assisted' as const,
              ocr_metadata: {
                filename: ocrDraft.filename,
                source_kind: ocrDraft.source_kind as 'native_pdf_text' | 'ocr_text' | 'mixed_pdf_ocr',
                ocr_engine: ocrDraft.ocr_engine,
                parser_version: ocrDraft.parser_version,
                llm_executed: ocrDraft.llm_executed,
                min_confidence: ocrDraft.min_confidence,
                page_count: ocrDraft.page_count,
              },
            }
          : {}),
      }
      const report = await api.intakeReport(patientId, body)
      onCreated(report)
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败，请重试。')
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="intake-workspace" onSubmit={event => void submit(event)}>
      <div className="workflow-intro">
        <div>
          <span className="workflow-eyebrow">
            <FlaskConical size={16} /> 合成报告 · OCR 扫描与人工核对录入
          </span>
          <h2>先用本地 OCR 扫清原文，再逐项核对入库。</h2>
          <p>
            支持上传合成 PDF / 报告图片执行本地文字提取与预填草稿（带防幻觉逐字引文校验），也支持读取 TXT/MD 或人工录入。
          </p>
        </div>
        <button className="button secondary" type="button" onClick={example}>
          <FileText size={16} /> 填入合成示例
        </button>
      </div>

      <div className="notice-box">
        <Info size={18} />
        <p>
          仅用于合成演示患者。OCR 扫描与模型提取结果仅为待核对草稿，不会直接写入数据库；保存后状态仍为“待信息核对”，不会生成医学诊断或随访日期。
        </p>
      </div>

      <section className="panel intake-section">
        <div className="workflow-section-heading">
          <span>00</span>
          <div>
            <h2>PDF / 图片本地 OCR 扫描预填（可选）</h2>
            <p>电子 PDF 无损直提，扫描件与图片经本地 RapidOCR 识别并输出置信度；低文字纯影像图将自动拦截提示。</p>
          </div>
        </div>

        <label className={`text-file-picker ocr-file-picker ${scanning ? 'is-busy' : ''}`}>
          {scanning ? <LoaderCircle size={24} className="spin" /> : <ScanLine size={24} />}
          <span>
            <strong>{scanning ? '正在执行本地 OCR 扫描与字段核验…' : '上传合成 PDF 或报告图片进行 OCR 扫描'}</strong>
            <small>支持 PDF / PNG / JPG / WEBP / BMP · 最大 10MB · 本地识别不外传原图 · 自动回填下方表单</small>
          </span>
          <input
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,application/pdf,image/*"
            aria-label="上传 PDF 或图片执行 OCR 扫描"
            disabled={scanning}
            onChange={event => void scanDocument(event)}
          />
        </label>

        {ocrDraft && (
          <div className={`ocr-summary-card ${ocrDraft.needs_nurse_confirmation ? 'has-warning' : ''}`}>
            <div className="ocr-summary-head">
              <div>
                <strong>
                  <FileSearch size={16} /> {ocrDraft.filename}
                </strong>
                <span>
                  {sourceKindLabels[ocrDraft.source_kind]} · 引擎：{ocrDraft.ocr_engine} · 共 {ocrDraft.page_count} 页 ·{' '}
                  {ocrDraft.llm_executed ? '已启用文本 LLM 抽取' : '离线规则预填'}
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
                  <strong>图像分诊导览（{ocrDraft.image_triage.modality_hint} · 非诊断结论）</strong>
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

            <p className="ocr-summary-notice">{ocrDraft.notice}</p>
          </div>
        )}
      </section>

      <section className="panel intake-section">
        <div className="workflow-section-heading">
          <span>01</span>
          <div>
            <h2>报告基本信息</h2>
            <p>一次检查对应一份报告，可包含多个病灶观察。</p>
          </div>
        </div>
        <div className="form-grid">
          <label>
            报告编号
            <input
              required
              maxLength={60}
              value={meta.report_code}
              onChange={e => setMeta({ ...meta, report_code: e.target.value })}
              placeholder="以 SYN- 开头，如 SYN-2025-001"
            />
          </label>
          <label>
            报告名称
            <input
              required
              maxLength={120}
              value={meta.title}
              onChange={e => setMeta({ ...meta, title: e.target.value })}
              placeholder="例如 胸部CT合成文字报告"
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
          <label className="form-span-2">
            虚构检查机构
            <input
              required
              maxLength={120}
              value={meta.institution}
              onChange={e => setMeta({ ...meta, institution: e.target.value })}
              placeholder="请填写虚构机构名称"
            />
          </label>
        </div>
      </section>

      <section className="panel intake-section">
        <div className="workflow-section-heading">
          <span>02</span>
          <div>
            <h2>合成报告原文</h2>
            <p>保留原文用于证据核对；可由上方 OCR 自动回填，或读取本地 TXT/MD 文件。</p>
          </div>
        </div>
        <label className="text-file-picker">
          <Upload size={23} />
          <span>
            <strong>读取本地合成文字文件</strong>
            <small>UTF-8 · TXT / MD · 最大 100KB · 本地读取后填入下方正文</small>
          </span>
          <input
            type="file"
            accept=".txt,.md,text/plain,text/markdown"
            aria-label="读取合成文字文件"
            onChange={event => void readFile(event)}
          />
        </label>
        {fileName && (
          <p className="file-read-note">
            <Check size={14} /> 已读取 {fileName}，请核对正文、小数点及合成标记
          </p>
        )}
        <label className="form-label source-editor">
          报告完整原文
          <textarea
            aria-label="报告完整原文"
            required
            minLength={10}
            maxLength={20000}
            rows={7}
            value={source}
            onChange={e => setSource(e.target.value)}
            placeholder="【合成演示数据】在此粘贴虚构报告正文，或使用上方 OCR 自动识别回填…"
          />
        </label>
        <p className="form-helper">{source.length.toLocaleString()} / 20,000 字。请确保逐字核对 OCR 识别结果中的数字与单位。</p>
      </section>

      <section className="panel intake-section">
        <div className="workflow-section-heading">
          <span>03</span>
          <div>
            <h2>核对并填写病灶观察</h2>
            <p>逐项核对器官、位置、尺寸与逐字引文。标有预警的条目需护士重点复核原文。</p>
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
                器官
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
                  placeholder="原文已给的类型"
                />
              </label>
              <label className="form-span-2">
                位置
                <input
                  required
                  maxLength={120}
                  value={finding.location}
                  onChange={e => setField(finding.key, 'location', e.target.value)}
                  placeholder="按报告原文填写，如右肺上叶尖段"
                />
              </label>
              <label>
                原报告尺寸（mm）
                <input
                  required
                  type="number"
                  min="0.01"
                  max="1000"
                  step="any"
                  value={finding.size}
                  onChange={e => setField(finding.key, 'size', e.target.value)}
                  placeholder="单位已确认为 mm"
                />
              </label>
              <label>
                测量口径
                <select
                  value={finding.measurement_kind}
                  onChange={e => setField(finding.key, 'measurement_kind', e.target.value as IntakeFinding['measurement_kind'])}
                >
                  <option value="unspecified">原文未明确（不推断）</option>
                  <option value="max_diameter">原文明确为最大径</option>
                  <option value="mean_diameter">原文明确为平均径</option>
                  <option value="solid_component">原文明确为实性成分直径</option>
                </select>
              </label>
              <label className="form-span-2">
                原文证据引文
                <textarea
                  required
                  maxLength={2000}
                  rows={3}
                  value={finding.source_text}
                  onChange={e => setField(finding.key, 'source_text', e.target.value)}
                  placeholder="从上方原文逐字复制对应句子，不自行补充医学判断"
                />
              </label>
              <label className="form-span-2">
                证据位置
                <input
                  required
                  maxLength={120}
                  value={finding.evidence_locator}
                  onChange={e => setField(finding.key, 'evidence_locator', e.target.value)}
                  placeholder="例如 第1页 第3行"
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
          <Plus size={16} /> 增加病灶观察
        </button>
        <p className="form-helper">单位不明时请先核实，不猜测或放大解释。此录入表目前只接受明确为 mm 的尺寸。</p>
      </section>

      <section className="panel intake-submit">
        <label className="synthetic-consent">
          <input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
          <span>我确认以上仅为合成演示数据，未包含真实患者资料。</span>
        </label>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <div>
          <p>下一步：保存 → 信息核对 → 查看关联候选</p>
          <button className="button primary" type="submit" disabled={saving || scanning}>
            {saving ? <LoaderCircle size={17} className="spin" /> : <Check size={17} />} {saving ? '正在保存…' : '保存并进入信息核对'}
          </button>
        </div>
      </section>
    </form>
  )
}
