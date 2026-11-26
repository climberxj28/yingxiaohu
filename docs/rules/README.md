# 影小护规则审核包 v0.2

2026-11-26，版本0.2.0-review.20261126。63条规则与工程条目、24个来源；40条草案、21条阻塞、2条排除。全部医学审批仍unreviewed、全部禁用。

请先看[本轮收尾对照表](revision-closeout-20261126.md)：列出修正、老师回复落实、剩余临床问题与开发侧资料缺口。资料查证和工作流确认均不冒充医学批准。

- medical_rules.v0.1.json：当前数据源，文件名兼容旧入口，内部版本已更新；旧JSON在backend/rules/archive。
- rule-index.md / rule-cards.md：现行条目、条件、参数和来源。
- teacher-review.md / teacher-review.csv：22项历史追踪台账，已区分已查证、部分解决和流程确认；不再全部列为待老师确认。
- sources.md：原刊、原论文转载、检索缓存、用户转述分别标记及其限制。
- research-20261126-*.md：甲状腺、肺部、乳腺与腹部的证据记录。

在backend运行 `.\.venv\Scripts\python.exe -m app.services.rule_catalog` 可校验本包。追加 `--case ..\sample_data\rule_boundary_case.json` 仅供合成条件核对，不写数据库或发布建议。

老师已回复：资料客户端上传、所有AI内容由护士复核、由护士按临床决定结束随访、径线增长两个条件AND。其他未明确边界保留未知。

肾囊肿属于正式题面，已纠正永久范围外定性；数据库、样本和完整执行仍未接入。临床引擎、正式任务和真实鉴权本轮不启用。后端重启后再刷新规则资料库。
