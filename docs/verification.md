# Cloud 验证记录

本轮在同一台 Cloud 开发机上运行。数据库与消息协调使用独立进程或容器。下表写明各检查实际验证的边界。

| 检查 | 结果与复测入口 |
|---|---|
| 首期 HTTP 链路 | 通过 Next.js 同源代理，用不同租户和角色上传文档、验证下载权限、提问、重放 SSE、提交单证、纠错审批并导出。重复审批只有一条确认审计。运行 `python scripts/smoke.py`。 |
| 文档与知识检索 | 验证 DOCX 段落、XLSX 行、PDF 页和图片 OCR。合成中文单证的编号、供应商、日期、金额、币种均被识别。用真实 pgvector 验证余弦检索，用受控 HTTP 响应验证嵌入与重排协议和过滤顺序。 |
| 身份与模型策略 | 使用受控 OIDC 签发方验证 PKCE 登录、签名校验和多工作区切换。跨租户下载返回 404。PostgreSQL 上五个并发提交争用一个模型运行名额，只有一次获准。对价格快照及受限模型的测试见 `tests/test_platform.py`。 |
| 数据库 | 在 PostgreSQL 17 与 pgvector 0.8.1 上从空库迁移，按独立数据库角色检查 RLS。使用 API 数据库角色执行 `python -m scripts.check_rls`。 |
| Agno 持久运行 | 两个运行副本共享 PostgreSQL 和 Redis。在一端接受运行，另一端按游标续流；重复提交返回同一个 Agno 运行 ID。见 `tests/test_runtime.py`。 |
| Redis 主节点故障 | 在开发机上运行三个 Redis 实例和三个 Sentinel，终止主节点。原有同步与异步客户端发现新主，重连后读取事件、按游标续流并取消运行。复测入口为 `deploy/validation/sentinel.sh`。 |
| 执行进程故障 | 模型请求已进入受控 OpenAI 兼容网关后，终止对应 Agno 进程。新进程接管同一任务，返回预期字段与 Token 用量。另一次运行从其他副本发起取消，收敛到 CANCELLED。见 `tests/test_runtime_recovery.py`。 |
| 画布及计划 | 在 Chromium 发布六类节点组成的图，验证检索、分支、回答、等待审批与批准后的完成状态。通过界面创建、暂停定时计划。服务测试覆盖过期租约、时段去重与成员资格撤销。 |
| 笔记本与工具 | 验证带引用草稿、笔记本隔离、修订冲突、导出及数字员工版本。用官方 MCP 客户端通过工作台初始化、列工具、调用只读检索，并检查撤销白名单、租户隔离与配额。 |
| 观测 | 向本地 OTLP HTTP 收集器发送跨度，核对 API 与 Worker 的 trace ID 和父子关系。平台指标使用路由模板，业务 ID 不进入 Prometheus 标签。面板和告警位于 `deploy/observability/`。 |
| 界面与构建 | 使用 Chromium 走通移动导航、流式引用、单证、管理员发布和回滚。Next.js 生产构建及 TypeScript 检查通过。 |
| 部署配置 | 单机 Compose 中启动真实 PostgreSQL、Redis、S3 兼容对象存储、运行时、API、Worker 和工作台。对 Helm 渲染的资源及依赖的自定义资源执行 schema 校验。 |

本次默认测试运行通过 29 项，跳过两项需要独立 PostgreSQL、Redis 或多个运行副本的检查。这两项在具备依赖的环境中另行通过。Next.js 生产构建与类型检查通过。

## 复测故障场景

默认测试运行会跳过两项依赖专用基础设施的检查。跨副本测试需将 `RUNTIME_URL` 与 `RUNTIME_HA_PEER` 指向共享数据库和 Redis 的两个演示模型实例，设置 `AGNO_DURABLE=1`，客户端与运行时使用同一 `RUNTIME_JWT_SECRET`。崩溃接管测试自行启动并终止子进程，使用两项专用测试连接 `AGNO_RECOVERY_DB` 和 `AGNO_RECOVERY_REDIS`。为该测试分配空闲数据库，避免其他消费者领取测试任务。

```sh
.venv/bin/python -m pytest -q tests/test_runtime.py tests/test_runtime_recovery.py
```

## 需要现场验收的指标

用业务部门标注的问答与脱敏单据执行 [试点评估](evaluation.md)。在三台独立宿主机上完成 [故障和备份演练](operations.md)，包括失去入口节点、数据库主节点切换、确认写入核对，以及从对象存储备份和 WAL 恢复。**5 分钟恢复新请求、RPO 15 分钟、RTO 4 小时**为待验收目标。Cloud 使用的可控模型与合成单据不能推导企业模型准确率或机房恢复时间。
