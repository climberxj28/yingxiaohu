# 影小护 · AI 医疗随访 Web 原型

第一阶段已实现：React 三角色演示页面、FastAPI REST API、SQLAlchemy / SQLite 数据层、三年合成样本、原文证据与信息核对记录。

2026-11-25继续扩展：护士端规则资料库、合成文字报告人工录入、保守跨年候选与人工确认。

**所有患者、机构与报告均为“合成演示数据”。角色切换不是安全登录。全部医学规则未审核且未执行，不生成风险等级、诊断或复查间隔。不处理原始医学影像，不代替医生。**

## Windows 11 快速运行

有仓库权限的组员先克隆并进入项目根目录：

```powershell
git clone https://github.com/climberxj28/yingxiaohu.git
Set-Location yingxiaohu
```

这是私有仓库，需先由仓库所有者添加协作者。仓库不包含本地数据库、依赖、密钥或真实患者资料；按下面步骤安装依赖并生成合成演示库。

需要 Python 3.10+ 和 Node.js 20.19+ 或 22.12+（本机验证环境：Python 3.10.0、Node 24.19.0）。在项目根目录打开 PowerShell。

首次安装：

```powershell
python -m venv backend/.venv
python -m pip --python backend/.venv install -r backend/requirements.txt
Set-Location frontend
npm.cmd ci --no-audit --no-fund
Set-Location ..
```

若系统 pip 不支持 `--python`，使用：

```powershell
.\backend\.venv\Scripts\python.exe -m pip install --upgrade pip
.\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
```

当前机器的旧 Python + 系统代理安装曾报 `check_hostname requires server_hostname` / `SSLEOFError`。本机实际修复命令如下（7890 是此机器已有代理端口，其他机器按实际配置填写；不需要关闭证书验证）：

```powershell
python -m pip --python backend/.venv install -r backend/requirements.txt --proxy http://127.0.0.1:7890
```

### 两个终端启动（推荐）

终端 1，在项目根目录：

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m app.seed
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

终端 2，在项目根目录：

```powershell
Set-Location frontend
npm.cmd run dev
```

- 页面：http://127.0.0.1:5173
- 健康检查：http://127.0.0.1:8000/api/health
- 交互 API 文档：http://127.0.0.1:8000/docs
- 两个终端均可按 `Ctrl+C` 停止。

也可以在项目根目录运行 `.\Start-Dev.ps1`，后台启动两个服务并将日志保存到 `work/`。停止使用 `.\Stop-Dev.ps1`。若本机策略禁止脚本，可对本次进程运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-Dev.ps1`，或使用上面的两个终端命令。

后端首次启动自动建表、幂等初始化样本。重复启动或重复执行 `python -m app.seed` 不会删除或覆盖记录。数据库固定在 `backend/data/yingxiaohu.db`，与 shell 当前目录无关。

## 页面与演示路径

1. 首页默认患者端，概览卡、肺部时间轴与报告均调用真实后端 API。
2. 点击“检查报告”，按年份/编号搜索，点击报告查看原文、字段、证据和核对历史。
3. 时间轴显示 2022 年 6 mm、2023 年 11 mm、2024 年 18 mm，只计算 +5 mm、+7 mm。关联是合成样本预设，未运行匹配算法，未认定为临床同一病灶。
4. 切到“子女端”，查看授权结构说明与未生成医学结论的风险卡片。授权状态为 `demo_only`，未实施访问控制。
5. 切到“护士端”→“报告审核”→点击报告，填写至少 5 字说明并保存“信息已核对”或“需要修正”。记录持久化到 SQLite，历史追加保留；此操作不批准医学规则、病灶关联或随访计划。
6. “复查待办”展示数据库占位任务，状态为等待人工确认，日期为空。没有实际复查安排或通知。
7. 肝、乳腺、甲状腺部位可筛选为空状态；没有编造其他部位的病例。
8. 护士端“规则资料库”从API读取63条规则与工程条目，可按器官、状态、关键词查看条件、来源和待审问题；没有批准或启用操作。
9. 护士端“报告录入”可填入合成示例，或读取UTF-8 TXT/MD、粘贴原文，人工填写病灶及逐字引文。此过程没有OCR/LLM，保存后待信息核对，不自动进入轨迹。
10. 完成新报告信息核对后，在“关联核对”查看同患者、器官/位置/类型/模态一致且日期更晚的候选，核对后人工确认。确认只追加信息关联及审计，不批准医学结论。

录入示例位于 `sample_data/manual_report_demo.json`。单位不明、原文没有对应mm尺寸或缺少逐字引文时，先人工补核，接口会拒绝猜测性录入。当前不支持历史回填、同日追加、新轨迹创建或撤销关联。

## 项目结构

```text
frontend/
  src/                    React + TypeScript、API 客户端、响应式样式
  public/                 本地 SVG 图标（无外部字体或图片依赖）
  package.json            Vite + Tailwind CSS 4
  package-lock.json       锁定依赖
backend/
  app/
    database.py           引擎、事务会话、SQLite 外键
    models.py             10 个基础业务模型及约束
    schemas.py            API 响应与核对输入校验
    main.py               路由、启动建表、CORS
    seed.py               幂等合成数据初始化
    services/             四个AI/医学模块占位、规则校验、人工录入与关联服务
  rules/                  JSON规则审核包与Schema（全部未审核、禁用）
  scripts/                导出规则卡片、来源和老师审核材料
  tests/                  隔离临时数据库测试
  requirements.txt
  requirements.lock.txt   实际验证环境锁定版本
  data/                   运行时 SQLite（自动生成，不提交）
docs/
  architecture.md         数据关系、状态边界与后续接口
  verification.md         实际测试记录与验收范围
  rules/                  规则逐条卡片、来源、冲突、审核表与接口契约
  next-stage/             老师首轮7题、并行安排与本轮验证
sample_data/
  patient_demo.json        明确标识的三年合成报告
  manual_report_demo.json  合成报告人工录入API示例
  rule_boundary_case.json 离线规则条件核对样本
Start-Dev.ps1             本地后台启动
Stop-Dev.ps1              停止此项目启动的服务
```

## API

| 方法 | 路径 | 内容 |
| --- | --- | --- |
| GET | `/api/health` | 执行数据库查询，返回连接、阶段和未审核规则状态 |
| GET | `/api/patients` | 数据库患者列表 |
| GET | `/api/patients/{id}/reports` | 报告、病灶、评估占位与核对历史 |
| GET | `/api/patients/{id}/timeline` | 按轨迹分组、日期排序的观察记录和尺寸差值 |
| GET | `/api/patients/{id}/tasks` | 随访占位任务 |
| GET | `/api/patients/{id}/authorizations` | 家属授权结构及未启用鉴权说明 |
| GET | `/api/review-queue` | 待核对/待修正的报告 |
| POST | `/api/reports/{id}/reviews` | 追加合成报告的信息核对记录 |
| GET | `/api/rules/review-catalog` | 只读草案、来源与待审问题；不提供启用或批准 |
| POST | `/api/patients/{id}/reports` | 录入仅合成的原文、多病灶人工字段和证据 |
| GET | `/api/patients/{id}/association-candidates` | 查询未关联观察的保守文字候选 |
| POST | `/api/findings/{id}/associations` | 信息核对后人工确认候选，事务内防止重复/跨患者关联 |

核对请求：`{"action":"information_checked","note":"已核对合成报告尺寸与原文。"}`。只允许 `information_checked` / `needs_correction`，拒绝“医学批准”等动作。输入长度 5–1000，拒绝多余字段；非合成患者记录禁止写入此演示接口。

开发服务器将 `/api` 代理到 `127.0.0.1:8000`。如需单独配置后端地址，可在 `frontend/.env.local` 写 `VITE_API_BASE_URL=http://127.0.0.1:8000` 后重启前端。CORS 只允许文档中本机开发/预览地址。

可选环境变量：`YXH_DATABASE_URL` 更换数据库，`YXH_SEED_DEMO=0` 禁用自动填充。数据库配置变化后须重启后端。当前使用 `create_all` 初始化，尚未引入 Alembic 迁移；后续模型升级应先建立迁移，不能依赖 `create_all` 修改已有表。

## 验证命令

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m pytest -q
Set-Location ../frontend
npm.cmd run build
```

后端测试不使用运行中的演示数据库。覆盖健康检查、数据来源、三年排序/差值、证据、404、输入校验、核对持久化及历史、初始化幂等、多病灶与外键、服务占位不可执行等。已通过 15 项测试。

前端另有 4 项 Playwright 端到端测试，使用系统已安装的 Chrome 独立临时会话（不访问个人资料），请先运行后端，再在 frontend 执行：

```powershell
npm.cmd run test:e2e
```

没有安装 Google Chrome 的机器，可安装 Chrome，或调整 `playwright.config.ts` 的浏览器配置。端到端测试会向**运行中的合成演示库**追加一条“待修正”的信息核对记录，并把截图保存到项目根目录 `outputs/`。不建议在非演示数据环境运行。详细结果见 `docs/verification.md`。

构建后如需本机预览，在 frontend 运行 `npm.cmd run preview`，地址为 `http://127.0.0.1:4173`，后端仍需单独运行。这里不是云端部署方案。

## 尚未实现与下一阶段

- 真实登录、RBAC、家属授权校验/撤销、生产审计与数据保护。
- PDF/图片上传、OCR/LLM、自动结构化提取、已有报告字段修正；当前仅支持合成文本人工录入。
- 近似候选匹配、旧年份回填、新轨迹创建、关联撤销；当前只支持严格文字条件的晚日期追加候选与人工确认。
- 医学规则执行与真实审批；已修订离线审核包 `0.2.0-review.20261126`，全部禁用，患者评估仍保留 `draft-unreviewed-v0` 且风险等级为空。
- 经人工确认的随访任务生成、任务完成/复查回传、通知。
- Alembic 迁移、分页、真实业务数据验证、生产部署。

四个模块 `report_parser`、`lesion_matcher`、`rule_engine`、`followup_service` 已提供类型化输入/输出占位，调用明确抛出 `NotImplementedError`，不会伪造 AI 或医学结果。见 `docs/architecture.md`。

实际人工录入与文字候选功能由独立 `manual_workflow.py` 实现，不冒充上述AI/医学模块已上线。[首轮老师确认单](docs/next-stage/teacher-first-review.md)归并为7题，优先确认首期范围、所选规范原页和医学审核责任人。

## 规则资料整理（2026-11-24）

新增 `backend/rules/medical_rules.v0.1.json`、JSON Schema、离线审核工具与规则测试。63条条目覆盖四器官候选规则、来源、冲突、撤回项和工程流程；22项问题等待老师/团队确认。资料核查与医学审批分开，未把规则接入患者评估、随访日期或通知。详见 [规则审核包说明](docs/rules/README.md)、[老师审核清单](docs/rules/teacher-review.md) 和 [字段/接口契约](docs/rules/integration-contract.md)。

在 backend 中执行 `.\.venv\Scripts\python.exe -m app.services.rule_catalog` 可校验规则包；追加 `--case ..\sample_data\rule_boundary_case.json` 仅核对额外人工构造的合成条件。它不会写数据库或输出医学建议。完整测试记录见 `docs/rules/verification.md`。

项目默认仅绑定 `127.0.0.1`，不接入模型 API、不加载外部统计脚本、不上传资料。当前无需 API Key、服务器或 GPU。请仅用合成数据完成第一阶段演示。

技术参考：[Vite 官方文档](https://vite.dev/guide/)、[FastAPI 数据库文档](https://fastapi.tiangolo.com/tutorial/sql-databases/)、[Tailwind Vite 插件文档](https://tailwindcss.com/docs/installation/using-vite)。

## 2026-11-26规则修订收尾

现行规则草案已更新v0.2，保留旧版。已修正争议和记录老师回复，全部医学规则仍未审核、禁用。详见[收尾对照表](docs/rules/revision-closeout-20261126.md)。本轮后端120项通过（1项既有依赖弃用警告），前端类型检查/构建通过；没有重跑浏览器端到端，也没有做临床准确性验证。

## 2026-11-28 本地随访闭环

新增规则条件候选、护士个体计划复核发布、患者预约与检查登记、报告回传、护士结果核对、退回补充、结束本轮及下一轮任务。提供本地站内提醒、逾期跟进和完整办理事件；规则仍为未审核、未启用，不把候选风险直接发布给患者。

操作路径、数据库兼容、API、提醒边界和本机预览启动方式见 [随访闭环说明](docs/followup-closed-loop.md)。
