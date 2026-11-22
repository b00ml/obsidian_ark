---
status: deprecated
---
# 未采用：把 AstrBot 改为 Ark Agent 渠道适配器

曾提议让 AstrBot 将 QQ 消息转发到 Ark Agent `/v1/chat/completions`，但该方案不是当前需求的必要条件，且会额外引入 SSE、会话映射与确认动作适配。用户决定保留已有的 AstrBot 外部 MCP 宿主模式（与 dsh/Codex 相同），通过补齐 Collect 的共享 MCP 工具和服务端异步续接满足需求。此 ADR 记录为未采用方案，不应作为实施依据；规格见 `.scratch/qqbot-private-agent-integration/spec.md`。
