# 逐条规则审核卡片

版本：0.2.0-review.20261126；全部未审核、全部禁用；仅供离线合成条件核对。

数据源为backend/rules/medical_rules.v0.1.json。参数均为审核草案，不能解释为给患者的指令。

## L01 · 单发实性 <6mm，低危

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：原文为无需常规随访；仅供老师审查，不形成系统停随访决定。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "solid" 且 measurement.mean_mm_rounded < 6 且 context.clinical_risk = "low")`

参数草案：`{"routine_followup": false}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L02 · 单发实性 <6mm，高危

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：结合形态/上叶位置等由医生选择是否12个月复查。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "solid" 且 measurement.mean_mm_rounded < 6 且 context.clinical_risk = "high")`

参数草案：`{"optional_first_ct_months": [12, 12]}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L03 · 单发实性 6–8mm，低危

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：初次复查和是否再复查需结合形态、稳定性与个体背景。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "solid" 且 measurement.mean_mm_rounded ≥ 6 且 measurement.mean_mm_rounded ≤ 8 且 context.clinical_risk = "low")`

参数草案：`{"first_ct_months": [6, 12], "optional_later_ct_months_from_index": [18, 24]}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L04 · 单发实性 6–8mm，高危

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：保留两阶段时间范围，尚不生成到期日。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "solid" 且 measurement.mean_mm_rounded ≥ 6 且 measurement.mean_mm_rounded ≤ 8 且 context.clinical_risk = "high")`

参数草案：`{"first_ct_months": [6, 12], "later_ct_months_from_index": [18, 24]}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L05 · 单发实性 >8mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：列为临床个体化评估草案，不自动选择侵入性操作。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "solid" 且 measurement.mean_mm_rounded > 8)`

参数草案：`{"consider_options": ["CT约3个月", "PET/CT", "组织取样"], "automatic_choice": false}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L06 · 单发纯磨玻璃 <6mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：保留选定病例例外；不能因未匹配本规则而判断安全。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "pure_ggo" 且 measurement.mean_mm_rounded < 6)`

参数草案：`{"routine_followup": false, "selected_cases_exception": true}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L07 · 单发纯磨玻璃 ≥6mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：须先确认持续存在；五年不是全器官自动终止条件。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "pure_ggo" 且 measurement.mean_mm_rounded ≥ 6)`

参数草案：`{"confirm_persistence_ct_months": [6, 12], "if_persistent_then_interval_months": 24, "horizon_years_from_index": 5}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L08 · 单发部分实性 <6mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：保留小病灶实性部分难以可靠界定的限制，供医生审核。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "part_solid" 且 measurement.mean_mm_rounded < 6)`

参数草案：`{"routine_followup": false, "selected_cases_exception": true}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L09 · 部分实性 ≥6mm且实性部分 <6mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：持续存在后才进入后续监测分支。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "part_solid" 且 measurement.mean_mm_rounded ≥ 6 且 measurement.solid_component_mm_rounded < 6)`

参数草案：`{"confirm_persistence_ct_months": [3, 6], "if_persistent_then_interval_months": 12, "horizon_years_from_index": 5}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L10 · 部分实性且实性部分 ≥6mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：成人单发偶发结节；Fleischner-2017。

处理草案：专科审核持续性、形态等；不据尺寸自动判恶性或决定手术。

条件：`(organ = "lung" 且 context.selected_guideline = "Fleischner-2017" 且 context.discovery = "incidental" 且 context.age_years ≥ 35 且 context.known_primary_cancer = false 且 context.immunocompromised = false 且 context.modality = "CT" 且 context.nodule_count = 1 且 measurement.unit = "mm" 且 measurement.rounding_verified = true 且 finding.density = "part_solid" 且 measurement.mean_mm_rounded ≥ 6 且 measurement.solid_component_mm_rounded ≥ 6)`

参数草案：`{"specialist_review": true}`

来源：LOCAL-1 · §4.1–4.2，L109–126；FLEISCHNER-2017 · 适用范围、表1及Recommendations 1/3/4。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L11 · 中国2026基线筛查低尺寸分支

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：基线筛查；全文待核。

处理草案：附件提出年度筛查；未核原表，暂不采纳为医学时间表。

条件：`(organ = "lung" 且 context.discovery = "screening" 且 context.selected_guideline = "CMA-Lung-2026" 且 measurement.unit = "mm" 且 context.screen_round = "baseline" 且 ((finding.density = "pure_ggo" 且 measurement.mean_mm < 8) 或 (finding.density = "solid" 且 measurement.mean_mm < 5) 或 (finding.density = "part_solid" 且 measurement.solid_component_mm < 5)))`

来源：LOCAL-1 · §4.3，L130–150；LOCAL-2 · P073–089；CMA-LUNG-2026 · 原文筛查结果管理表待取得。

待审：Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L12 · 中国2026基线筛查后进一步检查

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：基线筛查；全文待核。

处理草案：附件GGO≥8mm、实性/实性部分≥5mm及HRCT分支待原表核实。

条件：未建立可核对表达式。

参数草案：`{"attachment_thresholds_mm": {"ggo": 8, "solid_or_solid_component": 5}}`

来源：LOCAL-1 · §4.3，L130–150；LOCAL-2 · P073–089；CMA-LUNG-2026 · 原文筛查结果管理表待取得。

待审：Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L13 · 中国2026治疗反应后分流

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：临床已处理、响应评估；全文待核。

处理草案：基线和年度新发的部分吸收不能写“后续同上”：转载检索段分别为3–6月与6月。仅记录经医生确认的响应状态；来源完整性有限，保持阻塞。

条件：未建立可核对表达式。

参数草案：`{"response_paths": {"baseline_partial_absorption": {"hrct_months": [3, 6]}, "annual_new_nodule_partial_absorption": {"hrct_months": [6, 6]}}, "source_completeness": "reprint_search_extract_only"}`

来源：LOCAL-1 · §4.3，L130–150；LOCAL-2 · P073–089；CMA-LUNG-2026 · 原文筛查结果管理表待取得；CMA-2026-REPRINT · 筛查结果管理（一）（二），检索片段。

待审：Q02, Q15, Q22；医学审批：unreviewed；启用：false。

## L14 · 年度筛查新发 <5mm

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：年度筛查新发；全文待核。

处理草案：附件分别提出短期复查/临床评估；新发判定、测量对象及时间表待原文。

条件：`(organ = "lung" 且 context.discovery = "screening" 且 context.selected_guideline = "CMA-Lung-2026" 且 measurement.unit = "mm" 且 context.screen_round = "annual" 且 finding.is_new_confirmed = true 且 measurement.mean_mm < 5)`

来源：LOCAL-1 · §4.3，L130–150；LOCAL-2 · P073–089；CMA-LUNG-2026 · 原文筛查结果管理表待取得。

待审：Q02, Q03, Q17, Q22；医学审批：unreviewed；启用：false。

## L15 · 年度筛查新发 ≥5mm

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：年度筛查新发；全文待核。

处理草案：附件分别提出短期复查/临床评估；新发判定、测量对象及时间表待原文。

条件：`(organ = "lung" 且 context.discovery = "screening" 且 context.selected_guideline = "CMA-Lung-2026" 且 measurement.unit = "mm" 且 context.screen_round = "annual" 且 finding.is_new_confirmed = true 且 measurement.mean_mm ≥ 5)`

来源：LOCAL-1 · §4.3，L130–150；LOCAL-2 · P073–089；CMA-LUNG-2026 · 原文筛查结果管理表待取得。

待审：Q02, Q03, Q17, Q22；医学审批：unreviewed；启用：false。

## L16 · 多发肺结节逐一留存与综合审核

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：多发肺结节。

处理草案：每个病灶保留独立观察与关联，提交综合人工审核，不只处理最大者。

条件：`(organ = "lung" 且 context.nodule_count > 1)`

来源：LOCAL-1 · §4.3；LUNG-CONSENSUS-2026 · 专家共识10。

待审：Q02, Q17, Q22；医学审批：unreviewed；启用：false。

## L17 · 已确认低风险GGO的主动监测草案

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：专科已确认低风险背景。

处理草案：保留主动监测选项；不能由20mm与CTR两个数字自行判为低风险。

条件：`(organ = "lung" 且 context.selected_guideline = "CN-Precision-2026" 且 context.low_risk_ggo_confirmed_by_clinician = true 且 finding.density 属于 ["pure_ggo", "part_solid"] 且 measurement.unit = "mm" 且 measurement.consensus_measurement_basis_confirmed = true 且 measurement.consensus_diameter_mm ≤ 20 且 measurement.ctr ≤ 0.25)`

参数草案：`{"proposed_ldct_interval_months": [6, 12]}`

来源：LOCAL-1 · §4.4，L154–169；LUNG-CONSENSUS-2026 · 专家共识11及解释。

待审：Q01, Q02, Q03, Q22；医学审批：unreviewed；启用：false。

## L18 · 实性部分增加 ≥2mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：2026共识11主动监测过程中。

处理草案：提交专科评估是否干预；不自动安排手术，不以单径推算真实体积/VDT。

条件：`(organ = "lung" 且 context.selected_guideline = "CN-Precision-2026" 且 context.active_surveillance_ggo_confirmed_by_clinician = true 且 measurement.unit = "mm" 且 comparison.same_lesion_confirmed = true 且 comparison.measurements_comparable = true 且 comparison.solid_component_delta_mm ≥ 2)`

来源：LOCAL-1 · §4.4，L154–169；LUNG-CONSENSUS-2026 · 专家共识11及解释。

待审：Q03, Q04, Q17, Q22；医学审批：unreviewed；启用：false。

## L19 · 实测体积倍增时间 <400天

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：2026共识11主动监测过程中。

处理草案：提交专科评估是否干预；不自动安排手术，不以单径推算真实体积/VDT。

条件：`(organ = "lung" 且 context.selected_guideline = "CN-Precision-2026" 且 context.active_surveillance_ggo_confirmed_by_clinician = true 且 measurement.unit = "mm" 且 comparison.same_lesion_confirmed = true 且 comparison.measurements_comparable = true 且 (comparison.volume_measured = true 且 comparison.vdt_days > 0 且 comparison.vdt_days < 400))`

来源：LOCAL-1 · §4.4，L154–169；LUNG-CONSENSUS-2026 · 专家共识11及解释。

待审：Q03, Q04, Q17, Q22；医学审批：unreviewed；启用：false。

## L20 · 主动监测期间确认新发实性结节

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：2026共识11主动监测过程中。

处理草案：提交专科综合评估；“新发实性结节”不是原GGO内“新出现实性成分”。新结节需独立Finding及前后报告证据，不按原病灶增长合并。

条件：`(organ = "lung" 且 context.selected_guideline = "CN-Precision-2026" 且 context.active_surveillance_ggo_confirmed_by_clinician = true 且 measurement.unit = "mm" 且 comparison.new_solid_nodule_confirmed = true)`

来源：LOCAL-1 · §4.4，L154–169；LUNG-CONSENSUS-2026 · 专家共识11及解释。

待审：Q03, Q04, Q17, Q22；医学审批：unreviewed；启用：false。

## L21 · 小型亚实性稳定五年后个体化讨论

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：2026共识9；连续稳定证据完整。

处理草案：小型分支仅可个体化讨论延长或停止；较大分支保留继续监测审核，均不自动关闭任务。

条件：`(organ = "lung" 且 context.selected_guideline = "CN-Precision-2026" 且 comparison.same_lesion_confirmed = true 且 comparison.continuous_stability_confirmed_years ≥ 5 且 measurement.unit = "mm" 且 measurement.consensus_measurement_basis_confirmed = true 且 ((finding.density = "pure_ggo" 且 measurement.consensus_diameter_mm < 10) 或 (finding.density = "part_solid" 且 measurement.consensus_diameter_mm < 8)))`

参数草案：`{"needs_individual_factors": ["年龄", "预期寿命", "个人意愿"], "automatic_stop": false}`

来源：LOCAL-1 · §8.5；LOCAL-2 · P119–141；LUNG-CONSENSUS-2026 · 专家共识9及解释。

待审：Q03, Q05, Q17, Q22；医学审批：unreviewed；启用：false。

## L22 · 较大型亚实性稳定五年仍需审核监测

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：2026共识9；连续稳定证据完整。

处理草案：小型分支仅可个体化讨论延长或停止；较大分支保留继续监测审核，均不自动关闭任务。

条件：`(organ = "lung" 且 context.selected_guideline = "CN-Precision-2026" 且 comparison.same_lesion_confirmed = true 且 comparison.continuous_stability_confirmed_years ≥ 5 且 measurement.unit = "mm" 且 measurement.consensus_measurement_basis_confirmed = true 且 ((finding.density = "pure_ggo" 且 measurement.consensus_diameter_mm ≥ 10) 或 (finding.density = "part_solid" 且 measurement.consensus_diameter_mm ≥ 8)))`

参数草案：`{"needs_individual_factors": ["年龄", "预期寿命", "个人意愿"], "automatic_stop": false}`

来源：LOCAL-1 · §8.5；LOCAL-2 · P119–141；LUNG-CONSENSUS-2026 · 专家共识9及解释。

待审：Q03, Q05, Q17, Q22；医学审批：unreviewed；启用：false。

## L23 · Lung-RADS v2022增长严格 >1.5mm

器官/类型：lung / medical；生命周期：draft；资料核查：clause_verified。

场景：仅2022版筛查增长定义。

处理草案：仅标记该版增长定义的候选匹配，不自动生成Lung-RADS类别。

条件：`(organ = "lung" 且 context.discovery = "screening" 且 context.selected_guideline = "Lung-RADS-2022" 且 measurement.unit = "mm" 且 comparison.same_lesion_confirmed = true 且 comparison.measurements_comparable = true 且 comparison.within_12_calendar_months = true 且 comparison.mean_diameter_delta_mm > 1.5)`

来源：LOCAL-1 · L166（≥修正为>，仅2022）；LUNGRADS-2022 · Growth定义及注释。

待审：Q02, Q03, Q04, Q17, Q22；医学审批：unreviewed；启用：false。

## L24 · Lung-RADS v2026完整管理表待核

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：2026筛查版本。

处理草案：不得把2022增长/尺寸阈值换版本号后作为2026执行规则。

条件：未建立可核对表达式。

来源：LOCAL-1 · §4及增长对照表；LUNGRADS-2026 · 官方版本入口。

待审：Q02, Q04, Q22；医学审批：unreviewed；启用：false。

## L25 · Fleischner增长阈值与测量白皮书待核

器官/类型：lung / medical；生命周期：blocked；资料核查：local_only。

场景：偶发结节跨年比较。

处理草案：附件≥2mm与>2mm互相冲突；增长不是癌症诊断，暂不设置通用阈值。

条件：未建立可核对表达式。

来源：LOCAL-1 · §4.4与§8的2mm边界冲突。

待审：Q03, Q04, Q17, Q22；医学审批：unreviewed；启用：false。

## L26 · 中国2024纯GGO须按尺寸和首次/后续复查分层

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：中国2024共识适用分支。

处理草案：撤回≤10mm一律年度的简写。转载推荐12/13显示≤5mm首次6月、5–10mm首次3月及随后6月等区别；准确边界、持续性及后续方案核对原页前不执行。

条件：未建立可核对表达式。

参数草案：`{"reject_blanket_annual_rule": true, "source_completeness": "reprint_only"}`

来源：LOCAL-1 · §4.2；CN-LUNG-2024 · 原文条款待取得；CN2024-REPRINT · 推荐12–13。

待审：Q02, Q03, Q05, Q22；医学审批：unreviewed；启用：false。

## L27 · 国家卫健委筛查15mm分支待核

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：高危筛查人群，非偶发入口。

处理草案：附件≥15mm且不能排除恶性、处理后1–3月复查等表述待完整附件核查；不自动给抗菌药或指定诊治。

条件：未建立可核对表达式。

参数草案：`{"attachment_diameter_threshold_mm": 15}`

来源：LOCAL-1 · L114；NHC-LUNG-2024 · 方案原附件管理条款待取得。

待审：Q02, Q03, Q15, Q22；医学审批：unreviewed；启用：false。

## L28 · 撤回“增大>10mm即恶性提示”通用规则

器官/类型：lung / excluded；生命周期：excluded；资料核查：local_only。

场景：含混且越界的历史表达。

处理草案：原稿无法区分最终大小>10mm与差值>10mm；不能由此诊断恶性或自动建议活检/手术。

条件：未建立可核对表达式。

来源：LOCAL-1 · L126。

待审：Q03, Q04, Q22；医学审批：unreviewed；启用：false。

## L29 · NCCN及中国2024其他增长/尺寸分支待核

器官/类型：lung / medical；生命周期：blocked；资料核查：partial。

场景：其他规范不得作隐含默认值。

处理草案：附件NCCN>1.5mm、2024实性≤4mm年度/4–6mm短期等均未取得相应版本原文；报告语言不能选择指南。

条件：未建立可核对表达式。

来源：LOCAL-1 · L111、L167–169；CN-LUNG-2024 · 相应原文条款待取得。

待审：Q02, Q03, Q04, Q22；医学审批：unreviewed；启用：false。

## T01 · 甲状腺报告已给分类原样留存

器官/类型：thyroid / quality；生命周期：draft；资料核查：design_basis。

场景：报告已有分类。

处理草案：不按超声特征计分重算分类；C-TIRADS、ACR TI-RADS、K-TIRADS等不可混写。

条件：`(organ = "thyroid" 且 classification.system = "C-TIRADS" 且 classification.from_report_confirmed = true 且 measurement.unit = "mm")`

参数草案：`{"additional_2025_indications": {"diffuse_scattered_microcalcifications": "2.1(6)，仅记录报告/医生已给背景", "molecular_testing_need": "2.1(7)，需临床确认需求"}}`

来源：LOCAL-1 · §5；PLAN · 不进行原始影像诊断；THYROID-2025-FULL · §2.1(6)–(7)，补记原整理遗漏。

待审：Q01, Q03, Q08, Q22；医学审批：unreviewed；启用：false。

## T02 · C-TIRADS 3穿刺阈值候选

器官/类型：thyroid / medical；生命周期：blocked；资料核查：clause_verified。

场景：采用2025 FNAB共识的对应分支；尚未临床启用。

处理草案：已核原文；保留候选供护士核对，仍因版本适用/医学审批未完成而阻塞，不生成个体穿刺建议。

条件：`(organ = "thyroid" 且 classification.system = "C-TIRADS" 且 classification.from_report_confirmed = true 且 measurement.unit = "mm" 且 classification.category = "3" 且 measurement.max_mm ≥ 20)`

参数草案：`{"candidate_max_diameter_threshold_mm": 20, "operator": ">="}`

来源：LOCAL-1 · §5，L175–211；LOCAL-2 · P056–072；THYROID-FNA-2025 · 穿刺指征/随访变化原文待取得；THYROID-2025-FULL · §2.1。

待审：Q03, Q06, Q22；医学审批：unreviewed；启用：false。

## T03 · C-TIRADS 4A穿刺阈值候选

器官/类型：thyroid / medical；生命周期：blocked；资料核查：clause_verified。

场景：采用2025 FNAB共识的对应分支；尚未临床启用。

处理草案：已核原文；保留候选供护士核对，仍因版本适用/医学审批未完成而阻塞，不生成个体穿刺建议。

条件：`(organ = "thyroid" 且 classification.system = "C-TIRADS" 且 classification.from_report_confirmed = true 且 measurement.unit = "mm" 且 classification.category = "4A" 且 measurement.max_mm ≥ 15)`

参数草案：`{"candidate_max_diameter_threshold_mm": 15, "operator": ">="}`

来源：LOCAL-1 · §5，L175–211；LOCAL-2 · P056–072；THYROID-FNA-2025 · 穿刺指征/随访变化原文待取得；THYROID-2025-FULL · §2.1。

待审：Q03, Q06, Q22；医学审批：unreviewed；启用：false。

## T04 · C-TIRADS 4B–5穿刺尺寸候选

器官/类型：thyroid / medical；生命周期：blocked；资料核查：clause_verified。

场景：采用2025 FNAB共识的对应分支；尚未临床启用。

处理草案：已核原文；保留候选供护士核对，仍因版本适用/医学审批未完成而阻塞，不生成个体穿刺建议。

条件：`(organ = "thyroid" 且 classification.system = "C-TIRADS" 且 classification.from_report_confirmed = true 且 measurement.unit = "mm" 且 classification.category 属于 ["4B", "4C", "5"] 且 measurement.max_mm ≥ 10)`

参数草案：`{"candidate_max_diameter_threshold_mm": 10, "operator": ">="}`

来源：LOCAL-1 · §5，L175–211；LOCAL-2 · P056–072；THYROID-FNA-2025 · 穿刺指征/随访变化原文待取得；THYROID-2025-FULL · §2.1。

待审：Q03, Q06, Q22；医学审批：unreviewed；启用：false。

## T05 · 4B–5且 <10mm特殊情形

器官/类型：thyroid / medical；生命周期：blocked；资料核查：clause_verified。

场景：采用2025 FNAB共识的对应分支；尚未临床启用。

处理草案：已核原文；保留候选供护士核对，仍因版本适用/医学审批未完成而阻塞，不生成个体穿刺建议。

条件：`(organ = "thyroid" 且 classification.system = "C-TIRADS" 且 classification.from_report_confirmed = true 且 measurement.unit = "mm" 且 classification.category 属于 ["4B", "4C", "5"] 且 measurement.max_mm < 10 且 context.thyroid_exception_confirmed = true)`

参数草案：`{"source_checked_exception_list": ["多灶/邻被膜气管喉返神经", "可疑颈淋巴结", "拟手术或消融", "降钙素异常", "家族/遗传史", "童年颈部辐射", "FDG-PET阳性", "对侧确诊癌需手术"]}`

来源：LOCAL-1 · §5，L175–211；LOCAL-2 · P056–072；THYROID-FNA-2025 · 穿刺指征/随访变化原文待取得；THYROID-2025-FULL · §2.1。

待审：Q06, Q16, Q22；医学审批：unreviewed；启用：false。

## T06 · 甲状腺实性区域体积增加 >50%待核

器官/类型：thyroid / medical；生命周期：blocked；资料核查：clause_verified。

场景：采用2025 FNAB共识的对应分支；尚未临床启用。

处理草案：2025原文为实性区域体积>50%；与其他版本总体积说法分开保留，不以单径估算体积，不以老师径线AND答复替代独立体积支路。

条件：`(organ = "thyroid" 且 classification.system = "C-TIRADS" 且 classification.from_report_confirmed = true 且 measurement.unit = "mm" 且 comparison.same_lesion_confirmed = true 且 comparison.solid_volume_measured = true 且 comparison.solid_volume_growth_percent > 50)`

来源：LOCAL-1 · §5，L175–211；LOCAL-2 · P056–072；THYROID-FNA-2025 · 穿刺指征/随访变化原文待取得；THYROID-2025-FULL · §2.1。

待审：Q03, Q07, Q17, Q22；医学审批：unreviewed；启用：false。

## T07 · 甲状腺径线增长双条件：AND已确认，轴与边界待定

器官/类型：thyroid / medical；生命周期：blocked；资料核查：clause_verified。

场景：多轴可比测量。

处理草案：老师确认20%和2mm同时满足。尚未明确每轴/最大径及>与≥，不擅自补成可执行公式。

条件：未建立可核对表达式。

参数草案：`{"combination": "AND", "relative_percent": 20, "absolute_delta_mm": 2, "axis_semantics": "pending", "boundary_operators": "pending"}`

来源：LOCAL-1 · §5，L175–211；LOCAL-2 · P056–072；THYROID-FNA-2025 · 穿刺指征/随访变化原文待取得；THYROID-2025-FULL · §2.1(5)；TEACHER-RELAY · 回复2。

待审：Q03, Q07, Q17, Q22；医学审批：unreviewed；启用：false。

## T08 · 甲状腺随访结束须护士临床确认，禁止跨体系自动套用

器官/类型：thyroid / workflow；生命周期：draft；资料核查：design_basis。

场景：历史错误。

处理草案：保留不同TI-RADS体系的有条件影像随访建议；本项目结束随访由护士根据临床决定，记录理由，不自动按五年停止。

条件：未建立可核对表达式。

参数草案：`{"automatic_stop": false, "decision_owner": "followup_nurse", "requires_clinical_context": true}`

来源：LOCAL-2 · P133、P141、P158；TEACHER-RELAY · 回复1；KTIRADS-2021 · 随访章节；不可套C-TIRADS。

待审：Q05, Q22；医学审批：unreviewed；启用：false。

## T09 · C-TIRADS 6既往确诊背景核对

器官/类型：thyroid / medical；生命周期：blocked；资料核查：clause_verified。

场景：采用2025 FNAB共识的对应分支；尚未临床启用。

处理草案：已核原文；保留候选供护士核对，仍因版本适用/医学审批未完成而阻塞，不生成个体穿刺建议。

条件：`(organ = "thyroid" 且 classification.system = "C-TIRADS" 且 classification.from_report_confirmed = true 且 measurement.unit = "mm" 且 classification.category = "6")`

来源：LOCAL-1 · §5，L175–211；LOCAL-2 · P056–072；THYROID-FNA-2025 · 穿刺指征/随访变化原文待取得；THYROID-2025-FULL · §2.1。

待审：Q06, Q21, Q22；医学审批：unreviewed；启用：false。

## B01 · BI-RADS 0为评估未完成

器官/类型：breast / medical；生命周期：draft；资料核查：clause_verified。

场景：v2025超声报告已给分类。

处理草案：核对需补充检查或既往片，不将0当低风险。

条件：`(organ = "breast" 且 context.modality = "US" 且 classification.system = "BI-RADS" 且 classification.version = "v2025" 且 classification.from_report_confirmed = true 且 classification.category 属于 ["0"])`

来源：LOCAL-1 · §6，L224–236；BIRADS-2025-US · 第4–5页 Assessment Categories。

待审：Q01, Q08, Q13, Q22；医学审批：unreviewed；启用：false。

## B02 · BI-RADS 1/2保留原报告含义

器官/类型：breast / medical；生命周期：draft；资料核查：clause_verified。

场景：v2025超声报告已给分类。

处理草案：保留常规筛查语义，年龄/频率等不由类别单独生成。

条件：`(organ = "breast" 且 context.modality = "US" 且 classification.system = "BI-RADS" 且 classification.version = "v2025" 且 classification.from_report_confirmed = true 且 classification.category 属于 ["1", "2"])`

来源：LOCAL-1 · §6，L224–236；BIRADS-2025-US · 第4–5页 Assessment Categories。

待审：Q01, Q08, Q13, Q22；医学审批：unreviewed；启用：false。

## B03 · BI-RADS 3短期或继续监测

器官/类型：breast / medical；生命周期：draft；资料核查：clause_verified。

场景：v2025超声报告已给分类。

处理草案：保留首次与继续监测的区别，完整日程待老师确认。

条件：`(organ = "breast" 且 context.modality = "US" 且 classification.system = "BI-RADS" 且 classification.version = "v2025" 且 classification.from_report_confirmed = true 且 classification.category 属于 ["3"])`

参数草案：`{"short_interval_months": 6, "continued_surveillance_months": 12, "automatic_schedule": false}`

来源：LOCAL-1 · §6，L224–236；BIRADS-2025-US · 第4–5页 Assessment Categories。

待审：Q01, Q08, Q09, Q13, Q21, Q22；医学审批：unreviewed；启用：false。

## B04 · BI-RADS 4进入组织学评估讨论

器官/类型：breast / medical；生命周期：draft；资料核查：clause_verified。

场景：v2025超声报告已给分类。

处理草案：原报告分类对应专科评估；不显示个人化恶性概率或自动排活检。

条件：`(organ = "breast" 且 context.modality = "US" 且 classification.system = "BI-RADS" 且 classification.version = "v2025" 且 classification.from_report_confirmed = true 且 classification.category 属于 ["4"])`

来源：LOCAL-1 · §6，L224–236；BIRADS-2025-US · 第4–5页 Assessment Categories。

待审：Q01, Q08, Q13, Q22；医学审批：unreviewed；启用：false。

## B05 · BI-RADS 5进入专科核对

器官/类型：breast / medical；生命周期：draft；资料核查：clause_verified。

场景：v2025超声报告已给分类。

处理草案：保留原报告提示并交医生核对组织学评估；不新下癌症诊断。

条件：`(organ = "breast" 且 context.modality = "US" 且 classification.system = "BI-RADS" 且 classification.version = "v2025" 且 classification.from_report_confirmed = true 且 classification.category 属于 ["5"])`

来源：LOCAL-1 · §6，L224–236；BIRADS-2025-US · 第4–5页 Assessment Categories。

待审：Q01, Q08, Q13, Q22；医学审批：unreviewed；启用：false。

## B06 · BI-RADS 6需核对已知活检背景

器官/类型：breast / medical；生命周期：draft；资料核查：clause_verified。

场景：v2025超声报告已给分类。

处理草案：进入既有治疗团队路径，保留阶段与病理证据。

条件：`(organ = "breast" 且 context.modality = "US" 且 classification.system = "BI-RADS" 且 classification.version = "v2025" 且 classification.from_report_confirmed = true 且 classification.category 属于 ["6"])`

来源：LOCAL-1 · §6，L224–236；BIRADS-2025-US · 第4–5页 Assessment Categories。

待审：Q01, Q08, Q09, Q13, Q21, Q22；医学审批：unreviewed；启用：false。

## B07 · 乳腺增长触发人工复核，不自动改分类

器官/类型：breast / medical；生命周期：blocked；资料核查：local_only。

场景：同一病灶跨年变化。

处理草案：撤回自动3→4逻辑；>20%及6个月适用模态和测量依据需另核。

条件：未建立可核对表达式。

参数草案：`{"automatic_reclassification": false}`

来源：LOCAL-1 · L236；PLAN · 仅报告追踪，不从影像重分级。

待审：Q03, Q10, Q17, Q22；医学审批：unreviewed；启用：false。

## B08 · BI-RADS细分及术语变化待核

器官/类型：breast / quality；生命周期：blocked；资料核查：partial。

场景：不同模态/版本。

处理草案：已补MG官方摘要边界；不把类别人群概率当患者个人概率。US仍保留microlobulated，禁止全模态替换。MRI新增子类与v2025增长条款仍需完整手册，不据旧研究体积阈值推出直径升级。

条件：未建立可核对表达式。

参数草案：`{"category_likelihood_semantics_only": {"4A": {"gt": 2, "lte": 10}, "4B": {"gt": 10, "lte": 50}, "4C_upper": {"lt": 95}, "5_lower": {"gte": 95}}, "personal_risk_calculation": false, "forced_terminology_replacement": false}`

来源：LOCAL-1 · §6.1–6.2；LOCAL-2 · P048–055；BIRADS-2025-RELEASE · 仅版本/日期已核；BIRADS-2025-MG · 第4页评估表；证据报告另列四模态。

待审：Q08, Q13, Q22；医学审批：unreviewed；启用：false。

## H01 · 明确单纯肝囊肿且确认无症状

器官/类型：liver / medical；生命周期：draft；资料核查：clause_verified。

场景：单纯囊肿限定范围。

处理草案：原文支持无需常规随访；不自行从“肝囊肿”三个字推断单纯性或无症状。

条件：`(organ = "liver" 且 finding.report_explicit_simple_cyst = true 且 context.symptoms_status = "absent_confirmed")`

参数草案：`{"routine_followup": false, "size_alone_not_schedule_trigger": true}`

来源：LOCAL-1 · §7.1，L269–273；ACG-LIVER-2024 · 官方摘要 Simple Cyst行。

待审：Q01, Q11, Q12, Q22；医学审批：unreviewed；启用：false。

## H02 · 单纯肝囊肿伴症状需临床评估

器官/类型：liver / medical；生命周期：draft；资料核查：clause_verified。

场景：需医生确认症状归因。

处理草案：症状原因交临床评估，不由系统决定手术或穿刺。

条件：`(organ = "liver" 且 finding.report_explicit_simple_cyst = true 且 context.symptoms_status = "present_confirmed")`

来源：LOCAL-1 · §7.1，L269–273；ACG-LIVER-2024 · 官方摘要 Simple Cyst行。

待审：Q11, Q12, Q22；医学审批：unreviewed；启用：false。

## H03 · 肝囊性病变复杂特征待进一步核对

器官/类型：liver / medical；生命周期：draft；资料核查：clause_verified。

场景：报告已给复杂特征。

处理草案：提交进一步临床/影像评估，不把复杂囊肿直接诊断为恶性。

条件：`(organ = "liver" 且 finding.report_complex_features_confirmed = true)`

来源：LOCAL-1 · §7.1，L269–273；ACG-LIVER-2024 · 官方摘要 Simple Cyst行。

待审：Q08, Q11, Q12, Q22；医学审批：unreviewed；启用：false。

## H04 · 无症状复杂肝囊肿：MDT后考虑6–12月监测

器官/类型：liver / medical；生命周期：draft；资料核查：clause_verified。

场景：ACG2024 Key concept41；无症状复杂囊肿。

处理草案：纠正前版撤回过度：原文有此有条件建议。必须区分无症状、复杂特征、MDT讨论以及考虑监测，不能统一自动排期。

条件：`(organ = "liver" 且 finding.report_complex_features_confirmed = true 且 context.symptoms_status = "absent_confirmed" 且 context.mdt_recommendation_confirmed = true)`

参数草案：`{"consider_surveillance_months": [6, 12], "requires_mdt": true, "automatic_schedule": false}`

来源：LOCAL-1 · §7.1；ACG-2024-FULL · Key concept41，PDF24/期刊1258。

待审：Q11, Q12, Q22；医学审批：unreviewed；启用：false。

## H05 · 肝实性占位和高危慢性肝病尚未覆盖

器官/类型：liver / medical；生命周期：blocked；资料核查：local_only。

场景：非囊肿/高危背景。

处理草案：不诊断HCC、不从文本自行分LI-RADS；需另立范围和完整原文。

条件：未建立可核对表达式。

来源：LOCAL-1 · §7.1 高危背景条目。

待审：Q02, Q11, Q22；医学审批：unreviewed；启用：false。

## H06 · 撤回焦虑驱动的统一复查时间表

器官/类型：liver / excluded；生命周期：excluded；资料核查：local_only。

场景：无症状单纯囊肿。

处理草案：不把6–12月、连续2–3次等附件选项当指南要求；咨询和个体决定另记。

条件：未建立可核对表达式。

来源：LOCAL-1 · §7.1，L269–273；ACG-LIVER-2024 · 官方摘要 Simple Cyst行。

待审：Q12, Q13, Q22；医学审批：unreviewed；启用：false。

## H07 · 肝占位类型或症状不明先补核

器官/类型：liver / quality；生命周期：draft；资料核查：local_only。

场景：关键事实缺失。

处理草案：缺少单纯性或症状资料时保持未知；不落入无需随访分支。

条件：未建立可核对表达式。

来源：LOCAL-1 · §3和§7.1。

待审：Q11, Q12, Q16, Q22；医学审批：unreviewed；启用：false。

## X01 · 原文证据、单位与未知值

器官/类型：cross_organ / quality；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：不猜单位；保留unknown与明确否定差别；缺失字段转核对，不回填正常。

条件：未建立可核对表达式。

来源：LOCAL-1 · §3、§10；PLAN · 当前用户要求。

待审：Q03, Q15, Q16, Q22；医学审批：unreviewed；启用：false。

## X02 · 跨年仅候选关联

器官/类型：cross_organ / quality；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：同器官位置只形成候选；确认/撤销记录独立保存，比较前确认可比性。

条件：未建立可核对表达式。

来源：LOCAL-1 · §3、§8；PLAN · 当前用户要求。

待审：Q03, Q17, Q22；医学审批：unreviewed；启用：false。

## X03 · 禁止球形假设替代临床体积

器官/类型：cross_organ / quality；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：6→18mm只展示径线+12mm；不向患者发布27倍体积或由单径估算VDT。

条件：未建立可核对表达式。

来源：LOCAL-1 · §8的27倍示例；PLAN · 当前用户要求。

待审：Q03, Q04, Q19, Q22；医学审批：unreviewed；启用：false。

## X04 · 关键词需归属与语境核对

器官/类型：cross_organ / quality；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：不以增强CT/恶性等单词直接分色；保存否定、不确定、病史、建议段和病灶归属。

条件：未建立可核对表达式。

来源：LOCAL-1 · §9；PLAN · 当前用户要求。

待审：Q15, Q16, Q22；医学审批：unreviewed；启用：false。

## X05 · LLM置信度不替代证据

器官/类型：cross_organ / quality；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：0.7无校准依据；模型自报值不代表医学正确率或直接放行资格。

条件：未建立可核对表达式。

来源：LOCAL-1 · §10；PLAN · 当前用户要求。

待审：Q16, Q22；医学审批：unreviewed；启用：false。

## X06 · 颜色、护理SLA和临床复查分开

器官/类型：cross_organ / workflow；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：不把红48小时/两周、黄3–6月推广为所有器官的医疗处方。

条件：未建立可核对表达式。

参数草案：`{"ai_output_reviewer": "nurse", "color_and_sla_approval": "pending"}`

来源：LOCAL-1 · §2、§11；PLAN · 当前用户要求。

待审：Q01, Q13, Q22；医学审批：unreviewed；启用：false。

## X07 · 家属端发布需真实授权

器官/类型：cross_organ / workflow；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：演示角色切换不构成登录；未经范围/到期/撤销校验不真实推送。

条件：未建立可核对表达式。

来源：LOCAL-1 · §2、§11；PLAN · 当前用户要求。

待审：Q14, Q18, Q22；医学审批：unreviewed；启用：false。

## X08 · 审核是追加记录

器官/类型：cross_organ / workflow；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：用户端上传基本资料；所有AI输出均由护士复核。信息核对、关联确认、个体评估和任务发布分别追加记录，不因其中一项通过就自动批准其他项。

条件：未建立可核对表达式。

来源：LOCAL-1 · §1、§11；PLAN · 当前用户要求；TEACHER-RELAY · 回复3。

待审：Q01, Q17, Q22；医学审批：unreviewed；启用：false。

## X09 · 阶段范围与验收指标

器官/类型：cross_organ / workflow；生命周期：draft；资料核查：design_basis。

场景：工程/护理流程草案。

处理草案：正式题面包括肾囊肿，目标高危召回100%、漏报0；有限验证集结果不等于临床永不漏报，AI初稿和护士终核结果分别统计。

条件：未建立可核对表达式。

来源：LOCAL-1 · §11、§13；PLAN · 当前用户要求；OFFICIAL-TASK-08 · 病种和指标。

待审：Q18, Q19, Q22；医学审批：unreviewed；启用：false。

## K01 · 肾囊肿属于正式题面范围；Bosniak候选待补证与接入

器官/类型：kidney / medical；生命周期：blocked；资料核查：clause_verified。

场景：排除范围。

处理草案：纠正前版永久范围外表述。只保存报告已给分类，不从普通囊肿文字重分级；≥1cm限制不采纳为默认门槛。病灶存储/病例及执行尚未接入，禁止声称已覆盖。

条件：未建立可核对表达式。

参数草案：`{"bosniak_2019_corrections": ["约25%以下指强化组织，不是囊性比例", "不设≥1cm统一分类门槛", "出血不应一概排除", "薄光滑I类囊壁可强化", "旧II类3cm限制不直接延续", "III/IV不由系统统一安排手术"], "scope_in_formal_task": true, "clinical_execution_implemented": false}`

来源：LOCAL-1 · §7.2；LOCAL-2 · P116；BOSNIAK-2019 · 原始论文囊性肿块定义；OFFICIAL-TASK-08 · 肝肾囊肿。

待审：Q18, Q20, Q22；医学审批：unreviewed；启用：false。

