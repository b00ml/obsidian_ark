---
name: collect
description: 用户单独发送网页文章或 B 站视频链接、要求采集或加入 Collect，或查询已有采集条目的处理状态时使用。用 ark-core 的 collect_submit 提交到共享采集列表，用 collect_status 按条目 ID 查询。仅当用户明确要求独立总结、不加入 Collect 时，链接才走 summarize。
metadata:
  ark_toolsets: plugin:collect, ext:ark-article, ext:ark-bili
---

# collect：提交链接与查询采集状态

- 单独发来的文章或 B 站链接，以及要求采集、收藏或加入 Collect 的链接，用 `collect_submit`。只有明确要求独立总结、不加入 Collect 的链接才走 `summarize`。分享卡片只有在消息里提供了可读 URL 时才提交；否则请用户粘贴文字链接。
- 提交时把原始链接填入 `url`，保留短链和 B 站分 P 参数；省略 `title`、`template`，除非用户指定。由 Collect 判定来源身份、去重和生成摘要笔记；不要自己提取正文、转写或另写笔记。
- 用户查进度时用 `collect_status`，`id` 填采集回执里的 `entry.id` 或用户给的条目 ID；拿不到 ID 就询问，不用重复提交来查询。状态查询不会启动或重试处理。

## 按真实结果回执

- 回执包含 `entry.title`、`entry.status`、`entry.id`。提交返回 `created: false` 时说明是同一条已有条目，仍按当前状态回复。
- `success`：给出工具返回的 `entry.note_path`。`pending` 或 `processing`：说明仍在处理，结束本轮；无字幕视频的转写完成后由服务端自动续接，用户可稍后凭 ID 查询，不在同一轮轮询。
- `failed`：转述 `entry.error`，可请用户在 Collect 视图按原因处理后重试；重复提交同一来源不会重试。服务离线、工具不可用或工具调用报错时，报告实际问题，不声称已入库，也不改走 `summarize`。
- 宿主有消息长度限制时可以分段，保留条目 ID、状态和失败原因。
