# 已审批单证的 ERP 回写

为平台 API 和 Worker 配置相同的 `ERP_TENANT_ID`、`ERP_WORKSPACE_ID` 和 `ERP_BASE_URL`。每组进程绑定一个租户的一个工作区。企业部署使用 HTTPS，并可通过 Worker 的 Secret 注入 `ERP_TOKEN` 进行 Bearer 认证。地址须具有合法端口且不得包含凭据、查询参数或片段。地址无效时仍可审批和导出，修正配置后由复核员发起回写。

演示模式（含默认 Compose）仅连接 Worker 回环地址上的测试服务，可使用 HTTP 或 HTTPS。演示请求直接连接该服务，忽略系统代理和 `ERP_TOKEN`。

在已配置的工作区，确认复核会在同一个数据库事务中保存审批快照并排队。既有单据或配置前审批的单据，需要复核员或管理员在单证详情中点击“回写已审批单据”。更换 ERP 地址后，已有投递仍绑定原地址，须先完成原系统对账。

## 适配器协议

Worker 向 `{ERP_BASE_URL}/vouchers/{voucher_id}` 发送 PUT，携带 `Idempotency-Key: {voucher_id}`。请求 JSON 使用导出的审批快照，包括 `voucher_id`、`filename`、`fields` 和 `reviewed_by`。ERP 应对相同单证 ID 和相同快照返回已有记录，对不一致请求拒绝覆盖。

ERP 成功时返回 HTTP 200 或 201，以及包含 `voucher_id`、完整审批 `fields` 和非空字符串 `reference` 的 JSON。同一路径 GET 返回 ERP 实际记录，查无记录时返回 404。字段比较保留类型和金额字符串精度。异步受理、超时、异常响应和丢失回执均进入待确认状态。

复核员或管理员在详情中点击“查询 ERP 并对账”。匹配的记录转为成功，并显示 ERP 单号。GET 明确返回 404 后可以重新提交相同幂等键。字段不一致时，请先在 ERP 核对记录，再执行对账。Worker 退出后，在途请求最多显示处理中一分钟，之后可继续对账。管理审计记录保留请求和处理结果。
