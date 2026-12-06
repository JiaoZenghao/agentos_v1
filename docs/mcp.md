# 通过 MCP 检索知识库与查询项目

企业 Agent 客户端通过平台的 `POST /api/mcp` 使用 Streamable HTTP。工具 `knowledge.search` 返回当前发布版本、知识库及文档权限共同允许的证据。客户端可以回到平台凭相同用户身份下载引用原件。单次成功调用占用一次工作区运行配额，其运行 ID 可用于查询审计。接口使用官方 Python MCP SDK 1.30.0。

将平台服务端的 `MCP_ALLOWED_HOSTS` 配成 API 实际收到的 Host。Ingress 直连 API 时通常是企业域名。由 Next.js 代理时使用其 `PLATFORM_API_URL` 对应的上游地址，例如 Compose 的 `api:8100` 或 Helm 的 `<release>-api:8100`。本地默认允许 `localhost` 和 `127.0.0.1`。浏览器客户端还需在 `MCP_ALLOWED_ORIGINS` 中填写其完整 Origin。多项配置以逗号分隔。命令行客户端通过企业 OIDC 获取平台访问令牌，将令牌放到本机环境变量 `AGENTOS_TOKEN`，生产连接使用 HTTPS。

以下客户端可在项目的 Python 环境中运行。设置 `AGENTOS_MCP_URL` 指向平台入口，例如本机 Compose 的 `http://127.0.0.1:3000/api/mcp`。本机演示启用时可用 `AGENTOS_TOKEN=dev-alice` 验证。

```python
import asyncio
import os

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    headers = {"Authorization": "Bearer " + os.environ["AGENTOS_TOKEN"]}
    async with httpx.AsyncClient(headers=headers) as http:
        async with streamable_http_client(os.environ["AGENTOS_MCP_URL"], http_client=http) as (rx, tx, _):
            async with ClientSession(rx, tx) as client:
                await client.initialize()
                tools = await client.list_tools()
                if any(tool.name == "knowledge.search" for tool in tools.tools):
                    result = await client.call_tool("knowledge.search", {"query": "报销标准"})
                    print(result.content if result.isError else result.structuredContent)


asyncio.run(main())
```

可选参数 `knowledge_id` 进一步限定到可见知识库。多工作区成员可在请求头 `X-Workspace-Id` 指定已加入的工作区。管理员在发布版本中移除 `knowledge.search` 后，工具列表和实际调用都立即使用新的限制。接口只实现静态注册的只读工具，当前不接受自定义工具地址或凭据。


管理员可在「平台管理」的允许工具中勾选并发布 `projects.list` 和 `projects.tasks`。前者列出当前工作区的共享项目，后者需要参数 `project_id`，返回该项目的任务、认领人和进度。两个工具均支持 `limit`（1 至 100，默认 20）与 `offset` 分页。成功响应包含 `items` 和审计关联字段 `run_id`。已有发布版本继续使用各自的工具白名单。

```python
page = await client.call_tool("projects.list", {"limit": 10})
project = page.structuredContent["items"][0]
tasks = await client.call_tool("projects.tasks", {"project_id": project["id"]})
```
