# 第一阶段实际验收记录

验证日期：2026-11-23，Windows 本机。

## 已完成

- React / TypeScript / Vite / Tailwind CSS 4 前端，患者/子女/护士视图、首页、报告搜索、原文证据、时间轴、待确认任务、授权说明、护士信息核对。
- SQLAlchemy 10 张业务表，包含所需七模型及 LesionTrack、UserAccount、FamilyAuthorization；Traceable为共享字段混入类，不另建表。SQLite 已有外键、尺寸/器官约束。
- 三年合成样本 2022/2023/2024，尺寸 6/11/18 mm，原文证据、预设关联待审核，所有医学规则未审核。
- REST API 从数据库读取，护士信息核对追加保存，初始化幂等。
- Windows 启停脚本、README、数据库与下一阶段服务契约文档。

## 实测结果

| 检查 | 结果 |
| --- | --- |
| FastAPI `/api/health` | HTTP 200，status=ok，database=connected |
| Vite `/` | HTTP 200 |
| `npm.cmd run build` | TypeScript 和生产打包通过 |
| `python -m pytest -q` | 15 passed；1 条 Starlette 关于 httpx 未来替换的弃用提示，无失败 |
| `npm.cmd run test:e2e` | 4 passed，独立无头 Chrome 浏览器 |
| 实际网络调用 | 浏览器成功接收 `/api/patients/1/reports` 和 `/api/patients/1/timeline` |
| 三年轨迹 | 6 → 11 → 18 mm，较上次 +5 / +7 mm，无医学推断 |
| 护士核对 | 页面提交成功，刷新后可从后端读取核对历史；风险等级仍 null，医学规则仍 unreviewed |
| 手机 390×844 | 无文档横向溢出，菜单/时间轴/报告弹窗通过 |
| API 中断 | 显示错误界面，恢复后“重新连接”可读取数据 |

测试截图位于 outputs/patient-home.png、family-view.png、nurse-view.png、mobile-view.png。截图已作人工视觉检查。原型服务只监听本机回环地址。

## 环境修复与限制

- 原 Python 3.10.0 venv 附带旧 pip，系统代理自动识别导致 TLS 错误。使用系统 pip 26 的 `--python backend/.venv` 和本机既有 HTTP 代理 `http://127.0.0.1:7890` 安装成功，未关闭证书验证。
- pytest 9.2.0 在当前旧 Python 上出现内部 NodeId 错误，固定 pytest 8.3.5 后 15 项测试通过。实际版本完整保存在 requirements.lock.txt。
- 内置浏览器访问 localhost 的控制工具超时，未将其计为通过；之后使用 Playwright + 已安装 Chrome 的隔离会话完成 4 项实际页面测试及截图检查。
- 后台启动脚本曾在工具执行会话中完成就绪检查；该工具会在会话结束时回收子进程。因此本次交付的实际服务使用保留终端会话运行。用户自己的 PowerShell 可使用 Start-Dev.ps1 或 README 双终端命令。
- 没有接入任何模型、真实医学规则、真实患者资料或外部通知，没有开展真实临床准确性验证。

## 下一阶段接口

1. report_parser：OCR/LLM 提取及证据定位，返回待核对的 ParseResult。
2. lesion_matcher：候选匹配与人工确认，记录 matcher_version 与证据。
3. rule_engine：医学规则审批与版本管理后才可启用；不以信息核对代替医学审批。
4. followup_service：引用获批评估与人工审核生成任务，再扩展完成、回传及通知。
5. 登录/RBAC/家属授权真实校验、数据库迁移、正式审计与生产部署。

尚未实现的事项均属于后续阶段，当前页面会明确说明，不伪装成已启用功能。
