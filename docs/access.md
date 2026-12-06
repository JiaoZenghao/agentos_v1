# 接入企业身份与验证租户隔离

1. 为工作台在企业身份源注册公共 SPA 客户端，启用授权码和 PKCE S256。将回调地址设置为工作台 HTTPS 域名下的精确路径 `/auth/callback`。在 Web 进程设置 `OIDC_ISSUER`、`OIDC_CLIENT_ID` 和 `OIDC_AUDIENCE`。可通过 `OIDC_SCOPE` 指定额外作用域。此客户端使用 PKCE，无需客户端密钥。将 API 标识设为访问令牌的 audience，并启用 RS256 签名。清除生产服务的 `AGENTOS_DEMO` 设置。
2. 在平台 API 设置 `OIDC_ISSUER`、`OIDC_AUDIENCE`、`OIDC_JWKS_URL`。最后一项使用企业身份源的 HTTPS 公钥地址。
3. 以数据库迁移所有者的 `DATABASE_URL` 完成迁移，并用令牌的 `sub` 为用户授权。下面的 ID 仅为示例。

   ```sh
   alembic upgrade head
   python -m backend.membership --subject employee-128 --tenant acme --workspace finance --role member
   python -m backend.membership --subject employee-205 --tenant acme --workspace finance --role reviewer
   python -m backend.membership --subject employee-312 --tenant acme --workspace finance --role admin
   ```

4. 用户登录工作台后，调用 `GET /api/me` 核对租户、工作区和角色。有多个工作区时，在头像菜单切换。客户端从 `GET /api/workspaces` 获取该身份的成员关系，可随业务 API 请求发送 `X-Workspace-Id` 选择已有成员关系。省略时使用按 ID 排序的第一个工作区。平台从数据库读取成员角色。
5. 在源码目录中，将 `DATABASE_URL` 切换为 API 使用的 PostgreSQL 角色 `agentos_api`。运行 `python -m scripts.check_rls`。脚本使用同名工作区和不同租户、同一租户和不同工作区验证读写边界，最后回滚探测数据。
6. 将跨工作区领取任务的专用数据库凭证设置在 Worker 的 `WORKER_DATABASE_URL`。使用 `agentos_worker`。Worker 自身的 `DATABASE_URL` 使用 `agentos_api`，供后续操作绑定已领取任务的工作区。

`reviewer` 和 `admin` 可以批准本工作区的单证。`admin` 可以调整运行配额、发布模型配置，以及查看工作区的运行和审计记录。文档检索与下载还按知识库和文档的可见性过滤，令牌里的自定义角色、租户和工作区字段不参与授权。
