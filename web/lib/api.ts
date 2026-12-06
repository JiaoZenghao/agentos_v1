"use client";
import { useCallback, useEffect, useState } from "react";

export class Api {
  constructor(
    private token: string,
    private workspace = "",
  ) {}
  async request(path: string, options: RequestInit = {}) {
    if (!path.startsWith("/api/") || !/^[\w./?=&%~-]+$/.test(path))
      throw new Error("无效的 API 路径");
    const headers = new Headers(options.headers);
    headers.set("authorization", "Bearer " + this.token);
    if (this.workspace) headers.set("x-workspace-id", this.workspace);
    const r = await fetch(path, { ...options, headers, cache: "no-store" });
    if (!r.ok) {
      const detail = (await r.json().catch(() => ({}))).detail;
      throw new Error(
        typeof detail === "string" ? detail : "请求失败（" + r.status + "）",
      );
    }
    return r;
  }
  async get<T>(path: string, signal?: AbortSignal): Promise<T> {
    return (await this.request(path, { signal })).json();
  }
  async send<T>(path: string, data: unknown, method = "POST"): Promise<T> {
    return (
      await this.request(path, {
        method,
        headers: { "content-type": "application/json" },
        body: JSON.stringify(data),
      })
    ).json();
  }
  async download(path: string, filename: string) {
    const url = URL.createObjectURL(await (await this.request(path)).blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
export function useResource<T>(api: Api, path: string, interval = 0) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [revision, update] = useState(0);
  const refresh = useCallback(() => update((r) => r + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const value = await api.get<T>(path, controller.signal);
        if (!controller.signal.aborted) {
          setData(value);
          setError("");
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      } finally {
        if (interval && !controller.signal.aborted)
          timer = setTimeout(load, interval);
      }
    };
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [api, path, revision, interval]);
  return { data, error, refresh };
}
export const message = (e: unknown) =>
  e instanceof Error ? e.message : "操作失败，请重试。";
export function when(value?: string) {
  if (!value) return "—";
  const date = new Date(
    /[zZ]$|[+-]\d\d:\d\d$/.test(value) ? value : value + "Z",
  );
  return Number.isNaN(+date)
    ? value
    : date.toLocaleString("zh-CN", {
        hour12: false,
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
}
