# Prompt Sidecar

独立于主会话的提示词润色面板。通过通用 Bridge Registry 接入多个 agent
框架，当前兼容 Codex 和 DeepSeek Harness（DSH）。

## 功能

- 从显式绑定会话读取最近若干轮用户和助手消息
- Codex 可自动读取模型目录，一键创建并绑定新会话
- 去掉 Skill、system-reminder 和任务导演注入块
- 单独调用本地 OpenAI-compatible 模型代理
- 支持快速、结构化、Agent、系统提示词、审查五种模式
- 支持恢复原文和复制结果
- 润色过程不写入主会话；用户确认后可通过支持发送的桥接投递结果

新建会话入口位于「选择会话」弹框的项目行，在项目配置图标右侧。点击带加号的会话图标，
选择模型后创建 Codex 会话；新会话使用该项目目录，创建成功后自动绑定。

### 分析下一步

绑定支持轮次分析的会话后，点击「分析下一步」。Sidecar 结合最近完成的轮次和已保存的待办，
先判断这一轮是消费已有事项、在同一任务内补充计划、等待阶段闸门还是收束目标，再生成一份
可编辑草稿。当前阶段有可执行事项时优先使用已有事项，不会把每轮都变成新的泛化建议；没有
可执行事项时才允许在原任务内补充计划。分析已经交付时，可以建议进入设计；未验证项只有确实
构成前置条件时才阻塞相关事项。推测目标和建议范围会单独标明，建议本身不代表用户已授权实施。
当前阶段没有待执行或已完成事项时，可以在「目标与待办」填写原因并跳过，最终验证阶段除外。
每次进入相邻阶段，原事项和跳过记录仍可查。自动运行等待空阶段时，跳过后会暂停，可核对后恢复。
阶段完成后只生成下一阶段草稿，批准前不会派发。整个目标完成且没有补充方向时不再生成待办；
如果勾选「结合我的补充方向」并提供了新目标，Sidecar 会重新判断它属于原任务还是独立任务，
关系不清楚时先请求确认，不会静默停在“当前任务已完成”。

清单支持选择其他事项生成草稿、调整顺序、延期、恢复、取消、标记替代，以及填写证据验收完成。
完成条件、依赖和来源原文可展开查看。不同任务分别保留，可以切换；本轮没提及的待办不会自动消失。
“目标与待办”中的原生 SVG 流程图会按固定阶段泳道展示开始、结束、事项依赖、串行/并行就绪关系、
建议事项、未来阶段、卡点、阶段闸门和每次计划补充的修订号。图只负责展示结构，不直接派发。
开始一个新任务必须有明确的独立目标证据；旧任务会归档，其未完成事项只保留在历史中，不再进入
当前任务的模型分析，只有显式切换回该任务时才恢复为当前任务。
持续生效的用户约束与仅限本轮/当前阶段的约束分开保存，界面会标明阻塞来自原文证据还是模型推断。
执行结果会绑定到对应投递轮次，即使之后又完成了几轮，再回来核对仍能回收该事项的结果证据。
只有勾选「结合我的补充方向」时，左侧草稿才会进入下一步分析；默认只读取会话与保存的清单。

点击「发送到原会话」才会提交当前草稿。旧草稿在会话或清单变化后失效。
「已排队」「已开始」表示投递进度，不表示事项完成。该轮结束后，点击「核对结果并分析」，
系统根据对应轮次的结果证据更新待办；完成建议进入待验收，用户填写验收证据后标记完成。
完成态会显示验收人、验收时间和验收证据，并可附加可选的 Commit 哈希、说明或链接。
条件前置验证成功、无需执行的建议会标记为「已跳过」，不计入待处理或阻塞；
其余未满足条件或受阻的事项仍然保留，不会自动开始下一项。
桌面端主工作区按「撰写草稿」「可发送版本」「目标与待办」三栏显示；左右两栏可独立折叠，
目标栏内部滚动。已完成、已取消、已跳过和已替代事项进入默认折叠的“已完成与归档”，不会继续占用
活动待办区域的空间。
Codex 和 DSH 在桥接支持写入时可以发送；只读桥接可以复制草稿。

轮次分析使用 `POST /api/next-step`，清单读写使用 `GET/POST /api/next-step/plan`，
发送使用 `POST /api/send`，投递观察使用 `GET /api/next-step/delivery`。计划响应中的
`plan.graph` 是只读 SVG 投影数据，图本身不会触发分析、批准、发送或执行。
清单、草稿校验和投递记录保存在本机 `config/continuation.sqlite3`，按桥接来源、会话和提示词用户隔离。
写入使用版本检查，遇到其他页面同时修改时要求刷新；服务重启后可恢复清单和投递状态。
用户标识用于本机配置隔离，不是远程鉴权边界。

当 Codex 最新完成轮次是没人发起的自动续跑时，下一步分析会回退到最近一条有人类请求的
完成轮次，并结合该自动续跑的最新结果生成 anchor；正在执行或中止的轮次仍不会回退。

### 多会话自动调度

「目标与待办」右侧栏可以为一个已有任务创建自动调度运行。运行必须由用户显式启动；
Sidecar 启动后台调度线程不等于自动创建或启动运行。

「分析下一步」优先复用已有事项。模型把同一交付物的常规核对写进完成条件，默认不新增建议。
有明确依据且可以单独交付的后续工作才适合作为建议。

- 新运行默认让同一个 Worker 在当前项目目录接续执行。每个事项仍有独立轮次和验收结果。
  写入会直接落在该目录。勾选「用独立 worktree 隔离写入」可让 L1 使用独立 worktree。
  已保存的运行沿用其创建时的执行目录策略。
- 原生 Codex Worker 可以读文件、运行命令和访问网络。首次派发和重试均使用「帮我审批」
  （`on-request` 和 `auto_review`）。Worker 使用专用会话，L0 事项的授权范围为读取和验证。
  其他桥接需要实现 `worker_execution` 才能派发。
- Worker 按事项的完成条件运行必要检查，并逐项回填结果或证据。新运行启动和派发时无需填写或
  勾选验证命令。L1 默认进入「待验收」。开启「L1 自动验收」后，Worker 结果通过完成条件校验即可完成。
- 旧运行若停在等待验证命令授权，可点击「交给 Worker 验证并继续」切换。通过旧 API 显式配置的
  Sidecar 验证模式仍支持命令白名单。
- 手动重试和首次派发都会保存 `sent_turn_id` 与 `client_user_message_id`。后续观察只合并
  新证据，不会覆盖这些关联字段；新 turn 尚未出现时继续等待，不提前判为 unknown。
- Codex Worker 会话以 `Sidecar` 开头显示在原生会话列表。会话先落盘，再由原生
  App Server 恢复会话并启动 Worker 轮次。自动调度使用返回的原生轮次 ID 关联执行结果。
- L2/L3 先停在事项审批门；批准后只有具备明确范围和可用 Worker 的事项才进入
  Worker 执行。Sidecar 本身仍不直接合并、创建 PR、推送、发布、删除或执行生产变更。
- 暂停只停止新派发，已有派发仍会继续观察；服务重启后不会重发状态不确定的派发。
- 派发结果长期无法确认时，运行进入 `waiting_user` 并只保留一次可读错误；该状态仍会观察
  迟到结果，确认成功后自动恢复运行，不会反复写入同一异常事件。每个 attempt 在 `sent`
  时记录 `dispatched_at`；超过运行 policy 的 `attempt_stale_seconds`（默认 300 秒）仍没有
  `started` 或 `result_ready` 时，记 `attempt_stale` 并以 `ambiguous_dispatch` 进入
  `waiting_user`，不会自动重发。
- 调度 tick 返回本轮的 `progress` 和 `stalled`；连续零进展的次数持久化到运行记录，页面
  显示“连续无进展”轮数。
- 活跃运行中的待验收事项使用 `POST /api/orchestrator/items/{item_id}/complete` 提交验收证据，
  仍由原运行和原事项状态机消费，不通过并行的 `/api/next-step/plan` 改写账本。
- 如果待办所属阶段已经过去，页面显示“阶段已过”和“转为后续任务”，而不是伪造未来阶段；
  转换会归档旧任务、建立处于该事项阶段的后续任务，原事项的审批和执行证据保留。
- unknown attempt 使用 `POST /api/orchestrator/items/{item_id}/abandon` 人工放弃；必须填写原因，
  放弃后的重新派发仍需用户显式触发。
- 运行因可恢复的编排异常进入 `failed` 后，可执行“恢复异常运行”：状态回到暂停，
  未确认的派发转为未知且不会自动重发，保留事件和 attempt 证据。
- Worker 最终结果必须返回 JSON，含准确的 `run_id`、`item_id`、`status: completed`，
  并逐项包含 `criterion_id`、`passed` 和 `evidence`；Sidecar 按完成条件 ID 验收。
  自然语言、否定句和仅含验收关键词的回复不能证明完成，保留为未确认结果；
  重复的条件 ID 或条件文本也会拒绝，不能以后一条记录覆盖前面的失败。
- Codex 队列返回的 `queue_id` 是提交 ID，不保证等于 turn ID。Sidecar 会在队列尚未消费时
  从 `queue_1.sqlite` 读取对应的 client ID，并用唯一任务包原文安全回退；已经超时的
  `unknown` attempt 也会继续核对迟到结果，不重复发送。
- 有租约或未提交改动时不会清理 worktree；`backup_dirty=true` 会先保存 tracked patch
  和未跟踪文件归档。

自动调度状态保存在 `config/continuation.sqlite3` 的独立运行态表中。最小接口包括
`POST /api/orchestrator/plans`、运行 start/pause/resume、运行详情、worktree 列表与显式清理。
阶段闸门使用 `POST /api/orchestrator/runs/{run_id}/stage-plan/{approve|reject|retry}`；
运行取消使用 `POST /api/orchestrator/runs/{run_id}/cancel`。
自动调度运行期间，待办清单仍可只读刷新；“分析下一步”、所有计划写操作和手动发送
会要求先取消或终结该运行，避免自动调度和手动控制同时改写同一任务。
网页只显示运行、Worker、worktree、待验收和审批摘要，不展示完整 Worker transcript。
Worktree 为写入事项提供单独的 Git 工作目录，文件改动留在该目录。Worker 的操作范围由事项和
用户授权决定。

自动调度使用固定阶段图
`analysis → design → pre_implementation_verification → implementation → verification`。当前阶段的
`in_scope` 事项全部进入终态后，可选的阶段规划器会生成下一阶段草稿；草稿只保存在阶段闸门中，
不会直接派发。用户确认“批准并继续”后，草稿才材料化为下一阶段事项并恢复调度。规划器可以
关闭或在失败后重试；等待计划、等待批准和等待人工处理分别显示为独立状态。verification
至少需要一条带验收证据的 completed 事项，全部取消或跳过不会显示目标完成。

历史重写、强制推送、删除、发布和部署等动作即使来自模型建议，也会自动进入事项审批门。
批准按钮位于原阶段事项卡片中；点击后在“目标与待办”栏内展开范围输入框，高风险动作还要勾选
不可逆影响确认。这里不另建待审批栏目或浏览器原生弹框。批准后建议事项提升为 `in_scope`，
审批阻塞解除并恢复原调度流程。L0 只读执行明确显示无 worktree，L1 写入才创建并展示 worktree。

### 项目空间

在本机 Sidecar 页面选中会话后，「项目空间」会按会话工作目录建议关联项目。可以接受建议，
也可以输入其他项目的绝对路径。关联项目决定参考资料从哪里取，目标会话决定原生规则从哪个
worktree 发现，以及确认发送后的去向。没有会话时，可以先选项目、引用资料并润色。

当前会话卡的「上下文」常驻显示项目、文件、规则和技能概况，点开可查看来源。完整技能名单
在「项目配置」中按平台查看，项目技能优先展示。Codex 名单按工作目录读取，DSH 需要
1.1.0 或更新的本机桥接插件，按会话读取。Sidecar 复用最近一次查询结果，技能发生变化时可手动刷新。

「润色草稿」和「分析下一步」会把目标会话缓存的技能名称、描述和范围交给润色模型。
模型会在右侧 OUTPUT 推荐能帮助完成某一步的技能，点击「采纳」后才写入「可发送版本」。
草稿里已经点名的技能及其用途会随正文保留。涉及过期目录或刷新失败时，推荐会标注使用缓存。

「参考资料」按关联项目填写相对路径，用于引用项目说明、已确认的决策和验收资料，
一行一个文件。「目标文件」填相对会话 worktree 的路径，供条件规则匹配。
「手动指定规则」优先按目标 worktree 解析。没有可解析的本机 worktree 时，可使用手选项目。

「继续已有任务（可选）」用绑定会话的历史生成下一步建议。「润色草稿」从用户草稿出发。
两条流程都在结果里显示目标、关联项目、规则出处、适用范围和采用的原文。选中不同的续接
方案会切换对应的预览。需要目标路径或宿主加载证据的规则会标为「待匹配」，读取失败和模型
报告的规则冲突会在预览列出。用户可编辑生成结果，确认后按桥接能力发送。项目来源或目标
worktree 有变化时，页面会要求重新生成。

| 当前接入 | 项目空间可用来源 |
| --- | --- |
| Codex | 目标 worktree 和当前会话工作目录下的 `AGENTS.override.md`、`AGENTS.md` 和配置备用名。读取本机 `config.toml` 和受信任项目配置的相关字段，显示为「按平台配置发现」。 |
| Claude Code | `CLAUDE.md`、`.claude/CLAUDE.md`、`CLAUDE.local.md`、项目规则目录及项目内 Markdown 或文本引用。结合会话版本读取可识别的配置层、`claudeMdExcludes` 和新版 AGENTS.md 插件设置。可选 hook 提供加载证据。 |
| DeepSeek Harness | 从本地 zstd 会话头读取会话工作目录，按目录建议项目，规则手动指定。 |
| Gemini CLI | 从本地聊天 JSON 的目录元数据建议项目。缺少目录时手选项目，规则手动指定。 |
| WorkBuddy Local | 从本地 SQLite 和 JSONL 获取会话目录，按目录建议项目，规则手动指定。 |
| Cursor Cloud、GitHub Copilot Tasks、WorkBuddy Cloud | 可为绑定的远程会话手选本机项目和来源。远程目录保留为会话信息。 |

项目空间仅在本机同源页面使用。适用的规则和手选资料的文本、
相对路径及适用范围会在文件和请求大小上限内传给配置的润色模型。开启上下文选项时，
润色还会使用选中会话的上下文。续接会使用会话历史。Sidecar 限制跨目录的引用和符号链接，
并在链接 worktree 中仅发现当前 checkout 的规则。环境变量、启动参数、Desktop 特殊行为、
外部引用审批及用户级或组织级指令的完整加载行为均超出首版推断范围。

#### 可选的 Claude Code 加载记录

在支持 `InstructionsLoaded` 的 Claude Code 版本中，可把下面的事件并入 Claude Code 用户设置的
`hooks`。命令应使用本机 Python 3.11+ 的路径，以及当前 checkout 中脚本的绝对路径。
Sidecar 的 Claude 桥 `home` 应指向同一个 Claude 配置目录。使用自定义 `CLAUDE_CONFIG_DIR`
时，应同时配置 hook 和桥接所用目录。

```json
{
  "hooks": {
    "InstructionsLoaded": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 /absolute/path/to/prompt-sidecar/backend/claude_rule_loads.py"
          }
        ]
      }
    ]
  }
}
```

记录写在 Claude 配置目录的 `prompt-sidecar/claude-rule-loads/<session-id>/`，仅含会话、
工作目录、transcript、规则路径和摘要。摘要来自异步 hook 执行时磁盘上的版本。
Sidecar 仅在记录和当前会话、目录、transcript 及规则版本一致，且满足本次路径条件时，
把规则标为「Agent 已加载」。安装 hook 前已加载的规则仍按文件和配置推断。

## 项目目录

目录按当前源码组织。运行数据分布在 checkout、用户目录、各 Agent 的数据目录和浏览器中，
具体位置见下方「数据存储」。

```text
prompt-sidecar/
├── backend/
│   ├── server.py                 # HTTP 入口、Bridge 实现、模型调用与 API 路由
│   ├── bridges/                  # 桥接契约与注册表
│   ├── project_space.py          # 项目资料、规则发现与引用预览
│   ├── memory_context.py         # 项目及全局记忆的只读发现
│   ├── context_runtime.py        # 目标会话运行能力摘要
│   ├── skill_catalog.py          # 原生技能目录查询与内存缓存
│   ├── skill_matching.py         # 技能推荐的模型输入与结果校验
│   ├── draft_analysis.py         # 草稿五类信息契约、归一化与缺失项校验
│   ├── codex_turns.py            # Codex 轮次解析
│   ├── dsh_turns.py              # DSH 轮次解析
│   ├── turn_continuation.py      # 下一步分析、草稿校验与投递跟踪
│   ├── prompt_templates.py       # 内置模式和风格模板
│   ├── prompt_profiles.py        # 用户提示词配置、导入导出与原子写入
│   ├── claude_rule_loads.py      # 可选的 Claude 规则加载记录 hook
│   └── mcp_server.py             # 豆包工作使用的只读 stdio MCP 服务
├── frontend/
│   ├── index.html                # 本机页面入口
│   ├── app.js                    # 面板交互、接入向导与 API 请求
│   ├── theme.js                  # 主题偏好与切换
│   ├── styles.css
│   ├── favicon.svg
│   └── prompt-flow.svg
├── dsh-plugin/prompt-sidecar-bridge/ # DSH 宿主内的 HTTP 桥接插件
├── claude-plugin/                # Claude 插件描述、hook 和会话 socket 登记脚本
├── workbuddy-extension/prompt-sidecar-workbuddy/
│   ├── server/                   # WorkBuddy 宿主内的发送桥
│   ├── ui/                       # 扩展页面与图标
│   ├── test/                     # 扩展自身测试
│   ├── release/                  # 按版本维护的权限、签名与提交材料
│   └── extension.json            # 扩展声明；同级有分发和包元数据
├── config/
│   ├── sidecar.config.example.json # 可提交的公开默认配置
│   ├── sidecar.config.json        # 首次启动生成的本机配置，Git 忽略
│   └── launch-agent.plist.template # LaunchAgent 模板，不含本机绝对路径
├── scripts/
│   ├── start.sh / stop.sh        # macOS 常驻服务启停
│   ├── generate_launch_agent.py  # 生成本机 plist
│   ├── install-local.sh          # macOS 安装与更新
│   ├── setup-claude-inbox.sh     # 配置 Claude 会话登记 hook
│   ├── package_workbuddy_extension.mjs # WorkBuddy 扩展打包与签名
│   ├── check.sh                  # 本地检查入口，创建独立临时工作区
│   ├── with-temp.mjs             # 在独立临时工作区中执行开发命令
│   ├── lib/
│   │   ├── temp-workspace.mjs    # 临时目录创建、权限校验和定向清理
│   │   └── check-suite.sh        # 内部检查命令，由 check.sh 调用
│   ├── secret-scan.sh            # 工作区与 Git 历史扫描
│   └── prompt_sidecar_mcp.py     # MCP 旧启动路径的兼容入口
├── requirements/test.txt         # Python 测试依赖
├── tests/                        # 后端、前端、桥接和脚本回归测试
├── .github/workflows/            # 完整仓库检查
├── .githooks/pre-push            # 推送前检查
├── .gitignore
└── README.md
```

`backend/server.py` 直接提供 `frontend/` 的静态资源；项目只通过 `127.0.0.1:9876`
访问 Sidecar 页面。WorkBuddy 扩展的说明和测试随扩展源码放置。

本机还可能有以下目录；Git 忽略规则以 `.gitignore` 为准：

| 路径 | 用途 | Git 状态约定 |
| --- | --- | --- |
| `docs/` | 本地方案、计划和审计材料 | 已忽略；其他 checkout 不保证存在 |
| `memory/` | 本项目的本地记忆资料 | 已忽略；按需存在 |
| `design/prototypes/` | 本地交互原型与设计评审材料 | 已忽略；不进入公开仓库或发布包 |
| `public/prototypes/` | 本地原型材料 | 已忽略；与设计原型分开 |
| `dist/` | 侧边栏 zip、WorkBuddy 发布文件和组装后的提交包 | 已忽略；由源码与发布材料生成 |
| `.local/tmp/` | 每次检查、开发命令和 WorkBuddy 打包的独立临时工作区 | 已忽略；命令结束时定向清理 |
| `.local/orchestrator/`、`.local/recovery/` | 编排 worktree、未提交改动备份和恢复记录 | 随整个 `.local/` 忽略；不随临时命令清理 |
| `.debug/reference/` | 宿主源码等本地调试参考快照 | 已忽略；按来源保留，不随临时命令清理 |
| `workbuddy-extension/prompt-sidecar-workbuddy/release/` | WorkBuddy 权限、签名、测试和提交记录 | 已忽略；仅保留在准备发布的受控机器 |
| `.venv/` | 本地 Python 虚拟环境 | 已忽略 |
| `__pycache__/`、`.pytest_cache/` | Python 编译或测试缓存 | 已忽略，可出现在子目录中 |

WorkBuddy 5.11.3 的宿主源码提取件保存在
`.debug/reference/workbuddy/5.11.3/`，来源、哈希和对应安装包路径记录在同目录
README 中。这些文件未纳入 Git，现有启动、检查和打包脚本也未引用它们。后续新增
调试参考快照按 `.debug/reference/<产品>/<版本>/` 存放并记录来源；该目录不随
`.local/tmp/` 自动清理。WorkBuddy 扩展的正式入口位于
`workbuddy-extension/prompt-sidecar-workbuddy/server/index.cjs`。

### 架构与代码约定

当前顶层按后端、前端及宿主集成划分。`backend/bridges/` 定义桥接契约和注册表；
`server.py` 保留组装入口、路由和宿主适配实现。模型配置与调用集中在
`backend/model_service.py`，HTTP 访问策略与静态文件传输在 `backend/http_transport.py`，
设置路由在 `backend/settings_routes.py`，桥接配置校验和网络重试分别在
`backend/bridge_config.py`、`backend/bridge_transport.py`。这些模块通过显式依赖或薄包装
复用原有行为，测试可直接构造实例，不必导入完整服务。

前端继续无构建部署，`frontend/modules/` 直接保存会话筛选/分组、设置表单 payload 和
计划终态/命令授权模型；浏览器按 `index.html` 的顺序先加载模块再加载 `app.js`，Node
测试直接 `require()` 模块。`app.js` 仍是页面协调层，旧的源码作用域测试保留为集成回归，
新增纯逻辑应优先进入独立模块并补直接测试。

开发脚本的公共临时目录逻辑集中在 `scripts/lib/`。完整检查会递归检查前端模块语法并运行
根目录全部 `tests/test_*.js`；真实宿主、真实模型和浏览器行为仍需单独验收。

新增代码默认使用 4 空格缩进、每行最多 100 字符；Python 函数写类型注解，
JavaScript 公共脚本函数用 JSDoc 描述参数与返回值。已有文件沿用相邻风格，
不做无关批量格式化。当前检查包含测试、语法、diff 和 secret 扫描，
不等同完整的格式、类型或静态分析检查；配置情况见「测试」。

## 数据存储

以下为代码默认路径，不代表本机已经生成对应文件。`~` 指运行进程的用户主目录；
`$CODEX_HOME` 未设置时为 `~/.codex`。桥接配置中的显式路径可能覆盖这些默认值。

### 本机配置与安装状态

| 存储位置 | 内容与写入时机 |
| --- | --- |
| `<checkout>/config/sidecar.config.json` | 本机 Bridge 和面板配置。服务首次启动且文件不存在时从示例生成；在设置页保存桥接配置时更新。每个 checkout 各有一份。 |
| `$CODEX_HOME/prompt-sidecar/profiles/<hash>.json` | 用户自定义模式、风格、通用偏好和默认选项。保存或导入提示词配置时写入；文件名由用户标识的 SHA-256 前 32 位生成，默认用户为 `local`。 |
| `$CODEX_HOME/config.toml` | 润色模型和 Provider 配置，Sidecar 读取使用；面板选择润色模型不改写它。 |
| `~/Library/Application Support/PromptSidecar/` | macOS 安装器和 Claude inbox 集成的状态，详见下方目录。 |
| `~/Library/LaunchAgents/com.prompt-sidecar.agent.plist` | `start.sh` 按当前 checkout 和解释器路径生成的常驻服务配置。 |
| `~/Library/Logs/PromptSidecar/` | 常驻服务的 `prompt-sidecar.log` 和 `prompt-sidecar.err.log`；前台启动时日志输出到终端。 |

macOS 安装与集成目录按需生成：

```text
~/Library/Application Support/PromptSidecar/
├── source/                      # 独立运行安装器时下载的源码副本
├── install-state.json           # 安装方式、源码位置、版本与安装时间
├── claude-inbox-setup.json       # Claude inbox 配置结果
├── claude-sessions.json         # 运行中 Claude 会话的 socket 路径和元数据
└── claude-sessions.json.lock    # 会话登记表的写锁
```

从已有仓库运行 `scripts/install-local.sh` 会直接使用该 checkout；此时不创建
`source/` 副本。安装器支持 `PROMPT_SIDECAR_INSTALL_ROOT`、
`PROMPT_SIDECAR_SOURCE_DIR` 和 `PROMPT_SIDECAR_INSTALL_STATE` 覆盖相应位置。
后端读取自定义安装状态时也需要 `PROMPT_SIDECAR_INSTALL_STATE`。
安装根目录的覆盖不会自动迁移日志、提示词 profile 或 Claude 登记表。

独立安装的 `managed-copy` 更新现有 checkout 前会要求工作区干净、当前分支为 `main`，
并且本地 HEAD 只能是 `origin/main` 的祖先；脏工作区、非 `main` 分支或本地提交都会让
安装器拒绝更新，不会执行 `reset --hard` 覆盖本地修改。

Claude inbox 设置脚本还会更新 `~/.claude/settings.json`，存在旧文件且需要改动时
备份为 `settings.json.bak`。可分别用 `PROMPT_SIDECAR_CLAUDE_SETTINGS` 和
`PROMPT_SIDECAR_CLAUDE_SETUP_STATE` 覆盖设置文件与配置结果文件；登记表可用
`PROMPT_SIDECAR_CLAUDE_REGISTRY` 覆盖。后端也支持 Claude 桥的 `session_registry`
字段，读写两端须指向同一文件。登记表不保存 messaging token。

`CODEX_HOME` 同时影响润色模型配置与提示词 profile。仅修改 Codex 桥的 `home`
会改变该桥读取的会话目录，不会迁移这两类数据。上述目录覆盖变量中，LaunchAgent
默认仅转存 `CODEX_HOME`；其他变量不会由 `start.sh` 自动传入常驻服务。

### 会话与项目资料

Sidecar 从各 Agent 的原有存储读取历史，当前没有单独落盘的统一会话数据库。
发送通过对应 Bridge 交给目标 Agent，后续会话记录由目标 Agent 保存。

| 来源 | 默认读取位置 | 路径配置 |
| --- | --- | --- |
| Codex | `~/.codex/` 下的 `state_5.sqlite`、`.codex-global-state.json` 以及会话元数据指向的 rollout | 桥的 `home`；未显式配置时使用 `CODEX_HOME` |
| DSH | `~/.dsh/sessions/<workspace>/session-*/session.v4.jsonl.zstd`、`~/.dsh/storages/workspace.json` | `home`、`sessions_dir`、`workspace_storage` |
| Claude CLI | `~/.claude/projects/**/*.jsonl` | `home`、`projects_dir`；未显式配置 `home` 时使用 `CLAUDE_CONFIG_DIR` |
| Claude 桌面 App | `~/Library/Application Support/Claude-3p/local-agent-mode-sessions/` 下的 JSON / JSONL | `home`、`sessions_root` |
| WorkBuddy Local | `~/.workbuddy/workbuddy.db`、`~/.workbuddy/projects/**/*.jsonl` | `home`、`db_path`、`projects_dir` |
| Gemini CLI | `~/.gemini/tmp/` 下的聊天 JSON | `home`、`sessions_dir` |
| 项目资料与规则 | 关联项目的参考文件、目标会话 worktree 中的规则文件 | 页面中的项目、目标文件与规则选择 |
| 记忆资料 | `<关联项目>/memory/MEMORY.md`、`~/.agents/memory/MEMORY.md` 及索引引用 | 全局根目录可用 `PROMPT_SIDECAR_GLOBAL_MEMORY` 覆盖；当前为只读发现 |

子路径如何跟随 `home`，见下方「Bridge Registry」。公开示例中已有的 `home`
和子路径会成为显式配置，使用环境变量时也需核对本机配置文件中的值。

集成产生的辅助文件另存于对应用户目录：

- DSH 插件和 WorkBuddy 扩展分别生成 `~/.dsh/prompt-sidecar-bridge.token` 与
  `~/.workbuddy/prompt-sidecar-bridge.token`；Sidecar 读取它们进行本机桥接鉴权。
  改路径时，宿主插件的 `tokenFile` 与 Sidecar 桥的 `token_file` 须保持一致。
- 可选 Claude 规则加载 hook 写入
  `<Claude home>/prompt-sidecar/claude-rule-loads/<session-id>/<hash>.json`，
  保存规则路径和内容摘要。使用方式见「可选的 Claude Code 加载记录」。

### 浏览器状态与内存缓存

浏览器使用 `localStorage` 保存润色模型选择、主题、接入向导状态、提示词用户标识、
最近会话展示数量上限和手动粘贴的 fallback context。它们按本机页面的 origin 隔离；
清理站点数据会清除这些值，fallback context
中的文本也会随之丢失；后端的提示词 profile 不受影响。

草稿、生成结果和项目选择主要保存在当前页面状态中；刷新后需重新生成草稿。
后端技能目录使用内存缓存。下一步待办与投递记录保存在 `config/continuation.sqlite3`，
可在刷新和重启后恢复；草稿发送校验仍有一小时有效期。

备份本机设置时，应保留 `config/sidecar.config.json`、`config/continuation.sqlite3` 和提示词 `profiles/`，
自有项目资料与 Agent 原始会话按各自目录另行备份。Python 缓存可以重新生成。
扩展包需用对应源码、工具和签名材料重新生成。人工维护的权限说明、签名申请、
测试报告和提交元数据位于本机忽略目录
`workbuddy-extension/prompt-sidecar-workbuddy/release/`；
`dist/` 只保存生成文件及组装后的提交包。
移动 checkout 后，应重新生成 LaunchAgent；Claude inbox hook 也引用 checkout 内的脚本路径。

### 临时工作区与清理

`scripts/check.sh` 和 WorkBuddy 打包器共用 `scripts/lib/temp-workspace.mjs`，
默认根目录为当前 checkout 的 `.local/tmp/`。每次运行创建随机、仅当前用户可访问的
子目录，避免并发命令互相覆盖：

```text
.local/tmp/
├── run-<随机值>/                # 一次检查或 with-temp 命令
│   ├── <Python / Node 测试夹具>
│   └── workbuddy-<随机值>/      # 检查过程中调用的打包器
│       ├── staging/             # 待打包源码副本
│       └── archive.tar          # 中间归档，不进入发布目录或完整性清单
└── workbuddy-<随机值>/          # 单独运行打包器时的工作区
```

需要放在其他磁盘时，设置 `PROMPT_SIDECAR_TMP_DIR` 为专用目录的绝对路径。
路径可以包含空格，不接受相对路径或未展开的 `~`。缺失目录会创建为 `0700`；
已有根目录必须属于当前用户、没有组或其他用户权限，并且不是符号链接。
不满足条件时命令报错，不会修改已有目录的权限。

```bash
bash scripts/check.sh

PROMPT_SIDECAR_TMP_DIR="/absolute/path/sidecar scratch" bash scripts/check.sh

# 单独运行测试也可复用相同约定
node scripts/with-temp.mjs -- python3 -m unittest discover -s tests -p 'test_path_config.py' -v
node scripts/with-temp.mjs -- node tests/test_dsh_token.js
```

包装器为子进程设置 `TMPDIR`、`TMP`、`TEMP` 和 `PROMPT_SIDECAR_TMP_DIR`，
嵌套打包继续在本次工作区下创建子目录；同时设置 `PYTHONDONTWRITEBYTECODE=1`。
直接绕过包装器运行测试时，仍遵循 Python / Node 的系统临时目录规则。
真实 Unix socket 测试仅将 socket 放在 `/tmp/ps-sock-<随机值>/` 并在测试结束时清理，
其余夹具仍集中存放，避免较长 checkout 路径触及 macOS socket 路径长度限制。

临时目录覆盖不改变发布位置：侧边栏 zip 默认输出到 `dist/`，仍可用
`PROMPT_SIDECAR_DIST_DIR` 覆盖；WorkBuddy 发布包默认位于
`dist/workbuddy-extension/<扩展 ID>/<版本>/`，仍可用 `WBE_EXTENSION_OUT_DIR`
覆盖输出根。打包器只自动清理中间工作区，保留最终产物。

正常退出、命令失败及包装器处理的中断都会清理本次创建的工作区；包装器在 POSIX
平台向子进程组转发中断，等待结束后再清理。主动脱离该进程组的后台进程不在
管理范围内；Windows 仅转发给直接子进程，进程树清理未验证。
清理只针对创建时记录的目录，
不会遍历删除临时根下的其他文件；目录被替换时拒绝递归删除。
该约束用于防止误清理，不承诺抵御同一系统用户的恶意并发修改。

强制终止、系统崩溃或清理失败可能留下子目录。先确认对应命令和子进程已停止，
再检查残留内容并人工删除那一次运行的子目录。不要直接清空自定义临时根，
也不要把以下文件纳入批量清理：

- `config/`、提示词 profile、Agent 原始会话、安装与 hook 状态、日志及 token。
- `docs/`、`memory/`、`design/`、宿主参考快照、人工发布材料和已生成交付物。
- 配置或登记表旁的原子写入临时文件、备份和锁文件。它们留在目标目录以保持
  同文件系统原子替换或并发协调，不能仅凭 `.tmp`、`.bak` 或 `.lock` 后缀删除。

本轮未搬迁或删除既有数据、旧 Python 缓存及系统临时目录中的历史文件。
后续产生的测试和打包临时文件采用上述约定。

## 启动

运行服务需要 Python 3.11+。完整测试还需要 Node.js（包含 `node:test`）和 Bash；
推送前扫描需要 `gitleaks`。前端使用原生 JavaScript，无需 npm 安装或构建。
OpenClaw 桥额外需要提供 `websockets.sync` 的 `websockets` 包。

## 运行边界

- **Prompt Sidecar Local**：只监听 `127.0.0.1:9876`，负责本机页面、Bridge 和会话访问。
- **Prompt Sidecar Bridge**：Codex、DSH、Claude 等 Agent 的会话读取和发送适配器。
- Sidecar 不维护公网面板、托管域名或浏览器侧边栏发布物。

`backend/server.py` 直接提供 `frontend/` 静态资源。新克隆后在项目根目录运行：

```bash
python3 backend/server.py
```

打开 `http://127.0.0.1:9876/` 即可使用。也可以使用后面的 macOS LaunchAgent
启动方式。页面与 API 同源，不需要配置公网 origin；`panel.allowed_origins` 默认为空，
只接受 loopback 同源访问。

以上及后续命令均从项目根目录执行。前台自定义端口使用
`python3 backend/server.py --port 9876`；macOS 常驻服务使用
`PORT=9876 ./scripts/start.sh`。DSH 插件默认端口为 `8766`，独立于面板服务端口。

> DSH 桥的会话日志解析依赖 Python 3.14+ 标准库 `compression.zstd`
> （或 pip 安装 `zstandard`）。DSH 不可用时不影响 Codex 桥。

### 安装 Prompt Sidecar Local

macOS 用户可以下载并运行 `scripts/install-local.sh`。安装器会：

1. 检测或下载稳定源码副本到 `~/Library/Application Support/PromptSidecar/`。
2. 启动现有 LaunchAgent，默认监听 `127.0.0.1:9876`。
3. 把安装方式、版本和时间写入用户级安装状态文件，供本机页面首次接入向导读取。

```bash
curl -fsSL https://raw.githubusercontent.com/wln-na/prompt-sidecar/main/scripts/install-local.sh \
    | bash
```

也可以先下载脚本检查，再运行 `bash install-local.sh`。安装器不会复制 API Key、Cookie
或 Agent 凭据。Codex CLI 不再是启动 Local 的硬依赖；缺少 Codex 时只停用 Codex 桥，
Claude、DSH 等已配置 Bridge 仍可工作。其他平台目前仍需从源码运行
`python3 backend/server.py`。

安装状态可通过 `GET /api/install-status` 查看。浏览器不能自动执行本机安装器；网页只能
检测服务是否在线并提供下载、命令和重新检测入口。

### 首次接入向导

首次打开本机页面会进入“接入向导”：

1. 请求 `/api/bootstrap` 检测 Local 是否运行。
2. 请求 `/api/install-status` 显示安装方式、版本和配置路径。
3. 请求 `/api/discovery` 汇总已启用 Agent、健康状态、路径和最近会话。
4. 直接选择已发现会话；“配置路径”会打开对应 Bridge 设置。
5. 自动发现失败时，可展开“手动添加会话目录”并保存 `home` 等本机路径。
6. 仍无法读取时，向导会提供“让 Agent 导出当前任务”的提示词；用户粘贴交接单后，将其
   作为显式 fallback context 参与后续润色，不上传到云端。

`GET /api/discovery` 只返回本地 UI 可见的配置摘要，不返回认证值。扫描不修改配置；只有
用户点击“保存并重新扫描”时才通过现有 `POST /api/config` 写入路径。

### 首次配置润色模型

润色服务读取 `$CODEX_HOME/config.toml`，未设置 `CODEX_HOME` 时读取
`~/.codex/config.toml`。复用其中的 `model`、`model_provider`、对应 provider 的
`base_url` 和 `env_key`；调用的是该 endpoint 的 `/responses` 接口。
请先确认所选模型和代理支持此接口。没有配置时会使用代码中的默认模型和
OpenAI endpoint，不代表已有可用凭据。

认证优先读取 provider 的 `experimental_bearer_token`，再读取 `env_key`
指定的环境变量；OpenAI endpoint 还支持 `OPENAI_API_KEY`。推荐使用已有的
环境变量凭据，勿将凭据写入仓库配置、示例、截图或日志。
隐式使用 `OPENAI_API_KEY` 仅限 `https://api.openai.com`（默认端口或 443），
相似域名、含用户信息的 URL 或其他端口不会继承它。模型调用和模型目录查询均拒绝
HTTP 重定向；代理需要配置最终 endpoint，不能依赖重定向转发认证信息。
设置好模型配置和凭据后，在同一终端运行 `python3 backend/server.py`。
桥接配置 `config/sidecar.config.json` 与这份润色模型配置用途不同。

### 选择润色模型

顶栏“润色模型”按钮打开模型选择器。默认模式是“跟随 Codex”，直接使用
`config.toml` 的当前 `model_provider` 和 `model`。选择其他模型时：

1. `GET /api/polish-models` 返回可用 Provider，不返回认证值。
2. `GET /api/polish-models?provider=<id>` 尝试读取该 Provider 的 `/models` 目录；
   不支持模型目录的 Provider 可手动填写模型 ID。
3. “选择模型”只保存待验证选择，不发起生成调用，也不修改 Codex 全局配置。
4. 下一次点击“润色草稿”会把选择随请求发送给 `/api/polish`，成功后才标记为可用。
5. 模型调用失败时界面恢复上一个已确认模型，但不自动重试本次润色，避免重复调用。

模型选择按浏览器来源保存在 `localStorage`。它是本机 UI 偏好，不写入 Provider 凭据或
Codex `config.toml`。

服务用于本机单用户场景。GET 和 POST 都校验本机来源及浏览器同源请求，
静态服务仅暴露 `frontend/` 中的页面资源。项目不包含公网面板、多用户认证或远程部署流程。

### 模型代理 504 排查

润色和下一步分析默认向 Provider 的 `/responses` 发送 `stream: true`，由后端读取
`text/event-stream`，拼接 `response.output_text.delta`，并在收到 `response.completed`
或 `[DONE]` 后返回完整文本。浏览器使用的 `/api/polish` 和 `/api/next-step` 仍返回最终
JSON，因此当前不提供前端实时输出。

流式响应会处理 `response.failed`、`response.incomplete`、`error`、无效事件 JSON 和在完成
事件前中断的流。Provider 返回普通 `application/json` 时继续走非流式解析；调用方也可用
`stream=false` 明确请求旧的 JSON 路径。流式连接使用 180 秒事件空闲超时和 300 秒总时限，
非流式路径保留 90 秒读取超时。

出现 `Model proxy returned HTTP 504` 时，先查看本地模型代理日志和请求记录，区分
Sidecar 到本地代理、代理到上游两段。用同一模型分别发送最小提示和触发失败的完整提示，
记录 HTTP 状态、耗时及输入/输出 token；最小提示正常而完整提示稳定超时，通常说明鉴权和
代理入口正常，问题在上游时延、上游限制或请求规模，不应先改桥接配置或会话 ID。

缩小上下文、补充方向或切换模型只能用于定位和临时绕行，不构成根因修复。源码更新后需
重启常驻服务，`config.toml` 中的 Provider 和模型配置会在后续调用时重新读取。

## 启停

新克隆后，macOS 可在项目根目录运行 `./scripts/start.sh` 启动常驻服务。
以下脚本仅适用于 macOS。Codex CLI 是可选的；未安装时 Codex Bridge 报告不可用，
其他已配置 Bridge 仍可使用。其他环境使用上面的前台启动命令；各 Agent 桥是否可用还
取决于本机程序和数据格式。

启动脚本会动态生成并加载通用标签 `com.prompt-sidecar.agent` 的用户级
LaunchAgent，面板服务会常驻；日志写入 `~/Library/Logs/PromptSidecar/`，
仅为当前用户可读。
若该服务曾被系统禁用，`scripts/start.sh` 会先重新启用它，再加载服务，无需 `sudo`。

```bash
./scripts/start.sh
./scripts/stop.sh
```

`start.sh` 还会顺带调用 `scripts/setup-claude-inbox.sh`，把两样东西写进
`~/.claude/settings.json`（幂等，改动前备份为 `settings.json.bak`）：

1. `SessionStart` / `Stop` / `SessionEnd` 三个 hook，用于登记每个 Claude Code
   会话的 inbox socket
2. `crossSessionInbound: "accept"`，让 Sidecar 的回环投递能真正送达

hook 直接写进 `settings.json` 而不是随插件分发，因为实测插件提供的 hook 不触发，
而 `settings.json` 的 hook 正常。脚本只增改自己那三个 hook，你原有的其他 hook
原样保留。想单独重跑或只看会改什么：

```bash
./scripts/setup-claude-inbox.sh
./scripts/setup-claude-inbox.sh --dry-run
```

用 `PROMPT_SIDECAR_SKIP_CLAUDE_SETUP=1 ./scripts/start.sh` 可跳过这一步
（之后发送仍可用，只是回退到 CLI resume）。

LaunchAgent 会记录启动时的 `CODEX_HOME` 路径覆盖值，但不会复制 shell 中的凭据环境变量。
如果模型或桥接依赖这类变量，先使用同一终端的前台启动方式；仅在终端 `export`
后运行 `scripts/start.sh` 不会让常驻服务自动获得凭据。
更换路径配置后，需要先停止再启动服务以重新生成 plist。

## 测试

完整测试包含 DSH 压缩日志夹具。Python 3.11–3.13 必须安装 `zstandard`，
即使运行时没有启用 DSH；Python 3.14+ 使用标准库实现。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements/test.txt
```

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s tests -v
```

完整本地发布前检查（Python/JavaScript 回归、语法、diff 和工作区/历史 secret 扫描）：

```bash
PYTHON_BIN=.venv/bin/python bash scripts/check.sh
```

当前没有仓库级 formatter 或 linter 配置。`.github/workflows/check.yml` 在 push、
pull request 和手动触发时运行同一个 `scripts/check.sh`。CI 通过不能替代真实宿主、
浏览器或发布环境验收。

## Bridge Registry

公开示例保存在 `config/sidecar.config.example.json`；首次启动会复制为已忽略的
`config/sidecar.config.json`。`bridges` 是按来源 ID 索引的注册表，每个条目绑定
一个 adapter：

桥接契约位于 `backend/bridges/contracts.py`，adapter 注册位于
`backend/bridges/registry.py`。`/api/config` 只返回配置，`/api/health` 独立执行运行时
探测，避免打开设置页时重复触发远程健康检查。

```json
{
    "bridges": {
        "codex": {
            "enabled": true,
            "adapter": "codex",
            "transport": "auto"
        }
    }
}
```

通用字段：

| 字段 | 说明 |
| --- | --- |
| `enabled` | 是否注册该桥；默认禁用的条目不参与列表、探测或发送 |
| `adapter` | adapter 实现 ID，如 `codex`、`dsh`、`claude`、`workbuddy` |
| `label` | 面板和会话列表显示的名称 |
| `transport` | 通信方式，如 `auto`、`cli`、`http`、`http+acp` |
| `surface` | 会话所在界面，如 `desktop`、`cli`、`cloud_task` |
| `endpoint` | 网络桥地址；不含凭据，CLI adapter 可留空 |
| `auth_ref` | 环境变量名，只引用凭据，不保存凭据值 |
| `session_binding` | 绑定方式；外部桥使用 `explicit`，Codex 右侧面板可使用 `route` 预选候选 |
| `read_only` | 是否只读；缺省为 `true` |
| `timeout_ms` | 单次桥操作的超时时间，单位毫秒 |
| `model_selection` | 目标会话的模型选择；`bridge_default` 或 `explicit` |

adapter 可以附加自己的路径字段。公开示例保留 Codex 的 `home`；DSH 使用
`sessions_dir`、`workspace_storage`、`bridge_url` 和 `token_file`；WorkBuddy
Local 使用 `db_path`、`projects_dir`、`bridge_url` 和 `token_file`。这些字段
只放路径或地址，不放密钥。

DSH、Claude、WorkBuddy Local 和 Gemini 未明确配置的子路径会随 `home` 推导。
已经写入文件的子路径（包括复制示例时写入的值）按显式配置保留；更换 `home`
并希望自动派生时，需同时清空或删除这些子路径字段。保存不会再固化未配置的派生路径。
设置页中的子路径留空表示跟随主目录；清空已有子路径并保存可恢复这一行为。

## capabilities 与 health

`capabilities` 是运行时由 adapter 返回的能力声明，不写入配置文件：

- `list_sessions`：列出可选会话
- `read_context`：读取指定会话上下文
- `send`：向指定会话发送结果
- `session_creation`：声明是否支持新建会话及自动发现模型

`/api/config` 只返回持久化配置，不触发运行时探测；`/api/health` 返回已启用桥的
`capabilities` 和 `health`。设置页并行读取两者并合并展示，因此打开设置不会因
配置读取而重复触发远程健康检查。

## 模型选择

`model_selection` 控制发送到目标桥接时使用的模型，不是 Sidecar 自身用于润色的
全局模型。持久化结构统一为：

```json
{"model_selection": {"mode": "bridge_default", "model_id": ""}}
```

- `dynamic`：Claude Code 当前唯一开放的动态选择，使用 CLI `--model`；留空时跟随
  会话默认模型，模型 ID 也可手动填写。
- `fixed`：Codex queue 固定使用当前线程模型；DSH、WorkBuddy、OpenClaw、
  OpenHands、Cursor、Gemini 和 Devin 暂按固定模型处理。
- `unsupported`：Copilot Tasks 与豆包工作当前不支持选择模型；固定或只读桥接会
  拒绝 `explicit` 配置。

“跟随会话模型”表示 Sidecar 只能跟随目标会话的模型，不表示模型不可用。顶栏的
“润色模型”是 Sidecar 自身调用的模型，与目标会话模型分别展示。
“目标模型”读取 Codex 的 `turn_context` / `thread_settings_applied`、压缩恢复
元数据、Claude 的 `assistant.message.model` 或 WorkBuddy 本地的
`assistant.providerData.model`，并标注“最近记录”；悬停可查看来源和记录时间
（如有）。新轮次暂时没有模型字段时会沿用最近一次明确记录，面板重新获得焦点
或恢复可见时会重读当前会话。日志中的模型不保证是下一次执行的模型。没有明确
记录或尚未绑定会话时显示“未知”，不会从润色模型、默认配置或 `current-thread`
/ `session-default` 等发送策略值推断模型名称。
`/api/context` 的可选 `model_id`、`model_source`、`model_timestamp` 字段传递这份记录。
发送完成后，桥接若返回已验证的会话模型，会更新“目标模型”；仅表示跟随策略的
`current-thread`、`session-default` 不再显示为“实际使用模型 · 未知”。

## 凭据边界

`auth_ref` 只接受环境变量名；它仅用于需要云端认证的可选 adapter。
WorkBuddy 本地桥不读取云端 access token。运行时从环境读取值，配置、日志、
API 响应和仓库文件都不保存该值。

- 不在配置中写 bearer token、Cookie、密码或完整认证头
- 不把凭据值拼进 `endpoint`、URL 查询参数或发送内容
- DSH 的 `token_file` 仅保存文件路径；token 由本地插件生成，并已被
  `.gitignore` 排除
- `config/sidecar.config.json` 是本机配置，不应提交

## 超时、重试与鉴权错误

- `timeout_ms` 统一控制 App Server、CLI、HTTP 和 WebSocket 调用时限
- `retry_count` 只用于可安全重试的读取/连接失败；OpenClaw 发送复用同一
  `idempotencyKey`，OpenHands 与非幂等 CLI 发送不自动重试，避免重复消息
- `401/403` 和缺失 `auth_ref` 统一归类为鉴权错误；临时网络错误统一归类为桥接不可用

## 内置兼容与可选桥

示例配置包含十二个已注册来源。`claude`（CLI）与 `claude_desktop`（桌面 App）
默认都启用，界面里合并显示为一个 Claude 平台；`claude` 允许显式发送，
`claude_desktop` 只读。`workbuddy_local` 直接读取本机 WorkBuddy 数据库和
transcript，不需要云端 token；`openclaw` 和 `openhands` 默认禁用，配置
endpoint 与鉴权后再启用。条目存在不代表外部程序已经就绪，实际状态以运行时
health 为准。

### Codex

- 配置使用 `adapter: "codex"`、`transport: "auto"` 和 `home: "~/.codex"`
- 会话列表：优先 Codex App Server `thread/list`，失败时回退 `state_5.sqlite`
- 上下文：读取 rollout transcript；保留现有过滤和 18,000 字符预算
- 新建会话：通过 App Server `model/list` 读取可用模型，再通过 `thread/start`
  在会话卡片的当前项目目录创建线程；随后用 `thread/name/set` 写入名称和持久化记录，
  避免线程只存在于已退出的 App Server 进程；模型目录只表示可选模型，不保证远端配额可用
- 右侧面板路由可以提供绑定候选，最终仍落到显式的
  `source=codex` + `session_id`
- 回写：普通发送和自动调度默认使用
  `codex queue --thread <id> --message <润色结果> --resume`（只支持排队），
  并在需要时启动本地 App Server daemon，让新建或未运行的会话能够消费队列。
  队列回执只表示已排队，不能证明消息已进入执行轮次；界面单独提示唤醒失败，
  此时消息仍在队列中，不应重复发送
- 也可用 `CODEX_HOME` 环境变量覆盖 home；回写路径同样跟随它

### DSH

- 会话列表与上下文：解析
  `<sessions_dir>/<workspace>/session-*/session.v4.jsonl.zstd`
  （zstd JSONL，事件含 `session` 头、`session/title`、`user/message`、
  `assistant/message`）；归档状态读 `workspace.json`。纯文件读取，
  不需要 DSH 在运行。
- 回写：需要安装 DSH 插件 `dsh-plugin/prompt-sidecar-bridge/`
  （DeepSeek Harness → Plugins → Add plugin，选择该目录）。插件在
  Desktop 内监听 `127.0.0.1:8766`，用 SessionController 的 prompt API
  支持 `queue`（追加排队轮次）和 `steer`（打断当前轮）两种发送方式，
  冷会话自动 resume。token 由插件写入 `token_file`，Sidecar 读取后鉴权。
- 插件未安装/未运行时，顶部状态徽标会显示“DSH 桥未安装/未运行”，
  发送会得到明确错误提示。

### Claude

Claude 的两个渠道是两个独立桥接来源，但在会话弹窗里合并成**一个「Claude」平台**：
平台栏只出现一个 Claude 入口，下面是「CLI」「桌面 App」两个渠道筛选 chip，
会话条目带渠道标签，计数是两者之和。设置面板仍按真实来源分别配置。

#### Claude CLI

- 示例使用 `adapter: "claude"`、`transport: "cli"`、
  `home: "~/.claude"`、`bin: "claude"`
- 会话列表与上下文：读取本地 `projects/**/*.jsonl` transcript
- 默认启用且 `read_only: false`
- 发送按优先级走两条路，都不需要系统权限，也**不会打开或切换任何窗口**：
  1. **inbox socket**（推荐）：跑过 `scripts/setup-claude-inbox.sh` 后，每个运行中
     的会话会把 socket 路径登记到
     `~/Library/Application Support/PromptSidecar/claude-sessions.json`，
     Sidecar 直接投递，无需任何授权
  2. **CLI resume 回退**：没有登记 socket（会话已退出、hook 未安装）时改用
     `claude -p --resume <session-id>` 排队发送；这是 headless 调用，同样不碰界面
- 登记表路径可用桥接配置的 `session_registry` 覆盖；`socket_timeout_ms` 控制投递超时
- 不支持把普通 resume 调用冒充 `steer`；需要 steer 时使用支持该语义的上游接口

#### Claude 桌面 App

- 使用 `adapter: "claude_desktop"`、`transport: "local"`、
  `surface: "local_store"`；示例默认 `read_only: true`
- 会话列表与上下文：只读扫描
  `~/Library/Application Support/Claude-3p/local-agent-mode-sessions`
  下的 `*.json` / `*.jsonl`；`sessions_root` 留空时跟随 `home`
- 桌面 App 的落地文件格式没有公开约定，因此解析是容错的：会从顶层对象、
  `conversation` / `session` / `thread` 等嵌套对象、`.jsonl` 逐行记录里
  依次探测 `id`、`title`、`cwd`、`updatedAt` 与 `messages` 中的
  `role`/`sender` 及 `content`/`message`；解析不出来的文件直接跳过，
  不会影响其他来源的列表
- 想确认是否识别到会话时，看设置面板该桥接的 health（“只读读取 Claude 桌面
  App 本地会话”）；若显示目录不存在，用 `sessions_root` 指到实际位置

#### 桌面 App 聊天会话：默认只读

桌面 App 的聊天会话没有 socket、没有插件宿主、也没有公开的发送 API。唯一能写入
的办法是用 `osascript` 把文字粘进 App 的输入框，而这必然要求 App 在前台并授予辅助
功能权限——**这会让焦点离开你正在用的窗口**，与"不来回切换界面"的设计初衷冲突。

因此该桥接默认 `read_only: true`，只提供会话列表与上下文读取。

如果确实需要写入，把 `read_only` 设为 `false`，代价是：

- `osascript` 激活目标 App，把结果粘贴进**当前获得焦点的输入框**
- 默认**只填入、不提交**：脚本不发送回车，`stop_reason` 为
  `awaiting_manual_submit`，面板显示“已填入待发送”
- 需要系统设置 → 隐私与安全性 → 辅助功能授权
- 脚本只对**当前打开的那个会话**生效，切错会把消息发到错误的对话
- `app_name` 留空默认为 `Claude`；`auto_submit` 可让脚本连回车一起发

需要真正不切换界面、免权限的投递时，用 Claude Code 会话（inbox socket），
见下面的"免权限投递"。

#### 两条渠道的合并显示

- 平台栏只出现一个「Claude」入口，计数是 CLI + 桌面 App 之和
- 其下有两个渠道筛选 chip（全部 / CLI / 桌面 App），选中渠道会同时选中该平台
- 多个渠道同时有会话时，会话条目在路径旁显示渠道标签
- 设置面板不做合并：`claude` 与 `claude_desktop` 仍是两条独立可配置条目，
  health、read_only、模型选择都各自生效
- 已知限制：EDR/备份等工具若让桌面 App 目录读不到，health 会显示目录不存在，
  此时用 `sessions_root` 指向可读位置

### WorkBuddy Local

- 使用 `adapter: "workbuddy"`、`surface: "local"`、`transport: "local"`
- 会话列表：只读 `<home>/workbuddy.db` 的 `sessions` 表
- 上下文：读取 `<projects_dir>/<encoded-cwd>/<session-id>.jsonl`
- 回写：安装 WorkBuddy Extension `workbuddy-extension/prompt-sidecar-workbuddy/`。
  扩展常驻 fork 进程，只监听 `127.0.0.1:8767`；通过宿主允许的
  `wb.extensions.invoke` 调用内置 `edge-sync` 的原生 `invokeSendPrompt`
- 发送只有在原生调用成功，并观察到会话 state 进入运行态后才返回
  `accepted: true`；不会把 CLI 进程退出码或单纯入队回执当成功
- 扩展复用或创建 `~/.workbuddy/prompt-sidecar-bridge.token`（`0600`），
  Sidecar 通过独立 bearer token 调用 `/prompt`；`bridge_url` 默认
  `http://127.0.0.1:8767`
- 第一版只声明 `queue`；`steer` 未验证，不声明支持
- `codebuddy-lite-wb.mjs -p --resume` 仅保留为内部诊断路径，不在设置界面暴露，
  也不再作为正常发送路径
- `surface: "cloud_task"` 的 Open API/ACP adapter 仍保留为可选扩展，但默认配置
  不要求也不启用它
- 云端 ACP 的 `acp_cwd` 是远端主机的工作目录，兼容默认值为 `/workspace`；
  若远端使用其他目录，请在该 bridge 配置中明确设置。它不表示本机仓库位置，
  也不能据此判断远端目录实际存在。

### OpenClaw

- 使用 `adapter: "openclaw"`、`transport: "websocket"`，默认 endpoint 为
  `ws://127.0.0.1:18789`
- 列表：`sessions.list`；上下文：`chat.history`
- 发送：`chat.send`，`queue` 映射为 `followup`，`steer` 映射为 `steer`；使用
  `idempotencyKey` 支持安全重试
- 鉴权通过 `auth_ref` 指向的环境变量读取 Gateway token
- 默认禁用；未运行 Gateway 或缺少 token 时不会影响其它桥

### OpenHands

- 使用 `adapter: "openhands"`、`transport: "http"`，默认 endpoint 为
  `http://127.0.0.1:3000`
- 列表：`GET /api/conversations/search`；上下文：
  `GET /api/conversations/{id}/events/search`
- 发送：`POST /api/conversations/{id}/events`，以 `run: true` 启动一轮
- 鉴权通过 `auth_ref` 指向的 `X-Session-API-Key` 环境变量读取
- 当前只声明 `queue`，不把普通消息注入误称为 `steer`
- 默认禁用；自托管和云端部署的 endpoint/权限需要分别验证

### Cursor Cloud

- 使用 Cloud Agents API，默认 endpoint 为 `https://api.cursor.com`
- 列表：`GET /v1/agents`；上下文：读取近期 run 的最终 result；发送：
  `POST /v1/agents/{id}/runs`，支持 `queue` 和 `steer`
- 使用 `auth_ref` 指向的 Cursor API key，默认禁用
- 本地 Cursor IDE 的当前会话不在公开 Cloud API 范围内，不能把它声称为已桥接

### GitHub Copilot Tasks

- 使用 GitHub agent tasks API，默认 endpoint 为 `https://api.github.com`
- 列表和任务元数据来自 `/agents/tasks`；发送能力关闭，因为当前公开 API
  没有向既有 Copilot task 注入消息的稳定接口
- 使用 `GITHUB_TOKEN`，默认禁用

### Gemini CLI

- 使用 `--list-sessions` 兼容的本地会话文件发现和 `--resume <session-id>` 发送
- 会话文件位于 `~/.gemini/tmp/<project_hash>/chats/`
- 默认禁用；不同 Gemini CLI 版本的会话 JSON 结构需要实际验证

### Devin

- 使用 Devin v3 organizations API；列表、消息历史和发送都需要 `organization_id`
- 发送使用 `POST /v3/organizations/{org}/sessions/{session}/messages`
- 使用 `DEVIN_API_KEY`，默认禁用；没有 organization 权限时不回退到未授权接口

### 豆包工作只读 MCP

- 不读取或注入豆包现有会话，也不声称它们是 Sidecar 会话
- 正式实现为 `backend/mcp_server.py`，仅暴露 `prompt_sidecar_health`、
  `prompt_sidecar_sessions`、`prompt_sidecar_context` 三个只读 MCP 工具
- `scripts/prompt_sidecar_mcp.py` 保留为旧配置的兼容启动器
- 在豆包工作中把 `backend/mcp_server.py` 作为 stdio MCP server 启动；它只读取
  本地 Sidecar HTTP API
- 自定义服务端口时，在 MCP 进程环境中设置 `PROMPT_SIDECAR_URL`，例如
  `http://127.0.0.1:9876`；默认地址为 `http://127.0.0.1:9876`，仅允许本机地址。

## 会话绑定

Bridge Registry 不接受“当前会话”这种隐式猜测。列表、上下文和发送都使用
显式的 `source` + `session_id`：

1. URL 中的显式参数（如 `?source=dsh&session_id=…`）
2. Codex 右侧面板路由可以预选候选，但仍生成显式绑定
3. 点“⚙ 会话”在统一会话列表（含来源徽标，支持标题/路径过滤）中选择

DSH、Claude CLI、Claude 桌面 App 和 WorkBuddy Local 没有可靠的“当前活动会话”
自动检测，必须从列表选择或通过显式 URL 绑定。
两个 Claude 渠道在弹窗里合并显示，但绑定仍落到真实的
`source=claude` 或 `source=claude_desktop`，不会混淆为同一个来源。

## 会话列表刷新

会话列表只在页面加载、切换绑定或窗口重新获得焦点时刷新。也可以点击
“⚙ 会话”弹窗里的“刷新列表”或绑定栏“刷新”按钮手动重新拉取
最近 50 个未归档会话。

会话弹窗顶部按平台分列并给出各自会话数；同一产品的多个渠道（目前是 Claude 的
CLI 与桌面 App）合并成一个平台，其下方出现渠道筛选 chip，会话条目带渠道标签。
选中“全部平台”时，“最近使用 · 全平台”按时间最多取前 3 条，
下面仍按平台分组列出全部会话。这个上限可在
`localStorage` 的 `prompt-sidecar-recent-limit-v1` 里调小（1–3）。

## 会话显示名

- Codex：优先 `threads.name`，回退 `threads.title`。
- DSH：优先 `session/title` 事件，回退首条用户消息。
- 其他 adapter：使用 adapter 返回的标题，缺失时回退会话 ID。

## 发送到当前会话

按绑定会话的来源分发：

- Codex：`codex queue`，追加一个新的 queue turn。
- DSH：插件 prompt API；默认“排队”，可选“插入”（打断当前轮）。
- Claude：示例允许通过 CLI `--resume` 排队发送；配置为只读时不可发送。
- Claude CLI：优先 inbox socket（免权限），回退 CLI `--resume`。
- Claude 桌面 App：默认只读，不参与发送（写入需要辅助功能授权并抢焦点）。
- WorkBuddy Local：WorkBuddy Extension 原生 `sendPrompt`，确认进入运行态后才成功。
- OpenClaw：支持 `queue` 和 `steer`，使用 Gateway `chat.send.queueMode`。
- OpenHands：支持 `queue`，通过 `run: true` 触发会话执行。

实际可发送需要同时满足 `read_only: false` 和 `capabilities.send: true`。
`read_only` 缺省为 `true`；配置遗漏该字段时按只读处理。

它不会替换 Composer。如果会话正在运行，投递遵循各框架的队列语义；
不要把它等同于中断当前 turn。

## 输出规则

润色请求现在包含两个独立字段：

- `output_style`: `concise` / `standard` / `detailed`
- `output_structure`: 默认 `结论,变更,验证,限制,下一步`

这两个字段会作为内部输出契约传给润色模型，但最终提示词中会转换为自然中文的
“输出要求”，不会暴露 `OUTPUT_CONTRACT`、`style:`、`structure:` 等内部标签。

## 草稿分析

`/api/polish` 使用同一次润色模型调用返回 `polished` 和 `draft_analysis`。分析结果固定包含：

- `task_goal`：任务目标
- `context`：上下文
- `constraints`：约束条件
- `expected_output`：期望产出
- `acceptance_criteria`：验收标准

每个字段包含 `items` 和 `status`。条目用 `source` 区分 `draft`、`context` 和 `inferred`；
字段状态为 `explicit`、`inferred` 或 `missing`。`input_type` 由模型自动识别，
`analysis_mode` 固定为 `structured_extraction`，`missing_fields` 列出缺失字段。

如果模型只返回旧格式的纯文本，原润色结果仍可用，但 `draft_analysis.status` 会是
`unavailable`，不会把未确认信息伪装成已提取结果。页面在「撰写草稿」栏目的润色按钮下方展示输入类型、
五类字段、来源、缺失字段、待确认问题和假设；当前仍没有输入类型选择器、五类字段编辑器，
也不会自动把缺失信息写回草稿。

## 提示词配置

高级选项旁的“配置提示词”可以编辑五种模式模板（含“审查”）、三种风格模板、通用偏好和默认选项。
保存后下一次润色读取新配置，已经生成的结果不会重新计算。

Agent 默认模板还要求方案成型后先做独立评审、普通问题自主推进，并明确交付标准。
评审子 Agent 不继承主会话历史，只接收必要的任务资料；运行时不支持时改做自检并说明限制。
同一阻塞最多进行 5 次有效自主尝试，仍未解决时报告尝试结果并请求人工帮助；
涉及授权或人工决策边界时立即停下，不必试满 5 次。
验收以已确认范围内核心功能 100% 达成、适用场景无明显卡顿、可直接交付测试为标准，
并提供实际验证证据。已有自定义 Agent 模板保留原内容，可在配置弹窗中编辑或恢复默认。

- 内置默认模板位于 `backend/prompt_templates.py`。
- 用户覆盖默认保存在 `$CODEX_HOME/prompt-sidecar/profiles/<hash>.json`，文件权限为
  `0600`；默认用户名为 `local`，可通过 `X-Prompt-Sidecar-User` 请求头或 `?user=`
  选择隔离的配置。该用户标识只是本地配置命名空间，不是登录或鉴权边界。
- 没有 profile 时兼容读取旧配置 `config/sidecar.config.json` 的
  `prompt_settings.overrides`；新保存不再写入该旧字段。
- `GET /api/prompt-config` 返回内置值、覆盖值、生效值、来源标识和预览；
  `POST /api/prompt-config` 接收生效模板并自动压缩为覆盖项。
- `GET /api/prompt-config/export` 导出带 schema、版本和用户身份的 JSON；
  `POST /api/prompt-config/import` 只接受受支持的 schema 和字段。
- `POST /api/prompt-preview` 使用候选配置生成预览，不写入配置。
- 基础保真规则、上下文边界和 Agent 执行协议仍由 `backend/server.py` 统一维护。
  Agent 结果不会再由后处理强行补回用户删除的模板内容。

后续增加内置模式时，需要在 `backend/prompt_templates.py` 注册模式键；后端允许集合、模板配置接口和 `build_request_prompt` 会从该注册表自动扩展，再在前端模式按钮和配置弹窗增加标签。
用户 profile 的 schema、导入校验和原子写入位于 `backend/prompt_profiles.py`。

## 日志与隐私

- HTTP 访问日志只记录 method、无查询参数的路径、状态码和响应大小；
  `session_id` 等查询参数不会写入日志。
- `config/sidecar.config.json`、LaunchAgent plist、日志、PID、Python 缓存和 token
  文件均不应提交 Git。
- 公开示例只使用 `~`、环境变量名和公开 endpoint，不写真实凭据、用户名或
  本机绝对路径。
- 运行 `./scripts/start.sh` 时，`scripts/generate_launch_agent.py` 会从
  `config/launch-agent.plist.template` 生成本机 plist，其中路径不会进入公开模板。

## 首次 push 检查

仓库使用 `.githooks/pre-push`：

新克隆需要显式启用钩子（此 Git 配置不会随 clone 自动生效）：

```bash
git config --local core.hooksPath .githooks
```

- 推送前扫描当前工作区与全部本地 Git 历史；发现疑似 secret 时阻止 push。
- 每次推送都会检查目标 remote；已有分支时阻止 push，要求先单独检查其旧提交。
- 工具依赖：`gitleaks`；人工核查后确需覆盖时设置
  `PROMPT_SIDECAR_ALLOW_REMOTE_HISTORY=1`。
