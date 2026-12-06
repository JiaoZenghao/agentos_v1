# 企业 AgentOS 的运行边界

工作台按部门授权。资料、会话、单证、审批和配额都有工作区归属。浏览器只连接工作台；模型凭证和 Agno 内部签名密钥留在服务端。

```mermaid
flowchart LR
  browser[浏览器] --> ingress[企业 Ingress]
  ingress --> web[Next.js 工作台]
  web --> api[FastAPI 平台]
  api --> identity[企业 OIDC]
  api --> pg[(平台 PostgreSQL + pgvector)]
  api --> storage[(企业 S3)]
  worker[文档与问答 Worker] --> storage
  worker --> pg
  worker --> runtime[Agno AgentOS]
  api --> runtime
  runtime --> agnodb[(Agno PostgreSQL)]
  runtime --> redis[Redis / Sentinel]
  runtime --> model[内网 LiteLLM 兼容网关]
  worker --> embed[向量与重排服务]
```

## 身份、授权与持久化

OIDC access token 提供身份。平台从受控成员表解析部门、工作区与角色。客户端传入的工作区只能用于选择已授权的成员关系。平台按资源检查访问权限，PostgreSQL 对业务表实施行级安全。使用独立的迁移、API、Worker 和 Agno 数据库角色。SQLite 开发模式执行应用层授权。

检索先计算用户可见的知识库与文档，再从已生效的版本取块。上传新版本不会覆盖原件。索引 Worker 在一笔事务里写入全部块并切换活动版本。问答任务会保存首次选中的证据。重试沿用相同的版本与引用；原权限失效时清除可重放的敏感事件并终止任务。引用包含文档 ID、版本、页或段落及原文，下载时再次检查访问权限。中文检索使用字词片段与 BM25，在配置嵌入接口时融合 pgvector 结果，并可调用重排服务。首期使用精确召回，适合先用试点语料测量召回率及内存开销。

## 一个运行经过哪两个队列

平台任务表保存业务状态，例如文档等待索引、单证进入复核、用户取消问答。Worker 通过租约领取任务，只有当前租约持有者可以提交结果。对象存储中的原件按内容寻址。平台 Worker 从已授权的对象读取正文，解析出文本或证据片段，再交给 Agno。数据库、原件和模型网关均须满足对应数据分级的访问与保留要求。

Agno 持久队列保存模型运行的接受状态、原生运行 ID 和结果。使用 PostgreSQL 时，Worker 将稳定的会话及幂等键传给内部 AgentOS。Redis 提供跨副本的事件续流与取消。面向浏览器的业务事件另存在平台数据库，使工作台可按 `Last-Event-ID` 重连，也可读取最终快照。离线模式通过相同的 HTTP 服务调用 Agno，平台任务保存在 SQLite。

单证校验编号、供应商、日期、金额和币种。人工确认在同一事务里保存修订字段、导出台账及审计。试点交付 JSON 导出。接 ERP 时应让外部系统接受业务幂等键，并处理超时后状态未知的回写，再开放对外写入。

## 发布与工作流

平台发布快照包含提示词、模型别名、知识库范围和工具白名单。每个接受的运行保存其版本和配置。管理员切回历史版本会改变后续运行；已接受任务继续使用自身快照。实际模型组件通过稳定的 Agno ID 注册。滚动升级需要保留兼容旧任务的服务，直至队列排空。

画布保存节点、连线、分支和坐标。发布时检查节点类型、入口、可达性、出边及无环条件。试运行按节点保存进度。人审是显式状态，复核请求必须对应当前待审节点。用户可用已发布流程创建定期任务。图的执行权限继承发起人的工作区与知识范围。

## 技术选型与生产边界

| 组件 | 选择与原因 |
|---|---|
| 工作台 | Next.js、TypeScript、Radix UI 组件与 React Flow，共享身份、同源 API 转发和 SSE 渲染。聊天与引用交互在本仓库实现。 |
| 平台与运行时 | Python 3.12、FastAPI、Pydantic、SQLAlchemy 2 与 Alembic。Agno 负责 Agent、Workflow 与模型运行。业务授权与复核由平台控制。 |
| 文档 | PyMuPDF、python-docx、openpyxl 与 Tesseract。扫描件使用 CPU 和已校验的中英文语言包。与附件建议的 PaddleOCR 的准确率差异需要用本企业单据比较。 |
| 模型 | 服务端注册的 LiteLLM 兼容接口支持企业推理网关。可在独立推理节点部署 vLLM；三台业务 CPU 节点负责应用、任务及持久化。 |
| 高可用 | 三节点 K3s、CloudNativePG 一主两备、Redis Sentinel 和企业 S3。应用和运行时可独立扩容。Prometheus 指标、Grafana 面板和可选 OTLP 链路用于定位积压、失败和延迟。 |

容量、节点故障恢复、对象存储恢复与知识准确率需要独立验收。单机上运行多个进程可以检验任务接管语义。机房级 RPO、RTO 和失去单节点后的吞吐量需要真实故障域和备份。

生产网关可以直接使用企业现有的 LiteLLM Proxy。在需要自建时，在网关配置中注册稳定名称，例如下例中的 `qwen-on-prem`。将上游 URL 和凭证绑定到网关进程，再执行 `litellm --config /etc/litellm/config.yaml`。平台模型目录的 `model` 与网关的 `model_name` 相同。对敏感路由使用独立的内网出口规则。

```yaml
model_list:
  - model_name: qwen-on-prem
    litellm_params:
      model: openai/Qwen/Qwen3-8B
      api_base: os.environ/INTERNAL_VLLM_BASE_URL
      api_key: os.environ/INTERNAL_VLLM_KEY
general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY
```

为运行时创建权限仅含指定模型的网关密钥，设置 `MODEL_BASE_URL` 和 `MODEL_API_KEY`。将 BGE-M3 的 OpenAI 兼容 embeddings 接口和 BGE reranker 的完整重排 URL 单独绑定到检索进程。试点前验证真实模型上下文长度、结构化输出、向量维度、响应格式与成本。

Agno 采用 Apache-2.0。已锁定的 PyMuPDF 包声明 AGPL-3.0 或 Artifex 商业许可。企业分发或对外提供服务前，应按实际使用方式确认文档解析组件的许可安排。
