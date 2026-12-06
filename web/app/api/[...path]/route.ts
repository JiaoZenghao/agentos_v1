import type { NextRequest } from "next/server";

type Route = { params: Promise<{ path: string[] }> };

async function proxy(request: NextRequest, route: Route) {
  const { path } = await route.params;
  if (
    path.some(
      (part) =>
        !/^[a-zA-Z0-9._~-]+$/.test(part) || part === "." || part === "..",
    )
  ) {
    return new Response(null, { status: 400 });
  }
  const target = new URL(
    "/api/" + path.map(encodeURIComponent).join("/"),
    process.env.PLATFORM_API_URL || "http://127.0.0.1:8100",
  );
  target.search = request.nextUrl.search;
  const headers = new Headers();
  const requestHeaders = [
    "authorization",
    "content-type",
    "idempotency-key",
    "last-event-id",
    "x-workspace-id",
  ];
  const mcp = path.length === 1 && path[0] === "mcp";
  if (mcp)
    requestHeaders.push(
      "accept",
      "origin",
      "mcp-protocol-version",
      "mcp-session-id",
    );
  for (const name of requestHeaders) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  try {
    const init: RequestInit & { duplex: "half" } = {
      method: request.method,
      headers,
      body: request.body,
      duplex: "half",
      cache: "no-store",
      redirect: "error",
      signal: request.signal,
    };
    const upstream = await fetch(target, init);
    const responseHeaders = new Headers({
      "cache-control": "no-store",
      "x-accel-buffering": "no",
      "x-content-type-options": "nosniff",
    });
    for (const name of [
      "content-type",
      "content-disposition",
      "retry-after",
      "www-authenticate",
      "mcp-session-id",
      "mcp-protocol-version",
    ]) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    return new Response(upstream.body, {
      status: upstream.status,
      headers: responseHeaders,
    });
  } catch {
    return Response.json(
      { detail: "无法连接平台服务，请稍后重试。" },
      { status: 502 },
    );
  }
}
export const dynamic = "force-dynamic";
export {
  proxy as GET,
  proxy as POST,
  proxy as PUT,
  proxy as PATCH,
  proxy as DELETE,
};
