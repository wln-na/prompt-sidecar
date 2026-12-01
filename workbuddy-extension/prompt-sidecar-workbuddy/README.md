# Prompt Sidecar WorkBuddy Extension

Prompt Sidecar 的 WorkBuddy 原生发送桥。扩展在 WorkBuddy 内以常驻 fork 进程运行，
不会通过外部 headless CLI 冒充客户端发送。

## 运行方式

- 只监听 `127.0.0.1:8767`。
- 复用或创建 `~/.workbuddy/prompt-sidecar-bridge.token`，权限强制为 `0600`。
- `GET /health` 不需要鉴权，返回扩展是否可用。
- `POST /prompt` 需要 `Authorization: Bearer <token>`。

请求体：

```json
{
  "sessionId": "workbuddy-conversation-id",
  "message": "prompt text",
  "mode": "queue"
}
```

第三方 WorkBuddy Extension 不直接获得 `conversations.sendPrompt` 和 conversation 事件权限。
扩展通过宿主允许的 `extensions.invoke` 调用内置 `edge-sync` 的 `invokeSendPrompt`，进入
WorkBuddy 原生 conversation runtime；随后轮询 `edge-sync` 事件环中的 state change，并用
`invokeGetInfo` 兜底确认运行态。只有原生发送成功且会话进入运行态后才返回
`accepted: true`。超时、原生发送异常或终态错误都会返回失败。

## 范围

- 第一版只支持 `queue`。
- `steer` 未验证，接口会明确拒绝。
- 直接 conversation 事件订阅受 WorkBuddy 第三方权限模型限制；当前通过 `edge-sync`
  事件环轮询实现等价确认。
- 会话列表和上下文仍由 Prompt Sidecar 直接读取 WorkBuddy SQLite/JSONL。
- `codebuddy-lite-wb.mjs --resume` 仅作内部诊断，不是正常发送路径。

## 打包与签名

使用 WorkBuddy 信任的 Ed25519 私钥生成发布包：

```bash
WBE_EXTENSION_SIGNING_KEY=/secure/workbuddy-extension-key.pem \
WBE_EXTENSION_KEY_ID=wbext-release-2026-09-v4 \
node scripts/package_workbuddy_extension.mjs
```

输出位于 `dist/workbuddy-extension/prompt-sidecar-workbuddy/1.0.0/`：

- `extension.wbext`：tar.gz 扩展包。
- `integrity.json`：文件树和包摘要。
- `signature.json`：对 `workbuddy-extension-integrity-v1\0 + integrity.json` 的 Ed25519 签名。
- `release-manifest.json`：发布摘要。

没有签名私钥时打包命令会失败。仅本地检查时可设置
`WBE_EXTENSION_ALLOW_UNSIGNED=1`，生成物不能作为正式发布包。

打包器按明确列出的运行文件组装发布包，不递归复制整个 `server/` 或 `ui/` 目录，
并拒绝来源目录或运行文件中的符号链接。新增资源须同步更新打包脚本的 `releaseFiles`。

## 提交材料

人工维护的权限说明、签名申请、测试报告、提交元数据和沟通文案按版本保存在
本机忽略目录 `release/<版本>/`。这些材料可能包含测试会话标识和平台沟通内容，
不应发布到公开仓库。打包器生成的文件与组装后的提交压缩包仍输出到 `dist/`，
不把人工材料写入生成目录。
