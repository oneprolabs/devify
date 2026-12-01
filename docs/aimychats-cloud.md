# AIMyChats 云端 Skill（#185）

## 本地与部署配置

- 云端 Skill 默认沿用 Devify 已有的 `FRONTEND_URL`，例如 `https://app.aimychats.com`，标准部署无需新增配置。仅当实际访问地址不同时才设置 `DEVIFY_MCP_ORIGIN` 覆盖，显式设为空可关闭接入。地址必须与请求同源，使用 HTTPS 且不带路径。本机开发可使用 `http://localhost:18080` 等 loopback HTTP 源。
- 构建含新 Python 依赖的 Devify API，按现有流程执行 Django `migrate`。Devify nginx 已将 `/api/mcp` 和 OAuth discovery 路径转发到 API；自定义代理也要转发 `/.well-known/oauth-authorization-server`、`/.well-known/oauth-protected-resource[/api/mcp]`，并保留公开的 Host、协议和必要的端口。不要让代理把 401 或 `WWW-Authenticate` 替换成登录页。
- 正式发布镜像在构建时记录对应的 GitHub 提交。安装提示词从公开仓库的该提交获取 `SETUP.md` 和 `SKILL.md`。本地构建从当前 Devify 获取文档。授权和业务查询仍由当前 Devify 处理。
- 不用更改桌面登录、桌面设备注册或 AIMyChats 的本机端口。

## 接入与验收

1. 登录 Devify，打开「设置 → 智能体集成」，选择个人空间、只读权限和 7/30/90 天的有效期，生成连接提示词。
2. 将提示词粘贴给 Codex、Claude Code、Cursor 或 DeepSeek Harness。智能体读取安装指引，用客户端已有能力安装 Skill 并配置远程 MCP。本机无需另外安装语言运行时。
3. 提示词内含 5 分钟有效的一次性连接码。智能体自动用它兑换凭据，保存到本机 MCP 设置，并验证个人空间和至少一个授权查询。用户只需复制一次提示词。授权管理可撤销每条连接，也可撤销通过 OAuth 发放的授权。

## WorkBuddy

- 使用 HTTPS 访问 Devify。在智能体集成页点击「连接 WorkBuddy」，获取独立凭据和当前站点的连接器包。
- 连接器包用于 WorkBuddy 开放平台，Token 模式要求客户端 4.23.0 或以上。配置 Streamable HTTP 和密码字段。把 Devify 凭据粘贴到连接器的密码字段，或按客户端支持的方式配置自定义远程 MCP。连接器密钥无需放进提示词。市场上架需 WorkBuddy 审核。
- 先发现工具，再在授权空间完成一个业务查询，Devify 才标记为已连接。授权过期或撤销后，从 Devify 重新生成凭据。自动化测试使用协议客户端覆盖连接与撤销，真实 WorkBuddy 客户端另行验收。

## 数据边界

- 待办复用 Devify 的「我的待办」判定，时间按最近活动、起点包含而终点不含；不是截止日期。已有报告仅 `ready` / `partial`，不生成新报告。
- 邮件复用空间共享邮箱及历史空间记录可见规则，查询现有归并后的邮件记录，按主题或发件人搜索，可限制收件时间；不另外聚合邮件线程，不返回附件。来源是受权限保护的 Devify 详情 URL。
- 明文内容按查询需要最小化，截断有明确标记。已交付给智能体的结果无法在 Devify 撤销时收回。撤销只阻止后续访问。
- 事件权限默认关闭。事件时间筛选按最近活动，结合项目关键词、会话和 `unfinished` 筛选；详情只返回通过来源校验的进展摘要及链接，不通过 MCP 读取聊天原文。

## 验收边界

- 通用安装要求宿主支持个人 Skill 和 Streamable HTTP MCP。WorkBuddy 原生连接器直接使用 HTTPS MCP。
- 通用安装提示词只包含一次性连接码。WorkBuddy 原生连接器的凭据只在网页生成时提供一次。旧授权不会因生成新连接而撤销；同一台本机重新配对同一服务后旧连接仍需在设置页单独撤销。

## 旧测试连接

- 旧版 `paired` 凭据仅用于未上线的本地测试，新版会拒绝这些凭据。测试者请重新生成提示词并按新版流程连接。
- 新安装写入 `aimychats-cloud-direct`，保留已有的 `aimychats-cloud` OAuth 配置和授权。两条连接同时存在时，在智能体中明确选择要用的连接。
