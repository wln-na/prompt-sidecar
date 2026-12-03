# Prompt Sidecar 项目指令

本文件约束整个仓库。更深层目录的 `AGENTS.md` 优先约束所在模块。
开始工作前读取 `~/.agents/AGENTS.md`；该文件不存在时，以本文件、README 和实际源码为依据。

## 开始工作

- 先确认当前 checkout、分支和 `git status --short`，保留已有改动。
- 先读 [README.md](README.md) 的相关章节，再读目标模块及其测试。
- README 说明项目用途、目录、配置和操作；本文件只补充工作约束。
- 项目行为以当前源码为准。发现文档过时，在任务范围内修正，并说明验证边界。

## 源码入口

项目使用 Python 后端和原生 JavaScript 前端。运行要求和依赖见 README 的「启动」与「测试」。
前端没有 npm 构建步骤，后端直接提供 `frontend/` 的静态文件。

| 修改内容 | 优先阅读 |
| --- | --- |
| HTTP API、静态资源、本地访问策略 | `backend/server.py`、`backend/http_transport.py`、`backend/settings_routes.py` |
| 模型配置、凭据与调用 | `backend/model_service.py` |
| 模型代理超时、504 与流式响应 | `backend/model_service.py`、`tests/test_model_service.py` |
| 平台桥接、配置校验与网络重试 | `backend/bridges/`、`backend/bridge_config.py`、`backend/bridge_transport.py` |
| 项目关联、规则发现、文件引用 | `backend/project_space.py` |
| 项目及全局记忆检索 | `backend/memory_context.py` |
| 会话能力与技能目录 | `backend/context_runtime.py`、`backend/skill_catalog.py` |
| 技能推荐 | `backend/skill_matching.py` |
| 草稿五类信息分析与校验 | `backend/draft_analysis.py` |
| 模式模板、用户提示词配置 | `backend/prompt_templates.py`、`backend/prompt_profiles.py` |
| 轮次解析、下一步分析与投递 | `backend/codex_turns.py`、`backend/dsh_turns.py`、`backend/turn_continuation.py` |
| 页面交互与样式 | `frontend/app.js`、`frontend/index.html`、`frontend/styles.css`、`frontend/theme.js` |
| 前端会话、设置、计划模型 | `frontend/modules/` |
| 宿主集成 | `dsh-plugin/`、`claude-plugin/`、`workbuddy-extension/` |
| 启动、安装、打包与检查 | `scripts/`、`.github/workflows/` |

后端测试在 `tests/test_*.py`，前端和脚本测试在 `tests/test_*.js`。WorkBuddy 扩展还有
`workbuddy-extension/prompt-sidecar-workbuddy/test/`。目录和代码风格见 README 的
「项目目录」与「架构与代码约定」。

不要只为整理文件拆分 `server.py` 或 `app.js`。确需拆分时，同时核对共享状态和测试加载方式。

## 产品边界

- 润色、上下文读取和下一步分析不得向目标会话写入消息。发送必须由用户明确触发。
- 目标由桥接来源和会话 ID 共同确定。读取或发送失败时，不得改投最新会话。
- 关联项目决定参考资料；目标会话的 worktree 决定规则发现范围和发送去向。
- Sidecar 的润色模型与目标 Agent 的执行模型分别管理，不能用其中一个推断另一个。
- UI 按桥接声明的 capabilities 显示操作。未知能力保持未知，不按平台名猜测。
- 区分已发现规则、已加载规则、缓存和实际执行证据。本地测试通过不等于真实宿主已验证。

上下文异常时，先核对选中会话、接口返回的工作目录和项目根目录。记忆检索没有结果，不等于
记忆文件不存在；会话读取失败，也不能说明项目没有记忆。

## 模型调用排障

- `Model proxy returned HTTP 504` 时，先区分 Sidecar 到本地代理、代理到上游两段。
  用最小提示和完整提示对照 HTTP 状态、耗时和 usage，不要先归因于会话绑定或桥接。
- 当前 `call_model()` 默认使用 `stream: true` 请求 `/responses`，后端解析 SSE 并在完成或
  错误事件后返回最终文本；`stream=false` 仍保留非流式兼容路径。排查时不要只根据前端是否
  实时显示推断流式状态。
- 修改模型调用时保留非流式兼容路径。源码、测试、文档和日志中不要写入真实凭据、个人用户名
  或本机 Provider 配置。

## 本地资料与隐私

`docs/` 和 `memory/` 是 Git 忽略的本机资料，新克隆不保证存在。公开说明写进 README 或对应
源码目录，不能只放在这些目录里。

- 需要项目历史时，先读 `memory/MEMORY.md`，再按索引读取相关 notes、topics 和 refs。
- 跨项目记忆从 `~/.agents/memory/MEMORY.md` 进入，不遍历整套记忆或完整会话记录。
- 写入记忆前先读 `~/.agents/memory/notes/memory-storage-workflow.md`，搜索已有记忆去重。
  项目记忆保存在本项目的 `memory/` 下。
- 历史记忆只作线索。涉及当前状态时，重新核对源码或运行证据。
- `memory/`、本地方案、会话内容、日志、凭据和签名材料不得进入公开仓库或发布包。
- 公开配置只改 `config/sidecar.config.example.json`。本机配置
  `config/sidecar.config.json` 保持私有，不要复制真实值到示例、测试或文档。
- 保留本机同源访问、路径边界、符号链接和读取大小限制，不要为了方便调试放宽限制。

Sidecar 只通过本地服务器提供 `frontend/`，不维护公网页面或浏览器侧边栏发布物。
WorkBuddy 扩展仍使用自己的打包脚本和受控发布目录。Git 忽略、文件跟踪状态和发布包内容
分别检查，不能只看 `.gitignore` 判断是否泄露。

## 验证命令

以下命令在项目根目录执行：

```bash
bash scripts/check.sh
PYTHON_BIN=.venv/bin/python bash scripts/check.sh
```

完整检查需要 Python、Node.js 和 `gitleaks`。Python 压缩依赖按 `requirements/test.txt`
安装，环境准备见 README 的「测试」。检查内容由 `scripts/lib/check-suite.sh` 定义，
不另外维护清单。

开发中可以只跑相关测试：

```bash
node scripts/with-temp.mjs -- python3 -m unittest discover -s tests -p 'test_path_config.py' -v
node scripts/with-temp.mjs -- node tests/test_standalone.js
```

新功能必须包含测试。修复缺陷时，在能复现问题的层级补充回归测试。
交付前运行项目检查。失败时区分本次问题和已有问题，并报告未验证项。
涉及真实宿主、模型调用或发送的验证，要单独说明范围，不能把 mock 测试当作实测。

临时文件通过 `scripts/with-temp.mjs` 使用独立工作区。目录覆盖和清理规则见 README 的
「临时工作区与清理」。不得批量清空用户配置、记忆、宿主参考资料或发布材料。

## 交付

说明实际改动、执行过的验证和剩余限制。未获授权，不提交、推送、发布或重启常驻服务。
需要提交时使用 Conventional Commits，提交说明写清修改原因，并只包含本次任务的改动。
