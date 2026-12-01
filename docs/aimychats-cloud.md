# AIMyChats 云端 Skill（#185）

## 本地与部署配置

- 云端 Skill 默认沿用 Devify 已有的 `FRONTEND_URL`，例如 `https://app.aimychats.com`，标准部署无需新增配置。仅当实际访问地址不同时才设置 `DEVIFY_MCP_ORIGIN` 覆盖，显式设为空可关闭接入。地址必须与请求同源，使用 HTTPS 且不带路径。本机开发可使用 `http://localhost:18080` 等 loopback HTTP 源。
- 构建含新 Python 依赖的 Devify API，按现有流程执行 Django `migrate`。Devify nginx 已将 `/api/mcp` 和 OAuth discovery 路径转发到 API；自定义代理也要转发 `/.well-known/oauth-authorization-server`、`/.well-known/oauth-protected-resource[/api/mcp]`，并保留公开的 Host、协议和必要的端口。不要让代理把 401 或 `WWW-Authenticate` 替换成登录页。
- 不用更改桌面登录、桌面设备注册或 AIMyChats 的本机端口。

## 接入与验收

1. 登录 Devify，打开「设置 → 智能体集成」。确认个人空间、读权限和 7/30/90 天的凭据有效期，然后生成并复制提示词到本机 Codex。连接码 5 分钟内只能使用一次；不要分享提示词。
2. 本机安装器需要 Python 3.11+，从同一 Devify 获取 Skill、使用标准输入中的连接码兑换凭据，并用 Codex 的 `http_headers_helper` 读取本机权限为 `0600` 的凭据文件。新 MCP 配置名为 `aimychats-cloud-pair`；原有 `aimychats-cloud` OAuth 配置和权限不变。使用已经打开的 Codex 会话时，可能需开启新会话来加载 MCP 配置，**不需要浏览器授权回调**。
3. 安装器先调用 `list_spaces`，再调用一个获准的只读工具；两次都成功后，才上报验证完成。不显示连接码、凭据或测试数据。失败时回设置页生成新码，不回退 OAuth。
4. 授权管理按连接记录其空间、权限、期限和验证状态，支持撤销单条连接（含待兑换码）。已有 OAuth 的有效期显示为当前可续期会话的截止时间。不要用生产业务数据做验收。

## 数据边界

- 待办复用 Devify 的「我的待办」判定，时间按最近活动、起点包含而终点不含；不是截止日期。已有报告仅 `ready` / `partial`，不生成新报告。
- 邮件复用空间共享邮箱及历史空间记录可见规则，查询现有归并后的邮件记录，按主题或发件人搜索，可限制收件时间；不另外聚合邮件线程，不返回附件。来源是受权限保护的 Devify 详情 URL。
- 明文内容按查询需要最小化，截断有明确标记。已交付给 Codex 的结果无法在 Devify 撤销时收回。撤销只阻止后续访问。
- 事件权限默认关闭。事件时间筛选按最近活动，结合项目关键词、会话和 `unfinished` 筛选；详情只返回通过来源校验的进展摘要及链接，不通过 MCP 读取聊天原文。

## 验收边界

- 本机 Codex 需支持本地 HTTP MCP `http_headers_helper`，并在本机执行安装器；不支持读本机配置的云端沙箱不在本次承诺内。
- 连接码只由浏览器展示一次。旧授权不会因生成新连接而撤销；同一台本机重新配对同一服务后旧连接仍需在设置页单独撤销。
