# 第一阶段数据与扩展设计

## 数据关系

```mermaid
erDiagram
  Patient ||--o{ Report : has
  Report ||--o{ Finding : contains
  Patient ||--o{ LesionTrack : tracks
  LesionTrack ||--o{ FindingLink : groups
  Finding ||--o| FindingLink : joins
  Finding ||--o{ Assessment : assessed
  Report ||--o{ Review : audited
  UserAccount ||--o{ Review : records
  Patient ||--o{ FamilyAuthorization : grants
  UserAccount ||--o{ FamilyAuthorization : receives
  Patient ||--o{ FollowUpTask : owns
  Assessment o|--o{ FollowUpTask : basis
  Review o|--o{ FollowUpTask : confirms
```

Report 是一次报告，不把年份作为唯一键：同年可有多份报告，每份可有多个 Finding。Finding 是某一时间点的观察，不直接代表一个永久病灶身份。LesionTrack 是纵向轨迹，FindingLink 把单次观察归入轨迹，独立保存来源、证据、匹配方法/版本和审核状态。单次观察最多归入一条轨迹，避免重复归属。后续关联写入须事务内校验同患者、同部位与时间点；当前无关联写 API，时间轴查询也排除跨患者污染。

Assessment 独立保存规则版本、规则审核状态、证据、结论摘要；第一阶段 `risk_level=null`、`rule_review_status=unreviewed`，未执行判定。未来可追加多个版本评估。Review 是追加式历史，关联报告、可选病灶和审核人；目前只实现报告信息核对，不能改变 Assessment 或 FindingLink 的审核状态。

FollowUpTask 允许关联 Assessment 和 Review，以便未来任务可追溯到依据和批准记录；当前一条合成流程占位任务不带医学依据、不带复查日期，不能视为正式随访安排。

## 可追溯字段

Report、Finding、FindingLink、LesionTrack、Assessment、Review、FollowUpTask 均有 `source_text`、`evidence`、`review_status`、`created_at`。报告有 `parser_version`，关联有 `matcher_version`，评估、核对和任务有 `rule_version`。合成证据包含原文引文、样本来源及人工预置标志，不伪造 OCR 置信度或影像定位。

SQLite 已启用外键，病灶尺寸必须大于零，器官限制为 lung/liver/breast/thyroid。版本升级后引入迁移及枚举状态约束，复杂跨表一致性需服务层事务与测试保护。

## 第一阶段状态边界

- 报告：`pending → information_checked / needs_correction`；后续核对可以追加新记录，历史保留。
- 病灶/关联：保持 `pending`，即使报告信息已核对也不自动批准。
- 规则与评估：`unreviewed`，没有临床风险等级。
- 随访：`awaiting_review`，`due_date=null`。
- 家属授权：`demo_only`，无实际授权行为。

UserAccount 仅设计 patient/family/nurse 三个角色。FamilyAuthorization 保存授权对象、范围、发起/到期/撤销时间，但本阶段无鉴权执行。禁止把角色按钮当安全边界。真实登录接入时，身份须从服务器验证的会话获取，禁止相信前端 role 或 reviewer_id。

## 下一阶段服务契约

| 模块 | 入口 | 预期输出与门槛 |
| --- | --- | --- |
| report_parser | `parse_report(source_text)` | ParseResult / ExtractedFinding，器官、位置、尺寸、source_text、evidence、parser_version，状态 pending |
| lesion_matcher | `suggest_links(patient_id, finding_ids)` | MatchCandidate 列表，finding_id/track_id/evidence/matcher_version，候选须人工确认 |
| rule_engine | `assess_finding(finding_id, rule_version)` | AssessmentDraft；只有经医学审核且适用的版本可执行，当前入口始终拒绝执行 |
| followup_service | `create_followup(FollowUpDraft)` | 正式任务 ID，必须引用获批评估和人工审核记录；未审核不可生成医学日期 |

这些是 Python 接口占位，不是已经上线的 HTTP 业务功能。当前均抛出 NotImplementedError。建议下一阶段增设报告接收/解析 job API、提取校正 API、候选关联确认 API、规则审批 API、随访发布 API，先确认权限、输入校验与失败状态，再实现。

2026-11-24新增离线规则审核包及 `rule_catalog` 校验工具，不改变上述临床入口的未启用状态。具体字段缺口、资料冲突、三值条件、规则审批与个体评估的分层见 [规则字段与接口契约](rules/integration-contract.md)。`Review` 仍只是报告信息核对，不能被复用为医学规则审批表。

## 2026-11-25人工流程扩展

新增 `manual_workflow.py`，负责仅合成数据的人工录入、保守文字候选和人工确认。它不调用四个未启用的AI/医学入口。

- 录入同时写入Report、多个Finding及一条manual_entered审计，原文保留，证据引文必须逐字存在且包含对应的明确mm尺寸；不会新建医学Assessment或FollowUpTask。
- 候选要求同患者、器官、规范化位置、观察类型和模态一致，新报告日期严格晚于轨迹最新日期。它只是工程筛选，不输出临床相似概率或病灶性质。
- 确认前要求报告information_checked，事务内重新计算候选；禁止跨患者、重复观察和同报告多个观察进入同轨迹。FindingLink使用association_confirmed，Review单独记录association_information_only，不改变报告医学状态或规则审批。
- 原有合成预设关联继续pending；时间轴逐点标明预设与人工信息确认，均非医学诊断。
- GET规则目录只读返回63条草案、来源和问题，页面仅提供筛选与查看。所有规则仍unreviewed、enabled=false，不提供审批/启用API。

新功能没有改动既有表结构，仍为10张业务表。真实身份、规则审批、个体医学评估、新轨迹创建/撤销及正式随访发布继续留待后续阶段。

## 隐私与运行边界

运行时仅本机 React → Vite 代理 → FastAPI → SQLite。无第三方模型、分析服务、字体、图像依赖。分享聊天只用于理解背景，没有把其中的人物背景写入患者档案。真实数据接入、跨网传输与临床建议均不在本次范围。
