# AgentOS 软件工厂

GitHub Issues 保存需求与验收条件。GitHub Projects 看板展示交付状态。代码走 Git 分支与 PR，由 GitHub Actions 验证。Codex Cloud 提供开发环境，pstack 提供设计、实现、排查、评审与交付的工作方法。

```mermaid
flowchart LR
  issue[GitHub Issue] --> board[GitHub Projects]
  board --> cloud[Codex Cloud · pstack]
  cloud --> pr[分支与 PR]
  pr --> ci[Actions 测试与冒烟]
  ci --> main[main]
  main --> rc[版本候选与校验和]
  rc --> release[GitHub Release]
  release --> deploy[按环境审批部署]
  deploy --> issue
```

## 接收与开发

1. 在仓库创建功能或缺陷 Issue，写出用户目标、复现条件、可观察结果和涉及的权限或迁移。用项目的 `Todo`、`In Progress`、`Done` 跟踪进度。开始执行时将卡片移至 `In Progress`。
2. 在 Codex Cloud 选中 `JiaoZenghao/agentos_v1` 的 `main`。把 Issue 链接交给 Codex。任务使用当前隔离 checkout，先运行下面的安装命令。
3. 从最新 `main` 创建短分支。读固定版本的 pstack 入口和相应 playbook。实现前确认数据归属、接口与验证入口。功能用 Feature，缺陷用 Bug fix，跨模块交付用 Figure it out。评审用 Deslop、Opening a PR 与 Babysit。
4. 写好真实验收证据后打开 PR。在描述中另起一行写 `Closes #N`。Actions 会核对 Issue 并运行应用检查。根据触发的检查修复具体问题，复查同一 PR 的最新提交。合并完成后由 GitHub 关闭关联 Issue，已配置的看板工作流可更新状态。

```bash
./scripts/cloud-install.sh
pstack_dir=$(./scripts/install-pstack.sh)
cat "$pstack_dir/pstack/skills/poteto-mode/SKILL.md"
uv run --locked python scripts/cloud-dev.py
```

在另一个终端执行 `uv run --locked pytest -q`、`npm --prefix web run typecheck` 和 `uv run --locked python scripts/smoke.py`。需要检验持久任务或租户权限时，用 Compose 和 [故障验证记录](verification.md)。Actions 用独立运行器从空库迁移、构建全部镜像，并从真实 Web、API 与 Worker 执行业务冒烟。

pstack 上游内容按提交锁定，由脚本安装到忽略提交的 `.data/pstack/`。Codex 读取这些 playbook，使用自身的工具执行验证与 GitHub 操作。Cursor 的模型选择和 slash 命令运行机制由 Cursor 自己提供。

## 绑定私有 GitHub Project

交付看板为 [交付看板（Project 6）](https://github.com/users/JiaoZenghao/projects/6/views/1)。使用 Board 模板，保留默认 `Todo`、`In Progress` 与 `Done`。可添加 `Priority` 与 `Iteration` 字段来排期。看板和仓库保持私有。

使用具备该看板写权限的 GitHub CLI 会话执行。替换 `NUMBER` 为看板 URL 末尾的编号。两条命令可重跑。

```bash
python scripts/github-projects.py setup --repo JiaoZenghao/agentos_v1 --project NUMBER
python scripts/github-projects.py sync --repo JiaoZenghao/agentos_v1 --project NUMBER
```

尚无看板时，`setup --repo JiaoZenghao/agentos_v1 --create-title 'AgentOS Software Factory'` 可以同时创建与绑定。根目录脚本会在回填前先验证看板与仓库的关系。

在看板的 **Workflows** 中启用自动添加并选择 `agentos_v1`。设置新增卡片为 `Todo`，关闭 Issue 或合并 PR 时设置为 `Done`。对已经打开的 [工厂接入 Issue #2](https://github.com/JiaoZenghao/agentos_v1/issues/2) 和 [预生产验收 Issue #4](https://github.com/JiaoZenghao/agentos_v1/issues/4)，可从看板的 **Add item** 手动添加。已有打开的 Issue 和 PR 由同步命令回填。状态转换保留团队对在途工作的判断。

若看板内置工作流无法覆盖所需添加事件，仓库已提供可选的 `Track repository work`。在 **Settings → Secrets and variables → Actions** 配置变量 `GH_PROJECT_URL` 与凭据 `GH_PROJECT_TOKEN`。URL 使用 GitHub 返回的同所有者私有看板地址。为自动化凭据授予该项目写入和此私有仓库读取所需权限。优先使用 GitHub 原生看板工作流，避免维护额外凭据。个人项目的权限可在 GitHub 设置中授予，仓库默认 `GITHUB_TOKEN` 的权限范围只覆盖仓库。在当前 Codex 会话，连接器对 Projects API 返回 403。

## 审核与合并

打开 PR 后等本次提交的 **Linked delivery issue**、**Backend and web** 以及 **PostgreSQL, Redis and S3 smoke** 完成。评审权限、数据库迁移和生产回滚的影响。完成评审后合并，保持 `main` 可启动。Dependabot 定期提交 Python、npm 和 Actions 依赖更新，沿用应用测试及人工评审。

仓库支持规则集时，在 GitHub 设置中要求通过 PR 合并和上述检查，限制直接推送和强推，并按团队人数设置评审人。当前私有仓库的规则集 API 返回套餐限制，检查已运行，但是否强制由 GitHub 套餐和仓库设置决定。

## 构建、发布和回滚

在 GitHub Actions 选择 **AgentOS release**，从 `main` 运行。版本填写 `major.minor.patch`，例如 `0.1.0`。默认 `publish=false`，可下载候选。流水线复用 CI 并打包实际通过冒烟的 Linux amd64 镜像，产物包含平台镜像、Web 镜像、`manifest.json` 和 `SHA256SUMS`。清单记录来源提交与镜像 ID。

```bash
sha256sum --check --strict SHA256SUMS
jq '.commit, .images[] | .' manifest.json
docker load -i agentos-platform.tar.gz
docker load -i agentos-web.tar.gz
```

发布负责人确认版本和候选 SHA 后，可在 GitHub Actions 以 `publish=true` 运行。流水线先暂存为 GitHub Release 草稿，核对已上传文件的摘要，再建立版本标签并发布。上传中断后，在同一提交上重跑该工作流。草稿继续使用原候选，候选产物保留七天。向企业镜像仓推送或部署到集群时，使用目标环境审批与凭据，记录实际的镜像摘要、迁移版本与目标环境。将批准的镜像摘要填入 Helm values 并用 [部署与恢复手册](operations.md) 验证服务和权限。

回滚应用时，切换到上一个通过验证的镜像摘要并重跑业务冒烟。迁移涉及数据格式时，先查兼容性和备份状态，再选用前向修复或批准的恢复计划。发生故障后，在 Issue 记录受影响版本、时间、根因和对应修复。现场部署、密钥、集群审批和备份恢复依赖目标环境。
