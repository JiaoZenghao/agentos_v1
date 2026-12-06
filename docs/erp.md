# 已审批单证的 ERP 回写

为平台 API 和 Worker 配置相同的 `ERP_TENANT_ID`、`ERP_WORKSPACE_ID` 和 `ERP_BASE_URL`。每组进程绑定一个租户的一个工作区。Worker 使用可选的 `ERP_TOKEN` 发送 Bearer 凭据。服务端使用 HTTPS，本地测试可使用回环 HTTP。地址中不能包含凭据、查询参数或片段。Compose 或 Helm 部署时通过环境覆盖和 Secret 注入这些值。

在已配置的工作区，确认复核会在同一个数据库事务中保存审批快照并排队。既有单据或配置前审批的单据，需要复核员或管理员在单证详情中点击“回写已审批单据”。更换 ERP 地址后，已有投递仍绑定原地址，须先完成原系统对账。

## 适配器协议

Worker 向 `{ERP_BASE_URL}/vouchers/{voucher_id}` 发送 PUT，携带 `Idempotency-Key: {voucher_id}`。请求 JSON 使用导出的审批快照，包括 `voucher_id`、`filename`、`fields` 和 `reviewed_by`。ERP 应对相同单证 ID 和相同快照返回已有记录，对不一致请求拒绝覆盖。

ERP 成功时返回 HTTP 200 或 201，以及包含 `voucher_id`、完整审批 `fields` 和非空字符串 `reference` 的 JSON。同一路径 GET 返回 ERP 实际记录，查无记录时返回 404。字段比较保留类型和金额字符串精度。异步受理、超时、异常响应和丢失回执均进入待确认状态。

复核员或管理员在详情中点击“查询 ERP 并对账”。匹配的记录转为成功，并显示 ERP 单号。GET 明确返回 404 后可以重新提交相同幂等键。字段不一致时，请先在 ERP 核对记录，再执行对账。Worker 退出后，在途请求最多显示处理中一分钟，之后可继续对账。管理审计记录保留请求和处理结果。
