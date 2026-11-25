# 规则数据与下一阶段接口契约

本文件描述将来如何接入。本轮只有本地校验与合成条件核对，没有生产医学规则执行API或审批API。

## 包结构和审核状态

`medical_rules.v0.1.json` 包含 `sources`、`review_questions`、`rules`，每条规则有稳定ID、`rule_version`、场景、三值条件树、草案参数、来源定位和待审问题ID。JSON Schema由Pydantic模型生成，测试检查是否漂移。

三个维度分开记录：

| 维度 | 本轮取值 | 含义 |
| --- | --- | --- |
| 资料查证 | clause_verified / partial / local_only / design_basis | 条款核实程度；不代表医学审批 |
| 草案生命周期 | draft / blocked / excluded | 可供离线核对 / 待原文等阻塞 / 不纳入或撤回 |
| 医学审批 | unreviewed，approval=null | 所有条目尚未获有效医学批准 |

`enabled=false`、`patient_publication=forbidden`、包级 `clinical_execution_enabled=false` 是本版固定约束，校验器拒绝启用或伪造审批字段。新建真实审批流程前不能通过手改JSON启用。本地校验器不提供签名或身份认证，也不充当将来的临床发布门禁。

## 抽取与事实输入

一个输入针对一个时间点病灶及其经确认的比较背景。`SyntheticCase` 只接受 `dataset=synthetic`，事实用带命名空间的键；每个可参与条件的字段都需对应 `evidence`。它是审核工具的测试输入，不是上传API。

```json
{
  "dataset": "synthetic",
  "facts": {"organ": "lung", "measurement.unit": "mm"},
  "evidence": {
    "measurement.unit": {
      "source_id": "SYNTHETIC-EXAMPLE",
      "locator": "人工构造测量段",
      "source_text": "合成示例：直径6mm",
      "verification_status": "information_checked"
    }
  }
}
```

真实提取记录建议补足下表。缺失应为 `null/unknown`，不得默认阴性、无病史或无症状。原始报告分类和尺寸都保留，标准化值另存，不覆盖原文。

| 字段组 | 需要保存的数据 | 使用条件 |
| --- | --- | --- |
| 标识 | patient_id、report_id、finding_id、report_code、exam_date、页码/段落 | 日期不是主键；同日可多份报告 |
| 场景 | discovery、screen_round、selected_guideline、modality、年龄、已知癌症史、免疫抑制 | 场景与人群经核对；未知不能进偶发分支 |
| 原始测量 | raw_text、各轴raw_value/raw_unit、位置、测量对象和方法 | 单位明示才换算；OCR小数/单位不清先核对 |
| 标准化测量 | max_mm、mean_mm、mean_mm_rounded、solid_component_mm(_rounded)、实测体积、CTR | 不相互替代；尺寸正值，CTR在0–1；取整需保留方法与核对证据 |
| 2026共识直径 | consensus_diameter_mm、consensus_measurement_basis_confirmed | 原文没有在本包核清平均/最大口径，不自动映射max_mm；需老师定义并确认 |
| 形态/复杂性 | density、complexity、features及肯定/否定/不确定 | 肺密度与囊肿复杂性不是同一枚举；不从“囊性”推良性 |
| 分类 | system、version、category、raw_text、from_report_confirmed、modality | 只记录报告已有分类；版本不详保持未知；不同TI-RADS不可混用 |
| 比较 | same_lesion_confirmed、measurements_comparable、前后finding_id/日期/测量对象 | 关联候选未确认不得按同一病灶触发医学增长规则 |
| 时间窗口 | within_12_calendar_months、连续稳定证据 | 12个月按日历月及确认的日期计算，不直接当365天；稳定五年需完整连续随访证据，不能只算首尾日期 |
| 增长 | mean_diameter_delta_mm、solid_component_delta_mm、各轴相对/绝对差、实测体积变化 | 分清整病灶/实性部分、>与≥及指南版本；不从单径估算临床体积/VDT |
| 新结节 | new_solid_nodule_confirmed、独立新Finding及其报告证据 | 与原GGO内新出现实性成分区分，不能合并为原病灶增长 |
| 背景 | 症状状态、低风险背景是否由医生确认、活检与治疗阶段 | 不能用报告未提及替代症状阴性；不能仅用尺寸自行确认低风险 |
| 主动监测路径 | active_surveillance_ggo_confirmed_by_clinician及入组依据/时间 | 进展核对依据已确认的监测路径；不能要求进展后的当前尺寸仍≤20mm/CTR仍≤0.25，否则可能漏掉已越界变化 |
| 字段证据 | source_id、locator、source_text、verification_status、抽取/校正人和版本 | 本轮仅校验证据结构及核对状态，不验证审核者真实身份 |

现有 `Finding.size_mm` 只是原报告演示尺寸，不能自动填入平均径、各轴、实性部分或共识测量值。三年6/11/18mm样本没有完整规则上下文，本轮不为其补造危险因素、影像分类、临床风险或正式复查时间。

`rule_boundary_case.json` 的年龄、场景、病史阴性和平均径口径均是**额外人工构造的测试设定**，不是从该三年报告提取的真实事实。请勿合并成患者病史。

## 条件求值

条件树只支持 `all/any` 与 `eq/in/lt/lte/gt/gte`，不用eval或表达式字符串。字段/证据缺失、null或类型不兼容返回未知。所有条件中有明确不适用项时可判该分支不匹配；不匹配和未知都不等于临床低风险。比较禁止把布尔值当数字或将字符串“6”强转为数字，数值边界使用Decimal比较。非法大小、NaN和Infinity被拒绝。

Fleischner使用需核对过取整规则的平均径字段，工具不会擅自从最大径取整或反算。不同指南需要各自审批后的测量适配器。全局值域/单位转换、时间窗计算、否定识别及真实权限不由这个简单核对器解决。

## 状态流和后续接口

```mermaid
flowchart LR
  A[报告接收] --> B[report_parser 字段与证据]
  B --> C[护士信息核对]
  C --> D[lesion_matcher 候选关联]
  D --> E[人工关联确认]
  E --> F[经审批版本及适用性检查]
  F --> G[rule_engine 评估草案]
  G --> H[有权限的人工医学审核]
  H --> I[followup_service 任务草案]
  I --> J[人工发布及家属授权校验]
  J --> K[复查回传与闭环]
```

| 模块/接口占位 | 下一阶段所需输入 | 输出和门槛 |
| --- | --- | --- |
| report_parser | 报告ID、原文、页段、parser_version | 多病灶提取结果和字段证据；禁止补造未知值 |
| lesion_matcher | 患者ID、观察ID、位置/侧别/类型/证据 | 候选配对、差异与不确定性；不能自动合并轨迹 |
| guideline_selector（新占位设计） | 人群、发现方式、模态、选定规范及版本 | 适用/不适用/未知；不按最高等级拼接不同指南 |
| rule_engine | 经核对的事实、已确认关联、获批规则包版本及哈希 | 可追溯Assessment草案，含命中条件和缺失项；本轮仍NotImplemented |
| rule_review（新占位设计） | 规则ID、原文页码、决定、审核人身份、版本哈希 | 追加审批/拒绝/撤回记录；护士信息核对无权代替医学批准 |
| assessment_review（新占位设计） | 评估ID、个体上下文、医学审核决定 | 个体评估签署；不能因规则获批而跳过 |
| followup_service | 获批个体评估、医生建议、时间锚点、人工确认 | 正式任务与依据；护理SLA和临床复查日期分别保存 |
| family_delivery（新占位设计） | 真实身份、有效授权范围、已发布任务 | 最小必要通知及审计；角色按钮不构成鉴权 |

以上新增接口只作契约设计，未伪称已上线HTTP端点。当前数据库升级前需先引入迁移；将来审批表宜独立于Report Review，追加保存审批ID、身份、版本哈希、适用范围、决定、理由、原文定位、时间及撤回关联。Assessment再引用审批版本和事实快照，FollowUpTask引用获批个体评估与发布记录。

## 发布前验收

每条纳入医学规则至少有教师标注的适用/排除、阈值两侧/恰好边界、缺失/单位错误、否定/不确定、多病灶错配、不同模态和版本案例。软件边界测试与独立医学金标准验证分别记录。统计按报告/病灶明确分母，另报人工转介率，不能把全部转人工算作100%识别。
