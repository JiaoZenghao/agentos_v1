# 部署与恢复企业 AgentOS

## 在开发机启动 Compose

在仓库根目录运行以下命令。需要支持 BuildKit 的 Docker 和 Compose v2。

```sh
docker compose up -d --build
docker compose ps -a
```

在本机打开 `http://127.0.0.1:3000`。端口已被占用时，在第一条命令前设置 `WEB_PORT=3300`。界面提供演示身份和确定性模型。PostgreSQL、Redis、SeaweedFS、API 和 Agno 仅供 Compose 网络内访问。演示凭据随代码公开，生产部署使用下面的 Helm 配置。

`migrate` 应退出为 0。它以迁移角色执行平台 Alembic 和 Agno schema 迁移。`bucket` 应退出为 0，它创建开发用 S3 bucket。`runtime` 和 `api` 应显示 healthy。通过工作台上传文件并查询处理结果，验证 worker、对象存储和运行时。

在使用企业代理 CA 的 Cloud 中，先用同一 CA 分别构建两个镜像，再启动服务。选择信任链完整的本机 CA bundle。每次构建仅挂载公开 CA 证书。

```sh
docker build --secret id=cloud_ca,src=/etc/ssl/certs/ca-certificates.crt -t agentos-platform:dev .
docker build --secret id=cloud_ca,src=/etc/ssl/certs/ca-certificates.crt -t agentos-web:dev web
docker compose up -d --no-build
```

运行 `docker compose stop` 可暂停服务并保留三个数据卷。重新运行 `docker compose up -d` 可恢复服务。第一次初始化数据库时会执行 `deploy/compose/init.sql`。若它执行失败，检查 `docker compose logs db` 和现有角色后再修复。

## 准备三节点集群

1. 准备分布在三台物理主机上的 K3s server 节点，采用 embedded etcd。配置企业负载均衡、Ingress、TLS、可用的默认 StorageClass 和节点时间同步。预留失去一台节点后的容量。在节点上启用网络策略。
2. 安装 CloudNativePG 1.28、Barman Cloud Plugin（使用兼容的 cert-manager）以及 Spotahome Redis Operator 1.2.4。确认 `Cluster`、`Database`、`RedisFailover` 和 `ObjectStore` CRD 可用。为下列命令创建命名空间 `agentos`。
3. 通过密钥管理系统创建四个 Kubernetes basic-auth Secret。每个 Secret 包含相应的 `username` 以及独立生成的 `password`。创建含 `password` 的 `agentos-redis-auth`。

   | Secret | username |
   |---|---|
   | agentos-db-migrate | agentos_migrate |
   | agentos-db-api | agentos_api |
   | agentos-db-worker | agentos_worker |
   | agentos-db-runtime | agno |

4. 根据节点容量调整 `deploy/infra/postgres.yaml` 和 `redis.yaml` 的 PVC 与资源请求。在测试集群执行：

```sh
kubectl -n agentos apply -f deploy/infra/postgres.yaml -f deploy/infra/redis.yaml
kubectl -n agentos wait --for=condition=Ready cluster/agentos-db --timeout=15m
kubectl -n agentos get pods -o wide
kubectl -n agentos get database agno -o yaml
```

确认三份数据库实例、三份 Redis 和三个 Sentinel 已跨机。核对 `Database/agno` 的 `status.applied`、主库上的 `vector` 版本和两个平台角色的 `rolbypassrls=false`。应用连接 `agentos-db-rw`。同步提交要求至少一份同步备库可用。Redis 服务名为 `rfs-agentos:26379`，运行时通过 Sentinel 查询当前主节点。

## 接入对象存储、身份源和模型网关

创建业务 bucket，开启版本管理并配置异地复制。把单一 bucket 的读写权限授予 API 和 worker，可通过工作负载身份或各自的 S3 凭证绑定。凭证通过环境专用 Secret 注入。网关、身份源和对象存储应使用受信任 TLS。使用内部 CA 时，把企业公开根证书加入镜像或通过 Pod 挂载合并后的 CA bundle。

为工作台注册采用 PKCE 的 OIDC 客户端，登记回调 `https://<内网域名>/auth/callback`。平台验证签名、issuer 和 audience。创建以下仅供对应组件读取的 Opaque Secret。DSN 使用 SQLAlchemy 格式 `postgresql+psycopg://USER:PASSWORD@agentos-db-rw:5432/DB`，对口令里的保留字符进行 URL 编码。配置数据库证书时使用与证书 SAN 匹配的服务地址和 `sslmode=verify-full`。

| Secret | 需要的条目 |
|---|---|
| agentos-migrate | `DATABASE_URL` 使用 agentos_migrate 访问 agentos，`AGNO_DATABASE_URL` 使用 agno 访问独立库 agno |
| agentos-api | `DATABASE_URL` 使用 agentos_api，`RUNTIME_JWT_SECRET`，`OIDC_ISSUER`、`OIDC_JWKS_URL`、`OIDC_AUDIENCE`，S3 和检索配置 |
| agentos-worker | 同一 `DATABASE_URL`，`WORKER_DATABASE_URL` 使用 agentos_worker，`RUNTIME_JWT_SECRET`，S3 和检索配置 |
| agentos-runtime | `AGNO_DATABASE_URL`，`RUNTIME_JWT_SECRET`，`MODEL_BASE_URL`、`MODEL_API_KEY`、`MODEL_ALIAS`，`REDIS_SENTINELS=rfs-agentos:26379`、`REDIS_MASTER=mymaster`、`REDIS_PASSWORD` |
| agentos-web | `OIDC_ISSUER`、`OIDC_CLIENT_ID`、`OIDC_AUDIENCE` 以及按需配置的 `OIDC_SCOPE` |

Helm 将 `MCP_ALLOWED_HOSTS` 设置为工作台向 API 发请求时使用的集群 Service 名称和端口，同时将 `MCP_ALLOWED_ORIGINS` 设置为工作台的 HTTPS 来源。配置多个模型别名时，向 API、worker 和 Agno 注入同一 `MODEL_CATALOG_JSON` 和 `WORKSPACE_MODEL_POLICY_JSON`。

平台、worker 和 Agno 应使用相同的随机 `RUNTIME_JWT_SECRET`，最少 32 字节。把 `MODEL_BASE_URL` 指向授权的 LiteLLM 兼容接口。将 `MODEL_ALIAS` 设置为已发布配置所用的别名。API 与 worker 共用 `S3_ENDPOINT_URL`、`S3_BUCKET` 与区域。启用混合检索时配置 `EMBEDDING_BASE_URL`、`EMBEDDING_MODEL` 和 `EMBEDDING_API_KEY`，向量维度为 1024。重排使用完整的 `RERANK_URL`、`RERANK_MODEL` 和 `RERANK_API_KEY`。

## 发布工作台

使用仓库根目录和 `web/` 作为构建上下文。将验证过的发行镜像推送到企业仓库，以镜像摘要填写 `images.platform` 和 `images.web`。填写内部域名及 TLS Secret。部署前创建所有组件的 Secret，迁移 Job 在 Helm 安装或升级前读取它们。

```sh
helm lint deploy/helm/agentos -f site-values.yaml
helm template agentos deploy/helm/agentos -n agentos -f site-values.yaml
helm upgrade --install agentos deploy/helm/agentos -n agentos -f site-values.yaml --wait --timeout 15m
kubectl -n agentos get deploy,pod,svc,ingress,pdb
```

使用迁移角色在管理 Job 内执行 `python -m backend.membership --subject SUBJECT --tenant TENANT --workspace WORKSPACE --role admin`，将身份源中管理员的 subject 绑定到工作区。其他成员按实际角色配置。登录后验证两个部门的文件、历史问答、运行、复核及下载权限。

Chart 为四类应用进程各部署两个副本。只有工作台接入 Ingress，浏览器通过工作台访问平台 API。入口须允许流式请求并关闭 SSE 响应缓冲。演练一次 Last-Event-ID 重连。升级时先备份数据库，部署向后兼容的 schema，再滚动应用。保留旧任务依赖的组件 ID 至队列排空。回滚应用时使用已验证的原镜像摘要；涉及不兼容 schema 的回滚要使用预先验证的前向修复或恢复计划。

## 监测故障与备份

为平台、worker 和运行时配置内部 `OTEL_EXPORTER_OTLP_ENDPOINT`。开启 Helm 的 `monitoring.enabled` 后，使用 `monitoring.namespace` 与 `monitoring.podLabels` 限定 Prometheus 来源。抓取每个 API Pod 的 8100 端口和 worker Pod 的 9101 端口。结合 Ingress、CNPG、Redis 和模型网关的指标，关注请求失败率、排队时间、过期租约、数据库复制延迟和归档积压。检查每个运行的审计记录。限制链路数据的采集范围与保留时间。

1. 把 `deploy/infra/backup/object-store.yaml` 中的目标 bucket 和地址改为独立故障域的实际值。创建其引用的 S3 Secret。安装 Barman Cloud Plugin 后，先应用 ObjectStore，再合入归档配置。下列补丁替换 `spec.plugins` 列表。已有插件的集群应保留其原有列表项。
2. 执行以下命令，等待首次全量备份完成，检查 `ContinuousArchiving` 条件并在备份端核对 WAL 到达时间。

```sh
kubectl -n agentos apply -f deploy/infra/backup/object-store.yaml
kubectl -n agentos patch cluster agentos-db --type=merge --patch-file deploy/infra/backup/cluster-patch.yaml
kubectl -n agentos apply -f deploy/infra/backup/schedule.yaml
kubectl -n agentos get scheduledbackup,backup
```

3. 在独立测试命名空间创建新 CNPG Cluster。令 `spec.bootstrap.recovery.source` 指向 `spec.externalClusters[].name`，将该外部源的 `plugin.name` 设为 `barman-cloud.cloudnative-pg.io`，参数设为同一个 `barmanObjectName` 和 `serverName=agentos-db`。设置 `recoveryTarget.targetTime` 为业务记录产生后的 UTC 时间。挂载可访问归档的 ObjectStore 和 Secret。将恢复库与同一时间点的对象版本或备份副本组合，启动隔离的 API、worker 和运行时。封闭外部回写，逐笔核对任务状态、引用、单证与导出。记录最近可恢复记录的时间和恢复耗时。[Barman Cloud Plugin 恢复示例](https://github.com/cloudnative-pg/plugin-barman-cloud/blob/v0.9.0/hack/examples/cluster-restore.yaml)
4. 独立备份 K3s etcd snapshot、加密材料、工作台配置与 Secret 的安全引用，并演练恢复。保留对象存储副本和 PostgreSQL WAL 的时间窗应覆盖选定恢复点。

## 演练节点故障

开发机可以先运行 `deploy/validation/sentinel.sh`。该脚本使用已构建的 `agentos-platform:dev` 镜像，在独立 Compose 项目启动三份 Redis 和三个 Sentinel，终止该项目的主库。它验证 Agno 客户端切主后的事件游标和取消操作，退出时清理演练容器。

以下整机演练在授权的三节点预生产集群执行。保存已确认的 `run_id`、事件游标、单据幂等键、对象版本和时间戳。每次仅注入一个故障，集群恢复后再执行下一行。

| 场景 | 验证 |
|---|---|
| 入口节点下线 | 验证负载均衡切换，可提交新请求；用游标继续同一次问答 |
| AgentOS 或 worker 执行中退出 | 以原 ID 查询已接受任务，恢复后到达已完成、待复核或明确失败；重复确认无第二次回写 |
| PostgreSQL 主节点退出 | 核对 `agentos-db-rw` 切主、已确认事务和同步提交阻塞行为，记录实际丢失笔数 |
| Redis 主节点退出 | 通过 Sentinel 查看新主，验证跨副本续流、取消及事件过期后查询最终状态 |
| 单宿主机断电 | 从断电到首次成功新请求计时，目标 5 分钟内；检查剩余容量与隐私权限 |
| 整机房失去 | 计量独立恢复演练的 RPO、RTO，目标分别为 15 分钟和 4 小时；保存真实演练记录 |

## 通过 Actions 部署和回滚

在 GitHub 为 `staging` 和 `production` 建立独立 Environment，限定部署分支为 `main`，为生产配置审批人。按当前套餐可用的保护能力选择审批机制；无法落实生产审批时，只在 staging 配置凭据。每个环境保存专用 Secret `AGENTOS_KUBECONFIG`（原始 kubeconfig YAML），变量 `AGENTOS_NAMESPACE` 和 `AGENTOS_SITE_VALUES`（站点 Helm values YAML，业务凭据引用集群 Secret）。预先建立命名空间。为工作流配置标签为 `agentos-deploy` 的专用临时 Linux runner，允许它访问相应集群和私有镜像仓库，安装 Bash、Git、GH CLI、jq、Docker Buildx 和 Helm 3，并为 Buildx 配置只读镜像认证。

1. 通过 AgentOS release 工作流发布稳定版本。依照发布记录校验 SHA256SUMS，将两个已测试镜像归档导入企业仓库并推送，记录各自的 linux/amd64 单平台 manifest digest。部署前确认迁移向后兼容、备份可恢复。
2. 从 main 手动运行 **AgentOS deployment**，选择环境与 `deploy`，填写版本号和两个 `registry/repository@sha256:…`。作业读取该版本的 Chart，核对 Release manifest、提交和注册表镜像配置摘要，再执行 Helm。已存在的发布在升级失败时由 Helm 自动回滚；首次安装失败会清理安装资源。通过上节的集群检查和业务验证确认部署。
3. 手动恢复时，用 `helm history agentos -n <namespace>` 查找之前成功部署的版本。选择相同环境和 `rollback`，填写状态为 superseded 的正整数 revision。作业等待资源就绪并将 Helm 的结果作为工作流结果。同一环境的操作串行执行。回滚恢复该 revision 的应用清单和镜像；数据库和外部写入依照备份恢复计划单独处理。

回滚到仅支持间隔计划的版本时，保留数据库在已升级的 schema。旧 worker 继续处理间隔计划，Cron 计划保存在独立的队列表中并暂停执行。重新部署支持 Cron 的版本后，worker 会处理每个启用计划的一个已到期时段，再按其时区计算下一次执行时间。若要降级数据库，须先停止所有调度写入并备份；跨过首次支持 Cron 的迁移前，将现有 Cron 计划显式转换为业务确认的间隔计划。
