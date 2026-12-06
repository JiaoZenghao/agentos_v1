# 配置模型路由与计价

在平台 API、Worker 和 Agno Runtime 设置同一份模型目录。通过 LiteLLM 管理供应商凭证和上游地址。目录中的 `model` 必须与网关登记的模型名称一致。

## 登记两个模型

将以下数组设为 `MODEL_CATALOG_JSON`。每个 `alias` 只能出现一次。`data_class` 表示运营方核准该路由可处理的数据。将 `internal` 指向企业内网推理服务，并核对网关的实际后端及故障转移策略。

```json
[
  {
    "alias": "default",
    "provider": "enterprise",
    "model": "qwen-on-prem",
    "data_class": "internal",
    "price_version": "2026-12-CNY",
    "input_per_million": "0.60",
    "output_per_million": "1.20",
    "monthly_run_limit": 500
  },
  {
    "alias": "standard-chat",
    "provider": "vendor",
    "model": "external-chat",
    "data_class": "standard"
  }
]
```

`monthly_run_limit` 限制每个工作区在 UTC 自然月内提交到该别名的运行数。工作区管理员可另设总运行上限。任一上限耗尽时，提交返回 HTTP 429。

按人民币填写每百万输入和输出 Token 的单价，最多六位小数。成对提供价格，并为这组价格指定 `price_version`。省略价格时运行仍然记录 Token，用量报告将费用留空。金额基于运行时报告的用量，供内部核算使用。

## 授权工作区

将以下数组设为 `WORKSPACE_MODEL_POLICY_JSON`。工作区使用企业身份绑定的租户和工作区 ID。

```json
[
  {"tenant_id":"acme","workspace_id":"finance","data_class":"internal","aliases":["default"]},
  {"tenant_id":"contoso","workspace_id":"operations","data_class":"standard","aliases":["default","standard-chat"]}
]
```

敏感工作区使用 `internal`，系统只准入目录中同等级的路由。`standard` 工作区可以使用白名单中的任一路由。空白名单关闭该工作区的模型访问。缺少工作区规则时，系统只准入 `MODEL_ALIAS` 指定的内网别名，其默认值为 `default`。缺少可用别名时返回 HTTP 403。

保留单模型部署时，省略两个 JSON 设置，使用 `MODEL_ALIAS` 指定内网网关别名。旧部署可继续用 `PRICE_VERSION` 标记价格版本。

## 发布与核对用量

1. 重新部署读取这些设置的服务。
2. 在企业工作台的 **平台管理 → 发布版本** 选择模型。平台从 `GET /api/admin/models` 取得当前工作区可用的目录。
3. 提交一次运行。在 **运行记录** 中核对模型别名、发布版本和 Token。`GET /api/runs` 还提供准入时保存的 `model_snapshot`、价格版本以及完成时计算的 `cost_cny`。
4. 以工作区管理员访问 `GET /api/admin/usage`。`metered_cost_cny` 汇总已记录的费用，`priced_runs` 表示有费用数据的运行数。迁移前创建的运行保留原始价格版本，新字段为空。

平台在发布、重新激活以及接收新运行时检查当前授权。对已撤销的模型，回滚旧配置或继续提交新运行均返回 HTTP 403。
