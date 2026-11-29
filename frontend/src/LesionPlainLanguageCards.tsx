import type { Report, ReportExplanation, SideBySideItem } from './types'
import { ORGAN_LABELS } from './organs'
function bullets(text:string){return text.split(/\r?\n+/).map(line=>line.replace(/^\s*(?:[•·●*-]|\d+[.、)）])\s*/,'').trim()).filter(Boolean)}
export function LesionPlainLanguageCards({report,explanation}:{report:Report;explanation:ReportExplanation|null}){
 const byId=new Map<number,SideBySideItem>()
 explanation?.side_by_side_items.forEach(item=>{if(item.finding_id!=null)byId.set(item.finding_id,item)})
 return <section className="lesion-plain-language" aria-label="按病灶的通俗解读"><div className="lesion-plain-heading"><h3>按病灶的通俗解读</h3><p>每处发现分别说明，可与左侧原报告逐项对照。</p></div><div className="simple-report-items">{report.findings.map(f=>{
 const item=byId.get(f.id)
 const lines=item?.plain_explanation?bullets(item.plain_explanation):[`这是什么：报告在${ORGAN_LABELS[f.organ]||f.organ}「${f.location}」记录了「${f.finding_type}」，尺寸约${f.size_mm} mm。`,'常见意义：这处记录的科普解读正在整理，不能仅凭尺寸判断性质。','下一步：请查看综合随访卡片中的草案或护士已确认安排。']
 return <article className={`simple-report-card${item?.needs_nurse_confirm?' needs-confirm':''}`} data-finding-id={f.id} key={f.id}><div className="sbs-meta"><span className="badge neutral">{ORGAN_LABELS[f.organ]||f.organ}</span><strong>{f.location}</strong><span className="sbs-size">{item?.size_note||`${f.size_mm} mm`}</span></div><small className="lesion-observation-label">病灶观察 #{f.id} · {f.finding_type}</small><ul className="simple-report-bullets">{lines.map((line,i)=><li key={i}>{line}</li>)}</ul><details className="lesion-source-excerpt"><summary>对应报告原文</summary><blockquote>{f.source_text}</blockquote></details></article>
 })}</div>{!report.findings.length&&<p className="muted">本报告当前未提取到五类目标病灶。原报告仍可查看，提取遗漏可请护士核对。</p>}</section>
}
