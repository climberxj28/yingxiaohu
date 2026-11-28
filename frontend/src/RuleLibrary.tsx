import { useEffect, useState } from 'react'
import { BookOpen, ChevronRight, ExternalLink, FileCheck2, Info, Layers, LoaderCircle, Search, ShieldCheck } from 'lucide-react'
import { api } from './api'
import { RuleRevisionDraft } from './RuleRevisionDraft'
import type { MedicalRule, RuleCatalog, RuleCondition } from './types'

const organs:Record<string,string> = {all:'全部条目',lung:'肺部',thyroid:'甲状腺',breast:'乳腺',liver:'肝脏',cross_organ:'通用流程',kidney:'肾囊肿'}
const lifecycle:Record<string,string> = {draft:'审核草案',blocked:'待核原文 / 条件',excluded:'已撤回 / 范围外'}
const verification:Record<string,string> = {clause_verified:'相关条款已核查',partial:'部分核查',local_only:'仅附件依据',design_basis:'工程设计依据',metadata_verified:'仅版本 / 题录已核查',access_blocked:'全文获取受限'}
const kinds:Record<string,string> = {medical:'医学候选',quality:'数据核对',workflow:'流程设计',excluded:'排除条目'}
const fieldNames:Record<string,string> = {
  organ:'器官', 'context.selected_guideline':'选用指南', 'context.discovery':'发现方式', 'context.age_years':'年龄（岁）',
  'context.known_primary_cancer':'已知原发肿瘤', 'context.immunocompromised':'免疫抑制', 'context.modality':'检查方式',
  'context.nodule_count':'结节数量', 'measurement.unit':'测量单位', 'measurement.rounding_verified':'已核对取整口径',
  'finding.density':'病灶密度', 'measurement.mean_mm_rounded':'取整后的平均径（mm）', 'context.clinical_risk':'临床风险背景',
  'measurement.solid_component_mm_rounded':'取整后的实性成分直径（mm）', 'context.screen_round':'筛查轮次',
  'measurement.mean_mm':'平均径（mm）', 'measurement.solid_component_mm':'实性成分直径（mm）',
  'finding.is_new_confirmed':'已确认新发病灶', 'context.low_risk_ggo_confirmed_by_clinician':'医生已确认低风险GGO背景',
  'measurement.consensus_measurement_basis_confirmed':'已确认共识测量口径', 'measurement.consensus_diameter_mm':'共识口径直径（mm）',
  'measurement.ctr':'实性成分占比（CTR）', 'comparison.same_lesion_confirmed':'已确认同一病灶',
  'comparison.measurements_comparable':'前后测量可比', 'comparison.solid_component_delta_mm':'实性成分直径变化（mm）',
  'comparison.volume_measured':'体积为实测值', 'comparison.vdt_days':'实测体积倍增时间（天）',
  'comparison.new_solid_nodule_confirmed':'已确认新发实性结节', 'context.active_surveillance_ggo_confirmed_by_clinician':'医生已确认进入GGO主动监测路径',
  'comparison.continuous_stability_confirmed_years':'已确认连续稳定年数', 'comparison.within_12_calendar_months':'比较在12个日历月内',
  'comparison.mean_diameter_delta_mm':'平均径变化（mm）', 'classification.system':'报告分类体系',
  'classification.version':'报告分类版本', 'classification.from_report_confirmed':'已核对分类来自原报告',
  'classification.category':'原报告分类', 'measurement.max_mm':'最大径（mm）', 'context.thyroid_exception_confirmed':'已核对甲状腺特殊情形',
  'comparison.solid_volume_measured':'实性区域体积为实测值', 'comparison.solid_volume_growth_percent':'实性区域体积变化（%）',
  'finding.report_explicit_simple_cyst':'报告明确为单纯囊肿', 'context.symptoms_status':'症状核对状态', 'finding.report_complex_features_confirmed':'已核对报告复杂特征',
}
const values:Record<string,string> = {lung:'肺',thyroid:'甲状腺',breast:'乳腺',liver:'肝',incidental:'偶发发现',screening:'筛查',solid:'实性',pure_ggo:'纯磨玻璃',part_solid:'部分实性',low:'低危',high:'高危',baseline:'基线筛查',annual:'年度筛查',absent_confirmed:'已核对无症状',present_confirmed:'已核对有症状'}
const parameterNames:Record<string,string> = {routine_followup:'常规随访',optional_first_ct_months:'可选首次CT（月）',first_ct_months:'首次CT时间范围（月）',optional_later_ct_months_from_index:'可选后续CT（距基线月数）',later_ct_months_from_index:'后续CT（距基线月数）',consider_options:'供医生考虑的选项',automatic_choice:'自动选择方案',selected_cases_exception:'保留选定病例例外',confirm_persistence_ct_months:'确认持续存在的CT时间（月）',if_persistent_then_interval_months:'持续存在后的间隔（月）',horizon_years_from_index:'观察期限（距基线年数）',specialist_review:'需专科审核',proposed_ldct_interval_months:'LDCT候选间隔（月）',needs_individual_factors:'需个体化核对',automatic_stop:'自动停止随访',attachment_thresholds_mm:'附件候选阈值（mm）',candidate_max_diameter_threshold_mm:'候选最大径阈值（mm）',operator:'边界运算符',unverified_exception_list:'待核查的特殊情形',short_interval_months:'短期监测（月）',continued_surveillance_months:'继续监测（月）',automatic_schedule:'自动排期',automatic_reclassification:'自动重分级',size_alone_not_schedule_trigger:'不单凭大小安排随访',attachment_diameter_threshold_mm:'附件直径阈值（mm）'}

function readable(value:unknown):string {
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (value === null) return '未设置'
  if (Array.isArray(value)) return value.map(readable).join('、')
  if (typeof value === 'object') return Object.entries(value).map(([key,v])=>`${parameterNames[key] || key}：${readable(v)}`).join('；')
  return values[String(value)] || String(value)
}

function Conditions({condition}:{condition:RuleCondition}) {
  if (condition.kind==='test') return <li className="condition-leaf"><span>{fieldNames[condition.field] || condition.field}</span><strong>{{eq:'为',in:'属于',lt:'<',lte:'≤',gt:'>',gte:'≥'}[condition.op]} {readable(condition.value)}</strong></li>
  return <li className="condition-group"><span>{condition.kind==='all'?'同时满足以下条件':'满足其中任一条件'}</span><ul>{condition.conditions.map((c,i)=><Conditions key={i} condition={c}/>)}</ul></li>
}

function RuleDetail({rule,catalog}:{rule:MedicalRule;catalog:RuleCatalog}) {
  return <article className="panel rule-detail" aria-label={`规则详情 ${rule.id}`}>
    <div className="rule-detail-header"><span className="rule-id">{rule.id}</span><span className="badge amber">未审核 · 禁用</span></div>
    <h2>{rule.title}</h2><p className="rule-scenario">{rule.scenario}</p>
    <div className="rule-boundary"><ShieldCheck size={18}/><span>本条仅供审核资料，不能作为患者的诊断、风险等级或下一步指令。</span></div>
    <h3>草案如何处理</h3><p className="rule-handling">{rule.draft_handling}</p>
    <h3>适用条件</h3>{rule.condition?<ul className="condition-root"><Conditions condition={rule.condition}/></ul>:<p className="rule-placeholder">尚未建立可核对条件，或该项属于流程设计、撤回记录。</p>}
    {Object.keys(rule.parameters).length>0&&<><h3>参数草案</h3><dl className="rule-parameters">{Object.entries(rule.parameters).map(([key,value])=><div key={key}><dt>{parameterNames[key] || key}</dt><dd>{readable(value)}</dd></div>)}</dl></>}
    <h3>依据与查证范围</h3><div className="rule-sources">{rule.source_refs.map((ref,i)=>{const source=catalog.sources.find(s=>s.id===ref.source_id);return <div className="rule-source" key={`${ref.source_id}-${i}`}><div className="rule-source-top"><FileCheck2 size={17}/><strong>{source?.title || ref.source_id}</strong></div><p className="source-locator">{ref.source_id} · {ref.locator}</p>{source&&<><span className="source-status">{verification[source.verification] || source.verification}</span><p>{source.coverage}</p>{source.limitations&&<p className="source-limit">限制：{source.limitations}</p>}{source.url&&/^https?:\/\//.test(source.url)&&<a className="source-link" href={source.url} target="_blank" rel="noreferrer">查看来源 <ExternalLink size={13}/></a>}</>}</div>})}</div>
    <h3>需要老师 / 团队确认</h3><div className="rule-questions">{rule.review_question_ids.map(id=>{const q=catalog.review_questions.find(item=>item.id===id);return q?<details key={id}><summary><span>{id}</span><strong>{q.topic}</strong><span className="question-priority">{q.priority} · {{pending:'待确认',source_resolved:'原文已核',partially_resolved:'部分确认',workflow_confirmed:'流程已确认'}[q.status]}</span></summary><p><b>问题：</b>{q.teacher_question}</p><p><b>所需依据：</b>{q.required_evidence}</p><p><b>当前处理：</b>{q.proposed_handling}</p>{q.decision&&<p><b>已记录结论：</b>{q.decision}</p>}{q.remaining_issue&&<p><b>剩余问题：</b>{q.remaining_issue}</p>}</details>:null})}</div>
    <RuleRevisionDraft key={`${catalog.package_version}:${rule.id}`} rule={rule} version={catalog.package_version}/>
    <div className="rule-detail-footer">资料查证 ≠ 医学审批。没有提供启用或批准操作。</div>
  </article>
}

export function RuleLibrary() {
  const [catalog,setCatalog]=useState<RuleCatalog|null>(null)
  const [error,setError]=useState('')
  const [loading,setLoading]=useState(true)
  const [query,setQuery]=useState('')
  const [organ,setOrgan]=useState('all')
  const [status,setStatus]=useState('all')
  const [activeId,setActiveId]=useState('')
  const [mobileDetail,setMobileDetail]=useState(false)
  const load=()=>{setLoading(true);setError('');api.ruleCatalog().then(setCatalog).catch(e=>setError(e instanceof Error?e.message:'规则资料读取失败')).finally(()=>setLoading(false))}
  useEffect(()=>{load()},[])
  if (loading) return <div className="loading-panel" role="status"><LoaderCircle className="spin"/><p>正在读取规则审核资料…</p></div>
  if (!catalog || error) return <section className="panel workflow-error" role="alert"><BookOpen size={30}/><h2>暂时无法读取规则资料</h2><p>{error}</p><button className="button secondary" onClick={load}>重新读取规则</button></section>
  const filtered=catalog.rules.filter(r=>(organ==='all'||r.organ===organ)&&(status==='all'||r.lifecycle===status)&&`${r.id} ${r.title} ${r.scenario} ${r.draft_handling} ${r.review_question_ids.join(' ')}`.toLowerCase().includes(query.toLowerCase()))
  const selected=filtered.find(r=>r.id===activeId)||filtered[0]
  return <section className="rule-workspace">
    <div className="rule-overview"><div><h2>规则资料库</h2><p>候选条款、适用条件与待审问题</p></div><div className="rule-overview-count"><strong>{catalog.rules.length}</strong><span>规则条目</span></div></div>
    <div className="catalog-metrics"><div><Layers size={19}/><strong>{catalog.rules.filter(r=>r.lifecycle==='draft').length}</strong><span>审核草案</span></div><div><FileCheck2 size={19}/><strong>{catalog.rules.filter(r=>r.lifecycle==='blocked').length}</strong><span>待核原文 / 条件</span></div><div><Info size={19}/><strong>{catalog.review_questions.filter(q=>q.status==='pending'||q.status==='partially_resolved').length}</strong><span>待处理问题</span></div><div><ShieldCheck size={19}/><strong>0</strong><span>已启用规则</span></div></div>
    <div className="notice-box rules-notice"><Info size={18}/><p><strong>全部未审核、全部禁用。</strong>包含医学候选、数据核对和流程设计条目；条目数量不代表已验证医学规则数量。仅供本地演示查看，不生成患者建议。</p></div>
    <div className="panel rule-filter-panel"><div className="rule-organ-tabs" aria-label="按器官筛选规则">{Object.entries(organs).map(([id,label])=><button key={id} className={organ===id?'selected':''} aria-pressed={organ===id} onClick={()=>{setOrgan(id);setMobileDetail(false)}}>{label}<span>{id==='all'?catalog.rules.length:catalog.rules.filter(r=>r.organ===id).length}</span></button>)}</div><div className="rule-search-row"><label className="search-field"><Search size={17}/><input aria-label="搜索规则" value={query} onChange={e=>{setQuery(e.target.value);setMobileDetail(false)}} placeholder="搜索规则编号、条款或待审问题，例如 T03、五年"/></label><label className="select-wrapper"><select aria-label="筛选规则生命周期" value={status} onChange={e=>{setStatus(e.target.value);setMobileDetail(false)}}><option value="all">全部生命周期</option>{Object.entries(lifecycle).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label></div></div>
    <div className={`rules-layout ${mobileDetail?'show-rule-detail':''}`}><section className="rule-list" aria-label="规则条目列表"><div className="rule-list-caption"><span>显示 {filtered.length} 条</span><span>医学审批均为未审核</span></div>{filtered.length?filtered.map(r=><button className={`rule-card ${selected?.id===r.id?'selected':''}`} key={r.id} onClick={()=>{setActiveId(r.id);setMobileDetail(true)}} aria-pressed={selected?.id===r.id}><div className="rule-card-meta"><span className="rule-id">{r.id}</span><span>{kinds[r.kind]}</span><ChevronRight size={16}/></div><h3>{r.title}</h3><p>{r.scenario}</p><div className="rule-card-tags"><span className={`rule-state ${r.lifecycle}`}>{lifecycle[r.lifecycle]}</span><span>{verification[r.source_verification]}</span></div></button>):<div className="panel empty-state"><Search size={28}/><h3>没有符合条件的条目</h3><p>试试其他器官、状态或关键词。</p></div>}</section><div className="rule-detail-wrap">{mobileDetail&&<button className="text-button back-to-rules" onClick={()=>setMobileDetail(false)}>← 返回规则列表</button>}{selected&&<RuleDetail rule={selected} catalog={catalog}/>}</div></div>
    <p className="catalog-version">规则包 {catalog.package_version} · 整理日期 {catalog.generated_on} · 资料由后端API读取</p>
  </section>
}
