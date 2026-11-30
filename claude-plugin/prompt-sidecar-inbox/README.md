# Prompt Sidecar inbox

让 Prompt Sidecar 把提示词投递到正在运行的 Claude Code 会话——**不需要任何系统
权限，也不会打开或切换窗口**。

## 为什么需要它

Claude Code 为每个会话绑定了跨会话消息用的 inbox socket，并把路径和 token 通过
`CLAUDE_CODE_MESSAGING_SOCKET` / `CLAUDE_CODE_MESSAGING_TOKEN` 导出给 hook 进程。
但「session_id → socket 路径」的映射没有公开规则，Sidecar 无法自己推导。

`scripts/register_session.py` 负责把映射登记下来，Sidecar 读它即可投递。

## 安装方式：hook 写进 settings.json，不随插件分发

这个目录保留完整的插件结构，但**推荐安装方式是 `scripts/setup-claude-inbox.sh`**，
它把 hook 直接写进 `~/.claude/settings.json`，而不是依赖插件机制。

原因：实测中**插件提供的 hook 不触发**。已装插件在 `claude plugin list` 里显示
`enabled`、`claude plugin details` 也正确列出 3 个 hook，但真实会话里一次都没执行。
而同样内容的 hook 写进 `~/.claude/settings.json` 后正常触发。在确认插件 hook 的
触发条件之前，settings.json 是唯一可靠的载体。

```bash
scripts/setup-claude-inbox.sh          # 由 start.sh 自动调用
scripts/setup-claude-inbox.sh --dry-run
```

脚本做两件事，都可重复执行：

1. 写入 `SessionStart` / `Stop` / `SessionEnd` 三个 hook 调用
   `register_session.py`（只增改自己那几条，你原有的 hook 原样保留）
2. 把 `crossSessionInbound` 设为 `accept`

改动前会备份 `settings.json` 为 `.bak`；已就绪时不做任何写入。

## 登记内容

| hook 事件 | 作用 |
| --- | --- |
| `SessionStart` | 登记该会话的 socket 路径 |
| `Stop` | 刷新登记（socket 若换位置会重新学习） |
| `SessionEnd` | 删除登记 |

登记文件默认在
`~/Library/Application Support/PromptSidecar/claude-sessions.json`，
可用环境变量 `PROMPT_SIDECAR_CLAUDE_REGISTRY` 或桥接配置的 `session_registry` 覆盖。

**token 不会被写入文件。** macOS 和 Linux 接受不带 auth 行的连接，把 token 落盘等于
把「向会话注入消息」的权限交给任何能读该文件的进程。

## 为什么要设置 crossSessionInbound

Sidecar 投递时，在接收方看来是**另一个会话发来的消息**。按默认规则：

- 接收会话开启了跳过权限提示（bypass）时，这类消息会被**扣留**等用户批准
- 而桌面 App 里的 Claude Code 会话**无法显示批准对话框**，扣留的消息在
  `dialogExpiry`（默认 5 分钟）后直接过期

结果是消息看起来"发出去了"却没到达。设成 `accept` 才让它直接送达。

这是安全相关的取舍：`accept` 意味着本机上任何会话都能向该会话投递消息。脚本
记录改动前后的值到 `<install root>/claude-inbox-setup.json`，便于回滚。

## 与 assistive 方案的关系

| 会话类型 | 投递方式 | 需要权限 | 是否切换窗口 |
| --- | --- | --- | --- |
| Claude Code（CLI）会话，正在运行 | inbox socket | 无 | 否 |
| Claude Code 会话，已退出 | `claude -p --resume`（headless） | 无 | 否 |
| Claude 桌面 App 聊天会话 | 默认只读，不投递 | — | — |

桌面 App 聊天会话没有 socket、没有插件宿主、没有发送 API，唯一写入途径是靠
`osascript` 粘贴进 App 输入框，必然抢焦点。这与"不来回切换界面"冲突，因此默认
只读；需要时可在该桥接上显式开启。

## 已知限制与不确定项

- **消息载荷格式未经端到端验证。** 文档只公开了连接时的 auth 行
  （`{"type":"auth","token":"…"}`），没有公开消息本身的字段名。当前实现发送一行
  `{"type":"message","sessionId":"…","message":"…"}`。若真实契约不同，需要按
  Claude Code 版本调整；失败时 Sidecar 会回退到 CLI resume，不会静默丢消息。
- 只能投递到**正在运行**的会话。会话退出后 socket 随之消失。
- 需要 Claude Code v2.1.224+（macOS/Linux），原生 Windows 需 v2.1.234+。
