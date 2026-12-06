"use client";

import { type FormEvent, useState } from "react";
import { Download } from "lucide-react";
import { Api, message } from "../lib/api";
import { Notice } from "./common";
import { Button } from "./ui/button";
import "./experiments.css";

type ColumnSummary = {
  name: string;
  numeric_count: number;
  missing_count: number;
  text_count: number;
  minimum: number | null;
  mean: number | null;
  maximum: number | null;
};

type Summary = { row_count: number; columns: ColumnSummary[] };

export function Experiments({ api }: { api: Api }) {
  const [file, setFile] = useState<File>();
  const [report, setReport] = useState<Summary>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function analyze(event: FormEvent) {
    event.preventDefault();
    if (!file || busy) return;
    setError("");
    setReport(undefined);
    if (file.size > 1024 * 1024) {
      setError("CSV 文件最大为 1 MiB。");
      return;
    }
    setBusy(true);
    try {
      const body = new FormData();
      body.set("file", file);
      const response = await api.request("/api/experiments/analyze", { method: "POST", body });
      setReport(await response.json());
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  function download() {
    if (!report || !file) return;
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = file.name.replace(/\.csv$/i, "") + "-分析.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <section>
      <form className="panel field-form" onSubmit={analyze}>
        <label>
          实验数据（CSV）
          <input
            type="file"
            accept=".csv,text/csv"
            required
            disabled={busy}
            aria-describedby="experiment-limits"
            onChange={(e) => {
              setFile(e.target.files?.[0]);
              setReport(undefined);
              setError("");
            }}
          />
        </label>
        <small id="experiment-limits">使用 UTF-8 编码，首行为列名。最多 1 MiB、10,000 行数据、64 列。</small>
        <Notice text={error} />
        <Button disabled={!file || busy}>{busy ? "正在分析…" : "分析数据"}</Button>
      </form>
      {report && (
        <section className="panel">
          <div className="toolbar">
            <h2>分析结果 · {report.row_count} 行</h2>
            <Button variant="secondary" onClick={download}><Download size={16} />下载 JSON</Button>
          </div>
          <div className="experiment-table">
            <table>
              <caption>按列统计，最小值、均值与最大值仅基于数值单元格。</caption>
              <thead>
                <tr>{["列名", "数值", "空值", "文本", "最小值", "均值", "最大值"].map((s) => <th scope="col" key={s}>{s}</th>)}</tr>
              </thead>
              <tbody>
                {report.columns.map((column) => (
                  <tr key={column.name}>
                    <th scope="row">{column.name}</th>
                    <td>{column.numeric_count}</td><td>{column.missing_count}</td><td>{column.text_count}</td>
                    <td>{column.minimum ?? "—"}</td><td>{column.mean ?? "—"}</td><td>{column.maximum ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </section>
  );
}
