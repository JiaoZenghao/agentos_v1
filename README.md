# 企业 AgentOS 工作台

基于开源 Agno 3.3.0 的中文工作台。员工可以在自己的工作区上传资料、提问并打开引用原件；复核员可以校对单证字段并导出确认结果。管理员可以发布配置、回滚版本、管理模型配额，并通过运行与审计记录追溯操作。

## 在 Codex Cloud 开发

使用当前项目的 checkout。Cloud 镜像需要 uv、Node.js 26.x、npm、curl、FFmpeg 和 Tesseract。首次安装时会校验中英文 OCR 语言文件的 SHA-256。

```sh
cd /workspace/agentos_v1
export UV_CACHE_DIR="$PWD/.data/uv-cache"
./scripts/cloud-install.sh
uv run --locked python scripts/cloud-dev.py
```

打开本机的 3000 端口。启动器在回环地址启动 Next.js、平台 API、Agno Runtime 和后台 Worker，运行 Alembic 迁移，并在退出时关闭整组进程。业务数据和原件保存在忽略提交的 `.data/` 下。此模式使用 SQLite、本地对象目录和确定性的 Agno 模型，适合在没有企业凭证时开发。问答会摘录证据，单证模型识别带标签的字段。

1. 在 **文档库** 上传一份制度，等状态变为已入库。在 **知识问答** 中提问，点击引用查看位置并下载对应版本。
2. 在 **单证复核** 上传文本、PDF 或图片。待后台处理完成后，通过左下角身份菜单切换到复核员，修正字段，确认并导出 JSON。
3. 切换到第二租户 Bob，检查可见资料。切换到管理员，在 **平台管理** 发布提示词、模型和工具配置，或在 **流程画布** 发布并试运行带人审的知识问答流程。

可用这段合成单据体验复核，也可以上传实际的脱敏样本。

```text
单据编号：INV-835
供应商：北海贸易
日期：2026-08-17
金额：260.00
币种：CNY
```

## Python 与依赖

`.python-version` 固定开发解释器，`pyproject.toml` 声明运行依赖和 `dev` 开发组，`uv.lock` 锁定各平台的解析结果。项目已在 uv 0.13.9 验证。从仓库根目录运行 `uv sync --locked --managed-python` 即可创建或更新开发环境，缺少指定解释器时 uv 会自动下载。只安装运行依赖使用 `uv sync --locked --managed-python --no-dev`。

添加运行依赖用 `uv add 包名`，添加测试工具用 `uv add --dev 包名`，升级某个依赖用 `uv lock --upgrade-package 包名`。将依赖声明和更新后的锁文件一并提交。

## 验证当前 checkout

在另一个终端执行。HTTP 冒烟会创建带唯一标识的合成样本，测试两个部门的权限、文档引用、断线续读、重复提交、审批和导出。

```sh
uv run --locked pytest -q
uv run --locked python scripts/smoke.py
npm --prefix web run typecheck
NEXT_DIST_DIR=.next-build NEXT_TELEMETRY_DISABLED=1 npm --prefix web run build
```

使用 PostgreSQL、Redis、S3 协议服务和持久 Agno 队列时，运行 `docker compose up -d --build`。两个启动方式默认占用同一 Web 端口；同时使用时可给 Compose 设置 `WEB_PORT=3300`。生产部署需要独立的企业身份源、模型网关、对象存储以及三节点集群。

## 设计、部署与验收

| 文档 | 内容 |
|---|---|
| [架构与边界](docs/architecture.md) | 数据归属、权限与发布版本、持久队列、流式恢复和部署选择 |
| [部署与恢复](docs/operations.md) | Compose、K3s/Helm、CloudNativePG、Redis Sentinel、备份与故障演练 |
| [模型与配额](docs/models.md) | 模型目录、数据分级、工作区白名单与计价 |
| [受管 MCP](docs/mcp.md) | 使用受限工具查询调用者有权访问的知识 |
| [试点评估](docs/evaluation.md) | Recall@5、引用正确率、字段准确率和人工修改率 |
| [验证记录](docs/verification.md) | 已运行的检查、测试依赖及上线前需要现场验证的项目 |

数字员工、私人笔记、带引用草稿及 Markdown 导出位于 **笔记本**。在 **流程画布** 可设置定时运行，暂停或恢复计划。用企业身份接入时，参阅 [成员配置](docs/access.md)。

## 软件工厂

用 GitHub Issues 和 Projects 接收需求，在 Codex Cloud 中按 pstack 执行开发与验证。GitHub Actions 运行交付检查，生成带提交 SHA 的发布候选。[软件工厂操作手册](docs/software-factory.md)

## 项目协作与 GitHub CI

在 **项目协作** 创建工作区共享项目并拆分任务。成员可认领任务，再更新进度或释放；管理员可协助更新状态。并发修改时，工作台会读取较新的任务版本。

GitHub Actions 在提交和拉取请求时运行 Python 测试、数据库迁移检查、TypeScript 检查与 Next.js 生产构建。独立的 Compose 作业使用 PostgreSQL、Redis 与 S3 兼容存储执行 HTTP 冒烟和数据库权限验证。

## 内部试点

- **实验分析**：上传包含列名的 UTF-8 CSV，查看各列的数字、文本和缺失值计数，以及数值的最小值、平均值和最大值。下载 JSON 后可作为实验报告发布。
- **分镜视频**：按镜头分行输入脚本，生成带镜头文字的 MP4，在工作台播放或下载。渲染使用本地 FFmpeg。
- **工作区市场**：管理员按名称和版本发布文件，当前工作区成员可下载。可用实验报告或分镜视频验证从制作到分发的流程。
- **流程画布**：计划支持固定间隔或带 IANA 时区的五段 Cron。例如工作日上海时间 09:00 使用 `0 9 * * 1-5` 和 `Asia/Shanghai`。
- **平台管理**：管理员可按发布版本开放项目列表与项目任务查询工具。参阅[受管 MCP](docs/mcp.md)。
- **单证复核**：配置企业接口后，审批会触发后台投递。详情页提供外部单号、对账和重试入口。参阅[ERP 回写协议](docs/erp.md)。
