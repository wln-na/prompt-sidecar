# Prompt Sidecar bridge

这是 Prompt Sidecar 的 DSH 回写插件。它在 DeepSeek Harness Desktop 内常驻一个只绑定
回环地址的本地服务，让本机 Prompt Sidecar 连接器检查桥接状态，并把提示词投递到指定 DSH
会话。

会话列表和历史由 Sidecar 直接读取 DSH 会话文件。插件提供探活、技能目录查询和发送。
Sidecar 本机连接器默认运行在 `http://127.0.0.1:9876`。

## 功能

- 启动时创建或复用 token 文件，并强制为 `0600`。已有 token 不会轮换，符号链接会被拒绝。
- 监听 `127.0.0.1:8766`，端口可以修改；服务不会暴露到局域网或公网。
- `GET /health` 返回 `{ok, version}`，供 Sidecar 判断插件是否在线。
- `POST /skills` 使用 bearer token，接收 `sessionId`，返回 DSH 原生会话技能目录的元数据。
  查询复用 `sessionSkillCatalog`，不会启动新的模型轮次。
- `POST /prompt` 使用 bearer token 鉴权，接收 `sessionId`、`message`、`mode`。
- `queue` 把提示词追加为新的排队轮次；`steer` 交给 DSH 打断当前轮。
- 插件通过 SessionController 的 prompt API 提交，与 GUI 发送使用同一套会话语义；冷会话
  会自动 resume。
- 可选的 `clientTimeZone` 会原样传给 DSH prompt API。
- token 无效、会话不存在或 SessionController 尚未就绪时，接口会返回明确错误；端口被
  占用时插件会记录日志，并停止启动新的服务。

## 用法

在 DeepSeek Harness 的 Plugins 中选择 Add plugin，安装本目录后启动 Desktop，再启动
Prompt Sidecar 本机连接器。Sidecar 从同一个 token 文件和默认地址
`http://127.0.0.1:8766` 连接插件；状态显示可用后，即可绑定 DSH 会话并发送。

## 配置

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `port` | `8766` | 桥接服务端口 |
| `tokenFile` | `~/.dsh/prompt-sidecar-bridge.token` | token 文件路径 |

## 限制

- 仅绑定回环地址；token 泄露等于允许向本机 DSH 会话注入消息，请勿外传。
- `/health` 不要求 token，只返回插件版本和可用状态。
- 插件不负责列出会话或读取上下文，这两项由 Sidecar 直接解析 DSH 会话文件。
- `session.v4` 会话格式与 prompt API 属于 DSH 内部接口，DSH 升级后可能需要适配。
