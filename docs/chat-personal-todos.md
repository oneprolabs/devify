# 聊天事件的个人待办（#207）

共享事件的 `status` 仍是整个事件的进展。个人待办由当前查看人的
`viewer_todo_status`、`viewer_actions` 表达：

| 个人状态 | 含义 |
| --- | --- |
| `unfinished` | 有本人未结的执行或明确跟进动作，只在 `viewer_actions` 返回剩余项 |
| `done` | 已确认的本人动作均已完成，没有未结跟进 |
| `unknown` | 有本人曾负责的依据，但动作或完成引用不完整，待确认 |
| `null` | 无明确本人责任。仅参与讨论或收到同步可归入 `related` |

个人完成历史仍属于 `my_todo`，不会同时计入 `related`。同一动作的重复证据
按引用去重，结束跟进不影响其他动作。共享事件即使已关闭，也不会自动关掉
仍有证据支持的个人任务。

## 列表与旧客户端

- `GET /api/v1/spaces/:space_id/events` 返回 `personal_todo_supported: true`。
  新客户端用 `viewer_relevance=my_todo` 和 `viewer_todo_status=unfinished`
  （或 `done`、`unknown`）筛选；不传 `status` 就不约束整体进展。
- 不传个人状态时，旧客户端的分类请求（`viewer_relevance`）
  仍可用 `status=unfinished|done`：
  `my_todo` 按个人状态，其他分类按共享状态。普通事件查询仍按共享状态。
  要在个人分类下显式使用旧的**共享**状态查询，可传 `viewer_todo_status=all`；
  `"all"` 表示不过滤个人状态。
- 筛选在分页前完成。仅请求 `include_relevance_counts=true` 不改变列表的
  共享筛选口径。分类计数采用相同的状态、会话及标签范围；
  沿用原口径，关键词只缩小列表与分页总数，不改变分类徽标。
- 旧桌面端可用原查询获得新的列表结果；详情的状态徽标依然是共享进度。
  个人动作分组与操作需要读取新增字段的客户端。

## 详情与操作

`GET /api/v1/events/:event_id` 另外返回 `viewer_completed_actions`、
`other_actions` 和 `can_update_personal_actions`。其他人的任务仅展示可见的
聊天证据，不读取他们的个人手动修正。每个已验证的动作包含 `reference`、
`action`、`kind`（`action` 或 `follow_up`）、`status`（`open` 或 `done`）、
`assignee` 和 `evidence_message_id`。

`PATCH /api/v1/events/:event_id/personal-actions` 接收 `reference` 和
`operation`：`complete` 完成执行动作，`end_follow_up` 结束明确跟进，
`reopen` 重开本人动作。要求空间写权限以及经过证据校验的本人动作。
修正按用户、事件和动作引用保存，不修改聊天证据、事件状态或其他人的待办。
整个事件的状态仍由原详情 PATCH 接口和原事件写权限控制。

日报详情的 `viewer_todos` 是基于报告所引用事件、按当前查看人计算的实时视图，
不是共享报告正文的一部分。MCP `get_report` 仅在连接同时有
`reports:read` 与 `todos:read` 时提供该视图。MCP `list_todos` 的
`unfinished`、`done` 按个人状态，`all` 包含待确认项；AI 问答使用同一规则，
不从共享事件状态推断个人任务。

## 部署

先迁移，再发布读写新字段的 API 和分析 worker。不回填或重跑历史消息；
旧的明确动作仍可使用，历史中没有证据支持的跟进不会被猜测出来。
新分析 worker 只对有明确跟进责任的动作写入 `follow_up`。
