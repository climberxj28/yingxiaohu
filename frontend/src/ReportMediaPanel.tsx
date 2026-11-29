import { useEffect, useState } from 'react'
import { AlertTriangle, Download, ExternalLink, FileImage, FileText, Image as ImageIcon, LoaderCircle } from 'lucide-react'
import { api } from './api'
import { examinationApi } from './examinationApi'
import './examinations.css'
import type { ExtractedFigure, Report, UploadedOriginalFile } from './types'

function formatBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function SingleReportMedia({ report, isNurse }: { report: Report; isNurse: boolean }) {
  const apiBase = import.meta.env.VITE_API_BASE_URL || ''
  const rawOriginal = report.evidence?.original_file
  const originalFile: UploadedOriginalFile | null =
    rawOriginal && typeof rawOriginal === 'object' && 'file_url' in rawOriginal
      ? (rawOriginal as UploadedOriginalFile)
      : null

  const figures: ExtractedFigure[] = Array.isArray(report.evidence?.figures)
    ? (report.evidence.figures as ExtractedFigure[])
    : []

  const isOcrAssisted = report.evidence?.entry_method === 'ocr_assisted' || Boolean(report.evidence?.ocr_executed)
  const ocrMinConf =
    typeof report.evidence?.ocr_min_confidence === 'number' ? report.evidence.ocr_min_confidence : null
  const isLowConfidence = isOcrAssisted && ocrMinConf !== null && ocrMinConf < 0.85

  const [blobUrl, setBlobUrl] = useState<string | null>(null)
  const [loadingOriginal, setLoadingOriginal] = useState(false)
  const [loadError, setLoadError] = useState('')

  useEffect(() => {
    let active = true
    let createdUrl: string | null = null
    setBlobUrl(null)
    setLoadError('')

    if (!originalFile?.file_url) {
      setLoadingOriginal(false)
      return
    }

    setLoadingOriginal(true)
    api
      .fetchProtectedBlobUrl(originalFile.file_url)
      .then(({ blobUrl: url }) => {
        if (!active) {
          URL.revokeObjectURL(url)
          return
        }
        createdUrl = url
        setBlobUrl(url)
      })
      .catch(err => {
        if (!active) return
        setLoadError(err instanceof Error ? err.message : '加载原始报告文件失败')
      })
      .finally(() => {
        if (active) setLoadingOriginal(false)
      })

    return () => {
      active = false
      if (createdUrl) URL.revokeObjectURL(createdUrl)
    }
  }, [originalFile?.file_url])

  if (!originalFile && figures.length === 0 && !isOcrAssisted && !isNurse) {
    return null
  }

  const isPdf = originalFile?.media_type === 'application/pdf' || originalFile?.filename.toLowerCase().endsWith('.pdf')

  return (
    <section className="report-media-panel" aria-label="原始上传报告与截取附图">
      {isLowConfidence && ocrMinConf !== null && (
        <div className="ocr-lowconf-banner" role="alert">
          <AlertTriangle size={16} />
          <span>
            <strong>OCR 低置信度提醒（最低行 {(ocrMinConf * 100).toFixed(0)}%，低于 85%）</strong>
            ：请结合下方原报告与截取附图，重点复核小数点、单位（mm/cm）与解剖位置后再确认核对。
          </span>
        </div>
      )}
      <div className="report-media-block">
        <div className="detail-figures-head">
          <h3 className="detail-label">
            <FileImage size={15} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 5 }} />
            原报告
          </h3>
          {originalFile && (
            <div className="media-actions">
              <span className="muted">
                {originalFile.filename}
                {originalFile.size_bytes ? ` · ${formatBytes(originalFile.size_bytes)}` : ''}
              </span>
              {blobUrl && (
                <>
                  <a href={blobUrl} target="_blank" rel="noreferrer" className="text-button">
                    <ExternalLink size={13} /> 新窗口查看
                  </a>
                  <a href={blobUrl} download={originalFile.filename} className="text-button">
                    <Download size={13} /> 下载原件
                  </a>
                </>
              )}
            </div>
          )}
        </div>

        {originalFile ? (
          <div className="original-doc-card">
            {loadingOriginal ? (
              <div className="media-loading">
                <LoaderCircle size={18} className="spin" /> 正在安全加载原报告文件…
              </div>
            ) : loadError ? (
              <p className="form-error" role="alert">
                {loadError}
              </p>
            ) : blobUrl ? (
              isPdf ? (
                <iframe
                  className="original-pdf-frame"
                  src={blobUrl}
                  title={`原始报告 PDF：${originalFile.filename}`}
                />
              ) : (
                <a href={blobUrl} target="_blank" rel="noreferrer" title="点击在新窗口查看高清原图" className="original-img-link">
                  <img
                    className="original-img-preview"
                    src={blobUrl}
                    alt={`原始报告：${originalFile.filename}`}
                  />
                </a>
              )
            ) : null}
          </div>
        ) : (
          <div className="media-empty-note">
            <FileText size={15} />
            <span>
              该报告为早期上传或纯文字录入，未留存原始图片/PDF；此后通过「上传报告」扫描提交的报告均会自动留存原件，方便护士逐项对照核验。
            </span>
          </div>
        )}
      </div>

      <div className="report-media-block">
        <div className="detail-figures-head">
          <h3 className="detail-label">
            <ImageIcon size={15} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 5 }} />
            医学附图（{figures.length} 张）
          </h3>
          <span className="badge neutral">仅供参考 · 非 AI 读片诊断</span>
        </div>

        {figures.length > 0 ? (
          <div className="figure-gallery">
            {figures.map(fig => {
              const src = `${apiBase}${fig.image_url}`
              return (
                <figure className="figure-card" key={fig.figure_id}>
                  <a href={src} target="_blank" rel="noreferrer" title="新窗口查看大图">
                    <img className="figure-thumb" src={src} alt={fig.caption || '报告附图'} />
                  </a>
                  <figcaption className="figure-caption">
                    <div className="figure-meta-row">
                      <span>
                        第 {fig.page} 页 · {fig.width}×{fig.height}
                      </span>
                      <a href={src} target="_blank" rel="noreferrer" className="text-button">
                        查看大图
                      </a>
                    </div>
                    {fig.caption && <p>{fig.caption}</p>}
                    {fig.ruler_note && <p className="figure-ruler-note">图中标尺文字：{fig.ruler_note}</p>}
                  </figcaption>
                </figure>
              )
            })}
          </div>
        ) : (
          <div className="media-empty-note">
            <ImageIcon size={15} />
            <span>
              本次扫描未在报告中检测到可截取的独立医学影像附图（可能为纯文字报告单，或原图未包含独立深底 CT/超声缩略图）。
            </span>
          </div>
        )}
      </div>
    </section>
  )
}

export function ReportMediaPanel({report,isNurse}:{report:Report;isNurse:boolean}){
 const [pages,setPages]=useState<{page_start:number;page_count:number;original_file:UploadedOriginalFile}[]>([]),[selected,setSelected]=useState(0)
 useEffect(()=>{let active=true;setPages([]);setSelected(0);examinationApi.pages(report.id).then(rows=>{if(active)setPages(rows)}).catch(()=>{});return()=>{active=false}},[report.id])
 const originals=pages.length?pages:Array.isArray(report.evidence?.original_files)?(report.evidence.original_files as UploadedOriginalFile[]).map((original_file,index)=>({original_file,page_start:index+1,page_count:1})):[]
 const chosen=originals[selected]||originals[0]
 return <>{originals.length>1&&<div className="report-page-switcher"><strong>原报告 · 共{originals.reduce((sum,p)=>sum+p.page_count,0)}页</strong><div>{originals.map((page,index)=><button className={index===selected?'active':''} key={page.original_file.file_id} onClick={()=>setSelected(index)}>{page.page_count===1?`第${page.page_start}页`:`第${page.page_start}–${page.page_start+page.page_count-1}页`}</button>)}</div><small>照片按提交时的连续页序保存，可逐页与提取结果核对。</small></div>}<SingleReportMedia report={chosen?{...report,evidence:{...report.evidence,original_file:chosen.original_file}}:report} isNurse={isNurse}/></>
}
