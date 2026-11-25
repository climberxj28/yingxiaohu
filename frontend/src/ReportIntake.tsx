import { useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { Check, FileText, FlaskConical, Info, LoaderCircle, Plus, Trash2, Upload } from 'lucide-react'
import { api } from './api'
import type { IntakeFinding, Report, ReportIntake as ReportIntakeBody } from './types'

type DraftFinding = Omit<IntakeFinding,'size_mm'> & {size:string;key:number}
const newFinding=(key:number):DraftFinding=>({key,organ:'lung',location:'',finding_type:'结节',size:'',source_text:'',evidence_locator:'第1段',measurement_kind:'unspecified',source_unit:'mm'})

export function ReportIntake({patientId,onCreated}:{patientId:number;onCreated:(report:Report)=>void}) {
  const [meta,setMeta]=useState({report_code:'',title:'',exam_date:'',modality:'CT' as ReportIntakeBody['modality'],institution:''})
  const [source,setSource]=useState('')
  const [fileName,setFileName]=useState('')
  const [findings,setFindings]=useState<DraftFinding[]>([newFinding(1)])
  const [nextKey,setNextKey]=useState(2)
  const [confirmed,setConfirmed]=useState(false)
  const [saving,setSaving]=useState(false)
  const [error,setError]=useState('')
  const setField=<K extends keyof DraftFinding>(key:number,field:K,value:DraftFinding[K])=>setFindings(items=>items.map(item=>item.key===key?{...item,[field]:value}:item))
  const example=()=>{
    const quote='右肺上叶尖段见一结节，直径约19mm'
    setMeta({report_code:`SYN-2025-${Date.now().toString().slice(-7)}`,title:'胸部CT合成文字报告',exam_date:'2025-06-18',modality:'CT',institution:'虚构健康中心'})
    setSource(`【合成演示数据】胸部CT文字报告：${quote}。本报告为人工构造的虚构样本，仅用于软件流程测试，不含临床诊断或复查建议。`)
    setFindings([{...newFinding(nextKey),location:'右肺上叶尖段',size:'19',source_text:quote}]);setNextKey(key=>key+1);setFileName('');setError('');setConfirmed(false)
  }
  const readFile=async(event:ChangeEvent<HTMLInputElement>)=>{
    const file=event.target.files?.[0]
    event.target.value=''
    if (!file) return
    setError('')
    if (!/\.(txt|md)$/i.test(file.name)) {setError('目前仅支持UTF-8编码的 .txt / .md 合成文字文件。PDF、图片的OCR尚未接入。');return}
    if (file.size>100*1024) {setError('文字文件请控制在100KB以内。');return}
    try {
      const content=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())
      if (content.length>20000) throw new Error('报告正文最多20,000字，请仅保留本份合成报告内容。')
      setSource(content);setFileName(file.name)
    } catch(e) {setError(e instanceof TypeError?'文件无法按UTF-8读取，请另存为UTF-8格式后重试。':e instanceof Error?e.message:'文件读取失败。')}
  }
  const submit=async(event:FormEvent)=>{
    event.preventDefault();setError('')
    if (!confirmed) {setError('请先确认内容仅为合成演示数据。');return}
    if (!source.includes('合成演示数据')) {setError('报告原文必须明确包含“合成演示数据”标记。');return}
    if (findings.some(f=>!f.source_text.trim()||!source.includes(f.source_text.trim()))) {setError('每条病灶的证据引文必须逐字出现在报告原文中，请核对后再保存。');return}
    if (findings.some(f=>!Number.isFinite(Number(f.size))||Number(f.size)<=0)) {setError('报告尺寸需为明确的正数，单位必须已确认为mm。');return}
    setSaving(true)
    try {
      const body:ReportIntakeBody={dataset:'synthetic',...meta,source_text:source,findings:findings.map(({size,key:_,...f})=>({...f,size_mm:Number(size),source_text:f.source_text.trim()}))}
      const report=await api.intakeReport(patientId,body)
      onCreated(report)
    } catch(e) {setError(e instanceof Error?e.message:'保存失败，请重试。')}
    finally {setSaving(false)}
  }
  return <form className="intake-workspace" onSubmit={event=>void submit(event)}>
    <div className="workflow-intro"><div><span className="workflow-eyebrow"><FlaskConical size={16}/> 合成报告 · 人工录入</span><h2>先把信息录准确，再开始核对。</h2><p>支持粘贴文字或读取本地TXT/MD，再人工填写病灶字段。本流程尚未使用OCR或LLM。</p></div><button className="button secondary" type="button" onClick={example}><FileText size={16}/> 填入合成示例</button></div>
    <div className="notice-box"><Info size={18}/><p>仅用于合成演示患者。保存后状态为“待信息核对”，病灶不会自动并入既有轨迹，也不会生成风险结论或随访日期。</p></div>
    <section className="panel intake-section"><div className="workflow-section-heading"><span>01</span><div><h2>报告基本信息</h2><p>一次检查对应一份报告，可包含多个病灶观察。</p></div></div><div className="form-grid"><label>报告编号<input required maxLength={60} value={meta.report_code} onChange={e=>setMeta({...meta,report_code:e.target.value})} placeholder="以 SYN- 开头，如 SYN-2025-001"/></label><label>报告名称<input required maxLength={120} value={meta.title} onChange={e=>setMeta({...meta,title:e.target.value})} placeholder="例如 胸部CT合成文字报告"/></label><label>检查日期<input type="date" required value={meta.exam_date} onChange={e=>setMeta({...meta,exam_date:e.target.value})}/></label><label>检查方式<select value={meta.modality} onChange={e=>setMeta({...meta,modality:e.target.value as ReportIntakeBody['modality']})}><option value="CT">CT</option><option value="MRI">MRI</option><option value="US">超声（US）</option><option value="MG">乳腺X线（MG）</option><option value="other">其他</option></select></label><label className="form-span-2">虚构检查机构<input required maxLength={120} value={meta.institution} onChange={e=>setMeta({...meta,institution:e.target.value})} placeholder="请填写虚构机构名称"/></label></div></section>
    <section className="panel intake-section"><div className="workflow-section-heading"><span>02</span><div><h2>合成报告原文</h2><p>保留原文用于证据核对；请明确标记“合成演示数据”。</p></div></div><label className="text-file-picker"><Upload size={23}/><span><strong>读取本地合成文字文件</strong><small>UTF-8 · TXT / MD · 最大100KB · 本地读取后填入下方正文</small></span><input type="file" accept=".txt,.md,text/plain,text/markdown" aria-label="读取合成文字文件" onChange={event=>void readFile(event)}/></label>{fileName&&<p className="file-read-note"><Check size={14}/> 已读取 {fileName}，请核对正文及合成标记</p>}<label className="form-label source-editor">报告完整原文<textarea aria-label="报告完整原文" required minLength={10} maxLength={20000} rows={7} value={source} onChange={e=>setSource(e.target.value)} placeholder="【合成演示数据】在此粘贴虚构报告正文…"/></label><p className="form-helper">{source.length.toLocaleString()} / 20,000字。PDF、图片读取及自动信息提取尚未接入。</p></section>
    <section className="panel intake-section"><div className="workflow-section-heading"><span>03</span><div><h2>人工填写病灶观察</h2><p>逐项核对器官、位置、尺寸与逐字引文。没有明确口径时保持“未明确”。</p></div></div>{findings.map((finding,index)=><div className="intake-finding" key={finding.key}><div className="intake-finding-heading"><h3>病灶观察 {index+1}</h3>{findings.length>1&&<button className="text-button" type="button" onClick={()=>setFindings(items=>items.filter(item=>item.key!==finding.key))}><Trash2 size={14}/> 移除此条</button>}</div><div className="form-grid"><label>器官<select value={finding.organ} onChange={e=>setField(finding.key,'organ',e.target.value as IntakeFinding['organ'])}><option value="lung">肺部</option><option value="liver">肝脏</option><option value="breast">乳腺</option><option value="thyroid">甲状腺</option></select></label><label>病灶类型<input required maxLength={80} value={finding.finding_type} onChange={e=>setField(finding.key,'finding_type',e.target.value)} placeholder="原文已给的类型"/></label><label className="form-span-2">位置<input required maxLength={120} value={finding.location} onChange={e=>setField(finding.key,'location',e.target.value)} placeholder="按报告原文填写，如右肺上叶尖段"/></label><label>原报告尺寸（mm）<input required type="number" min="0.01" max="1000" step="any" value={finding.size} onChange={e=>setField(finding.key,'size',e.target.value)} placeholder="单位已明确为mm"/></label><label>测量口径<select value={finding.measurement_kind} onChange={e=>setField(finding.key,'measurement_kind',e.target.value as IntakeFinding['measurement_kind'])}><option value="unspecified">原文未明确（不推断）</option><option value="max_diameter">原文明确为最大径</option><option value="mean_diameter">原文明确为平均径</option><option value="solid_component">原文明确为实性成分直径</option></select></label><label className="form-span-2">原文证据引文<textarea required maxLength={2000} rows={3} value={finding.source_text} onChange={e=>setField(finding.key,'source_text',e.target.value)} placeholder="从上方原文逐字复制对应句子，不自行补充医学判断"/></label><label className="form-span-2">证据位置<input required maxLength={120} value={finding.evidence_locator} onChange={e=>setField(finding.key,'evidence_locator',e.target.value)} placeholder="例如 第1段"/></label></div></div>)}<button className="button secondary" type="button" disabled={findings.length>=10} onClick={()=>{setFindings(items=>[...items,newFinding(nextKey)]);setNextKey(key=>key+1)}}><Plus size={16}/> 增加病灶观察</button><p className="form-helper">单位不明时请先核实，不猜测或放大解释。此录入表目前只接受明确为mm的尺寸。</p></section>
    <section className="panel intake-submit"><label className="synthetic-consent"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/><span>我确认以上仅为合成演示数据，未包含真实患者资料。</span></label>{error&&<p className="form-error" role="alert">{error}</p>}<div><p>下一步：保存 → 信息核对 → 查看关联候选</p><button className="button primary" type="submit" disabled={saving}>{saving?<LoaderCircle size={17} className="spin"/>:<Check size={17}/>} {saving?'正在保存…':'保存并进入信息核对'}</button></div></section>
  </form>
}
