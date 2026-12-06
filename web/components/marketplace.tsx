"use client";

import { type FormEvent, useState } from "react";
import { Download, Plus } from "lucide-react";
import { Api, message, useResource, when } from "../lib/api";
import type { Me } from "../lib/types";
import { Empty, Notice } from "./common";
import { Button } from "./ui/button";
import "./marketplace.css";

type Release = {
  id: string;
  name: string;
  version: string;
  description: string;
  filename: string;
  size: number;
  published_by: string;
  published_at: string;
};

const endpoint = "/api/marketplace";

export function Marketplace({ api, me }: { api: Api; me: Me }) {
  const releases = useResource<Release[]>(api, endpoint);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  const [downloading, setDownloading] = useState("");

  async function download(release: Release) {
    setError("");
    setDownloading(release.id);
    try {
      await api.download(endpoint + "/" + release.id + "/download", release.filename);
    } catch (err) {
      setError(message(err));
    } finally {
      setDownloading("");
    }
  }

  return (
    <section className="marketplace">
      <div className="toolbar">
        <h2>工作区资源市场</h2>
        {me.role === "admin" && (
          <Button variant="secondary" aria-expanded={adding} onClick={() => setAdding(!adding)}>
            <Plus size={16} /> 发布资源
          </Button>
        )}
      </div>
      {adding && me.role === "admin" && (
        <PublishForm api={api} onPublished={() => { setAdding(false); releases.refresh(); }} />
      )}
      <Notice text={error || releases.error} />
      {releases.data?.length ? (
        <ul className="marketplace-list">
          {releases.data.map((release) => (
            <li key={release.id} className="panel marketplace-item">
              <div>
                <h3>{release.name} <small>{release.version}</small></h3>
                {release.description && <p>{release.description}</p>}
                <p>{release.filename} · {Math.ceil(release.size / 1024)} KB</p>
                <small>{release.published_by} 发布于 {when(release.published_at)}</small>
              </div>
              <Button variant="secondary" disabled={!!downloading} onClick={() => download(release)}>
                <Download size={16} /> {downloading === release.id ? "正在下载…" : "下载文件"}
              </Button>
            </li>
          ))}
        </ul>
      ) : !releases.error && (
        <Empty>{releases.data ? "当前工作区还没有已发布资源。" : "正在读取资源…"}</Empty>
      )}
    </section>
  );
}

function PublishForm({ api, onPublished }: { api: Api; onPublished: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await api.request(endpoint, { method: "POST", body: form });
      onPublished();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="panel field-form" onSubmit={submit}>
      <label>资源名称<input name="name" maxLength={120} required /></label>
      <label>版本号<input name="version" maxLength={64} placeholder="例如 1.0.0" required /></label>
      <label>版本说明（可选）<textarea name="description" maxLength={4000} rows={2} /></label>
      <label>资源文件<input name="file" type="file" required /></label>
      <Notice text={error} />
      <Button disabled={busy}>{busy ? "正在发布…" : "发布到工作区"}</Button>
    </form>
  );
}
