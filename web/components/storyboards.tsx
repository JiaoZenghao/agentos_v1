"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Api, message } from "../lib/api";
import { Notice } from "./common";
import { Button } from "./ui/button";
import "./storyboards.css";

export function Storyboards({ api }: { api: Api }) {
  const [script, setScript] = useState("");
  const [seconds, setSeconds] = useState(3);
  const [movie, setMovie] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const scenes = script.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  const valid = scenes.length > 0 && scenes.length <= 12 &&
    scenes.every((s) => [...s].length <= 80);
  useEffect(() => () => pending.current?.abort(), [api]);
  useEffect(() => () => { if (movie) URL.revokeObjectURL(movie); }, [movie]);

  async function render(event: FormEvent) {
    event.preventDefault();
    if (!valid || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setMovie("");
    setError("");
    try {
      const response = await api.request("/api/storyboards/render", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ scenes, seconds_per_scene: seconds }),
        signal: controller.signal,
      });
      const blob = await response.blob();
      if (!controller.signal.aborted) setMovie(URL.createObjectURL(blob));
    } catch (e) {
      if (!controller.signal.aborted) setError(message(e));
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }
  return (
    <section className="storyboards">
      <h2>脚本分镜</h2>
      <form className="panel field-form" onSubmit={render}>
        <label>分镜脚本
          <textarea value={script} onChange={(e) => setScript(e.target.value)} rows={5}
            maxLength={1200} required placeholder={"远景：晨光照亮车站，列车驶入。\n近景：乘客收好车票，抬头望向站台。"} />
        </label>
        <p>每行一个镜头，最多 12 个，每个最多 80 字。在行首写「远景：」「近景：」或「对话：」选取构图，省略时使用单人中景。脚本原文会作为字幕。</p>
        <label>每个镜头的时长
          <select value={seconds} onChange={(e) => setSeconds(Number(e.target.value))}>
            {[1, 2, 3, 4, 5].map((v) => <option key={v} value={v}>{v} 秒</option>)}
          </select>
        </label>
        <div className="storyboard-actions">
          <Button disabled={!valid || busy}>{busy ? "正在生成…" : "生成视频"}</Button>
          <span>{scenes.length} 个镜头 · {scenes.length * seconds} 秒</span>
        </div>
        <Notice text={error} />
      </form>
      {movie && <div className="panel storyboard-preview">
        <video controls playsInline preload="metadata" src={movie} aria-label="生成的分镜视频" />
        <Button variant="secondary" asChild><a href={movie} download="分镜.mp4">下载 MP4</a></Button>
      </div>}
    </section>
  );
}
