# 规则审核包工程验证

日期：2026-11-24。规则版本：`0.1.0-review.20261124`。

## 实际执行结果

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| 后端全量pytest | **75 passed，1 warning，2.88s** | 原有API 15项 + 新增规则60项；Python 3.10.0 / pytest 8.3.5 |
| 规则包加载和交叉引用 | 通过 | 63条、16来源、22待审问题；38 draft / 20 blocked / 5 excluded；enabled=0 |
| 合成条件CLI联调 | 通过 | 人工构造6mm、低危、单发偶发等完整背景仅匹配草案L03；publishable=false |
| JSON Schema一致性 | 通过 | 规则包与合成输入Schema由当前模型生成，测试检查未漂移 |
| 审核材料导出 | 通过 | 从同一JSON生成规则索引、卡片、来源、22项Markdown/CSV审核表 |

首次在受限沙箱中运行原有API测试，卡在本机TestClient连接，已中断；经允许在沙箱外运行后端全量测试成功。不能把那次挂起说成通过。警告来自已有Starlette/httpx测试客户端的弃用提示，不是本次规则判定失败；本轮没有为此更换底层依赖。

## 有代表性的覆盖

- 草案启用标志、伪造医学审批、版本不一致、重复ID、来源/审核问题断链均拒绝。
- 偶发肺规则的35岁边界、筛查/偶发隔离、已知原发癌/免疫抑制排除、多发与模态/单位不匹配。
- 实性5/6/8/9mm分支，Lung-RADS 2022严格>1.5mm与12个月窗口。
- 2026共识20mm、CTR 0.25、实性部分增长2mm边界；低风险背景需医生已确认。
- 五年稳定分支的纯GGO 10mm、部分实性8mm边界；不自动停止任务。
- 新发实性结节与原病灶内新出现实性成分明确区分。
- 主动监测期间进展核对不再要求当前尺寸仍位于最初低风险范围，避免越界后被错误排除。
- 甲状腺20/15/10mm候选表达式边界只作表达核对，因待核原文不会进入候选结果或发布。
- 单位/病史/风险证据缺失返回未知；字符串/布尔不当数字；非法大小、NaN/Infinity拒绝。
- 乳腺增长不覆盖原BI-RADS 3；肝囊肿需明确单纯性与已确认无症状。
- 输入只允许合成数据；临床assess_finding仍NotImplemented；不输出诊断、risk_level、due_date、患者建议。

## 重现命令

从项目根目录运行：

```powershell
Push-Location backend
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m app.services.rule_catalog
.\.venv\Scripts\python.exe -m app.services.rule_catalog --case ..\sample_data\rule_boundary_case.json
.\.venv\Scripts\python.exe scripts\export_rule_review.py --output ..\work\fresh-rule-export
Pop-Location
```

导出脚本默认拒绝覆盖已有文件；需要重新导出时选新目录，勿覆盖老师已填写的审核表。Windows终端如显示编码异常，可先执行 `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`。

本轮未修改前端，也未重新声称执行前端构建/浏览器测试；原阶段一验证记录仍见上级verification文档。本轮未向运行数据库写规则评估或随访日期。软件测试不是独立医学金标准测试，未测临床召回率或安全性，也未完成老师签署。
