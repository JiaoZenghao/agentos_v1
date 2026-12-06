import { useState } from "react";
import { Layers3, RotateCcw, Save } from "lucide-react";
import { Api, message, useResource, when } from "../lib/api";
import type { Audit, Release, Releases, Usage } from "../lib/types";
import { Button } from "./ui/button";
import { Empty, Notice } from "./common";

const adminTabs = ["发布版本", "配额用量", "审计日志"];
export function Admin({ api }: { api: Api }) {
  const [tab, change] = useState(adminTabs[0]);
  return (
    <>
      <div className="tabs">
        {adminTabs.map((t) => (
          <button aria-pressed={t === tab} key={t} onClick={() => change(t)}>
            {t}
          </button>
        ))}
      </div>
      {tab === adminTabs[0] ? (
        <Versions api={api} />
      ) : tab === adminTabs[1] ? (
        <Quotas api={api} />
      ) : (
        <AuditLog api={api} />
      )}
    </>
  );
}
function Versions({ api }: { api: Api }) {
  const list = useResource<Releases>(api, "/api/admin/releases");
  const active = list.data?.releases.find((r) => r.id === list.data?.active_id);
  const [error, report] = useState("");
  const [busy, wait] = useState(false);
  const activate = async (id: string) => {
    wait(true);
    report("");
    try {
      await api.send("/api/admin/releases/" + id + "/activate", {});
      list.refresh();
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  };
  return (
    <>
      <Notice text={list.error || error} />
      {active && (
        <ReleaseForm
          key={active.id}
          api={api}
          active={active}
          refresh={list.refresh}
        />
      )}
      <section className="block">
        <h2>版本记录</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>版本</th>
                <th>模型</th>
                <th>发布时间</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              {list.data?.releases.map((r) => (
                <tr key={r.id}>
                  <td className="mono">{r.id}</td>
                  <td>{r.model_alias}</td>
                  <td>{r.created_at ? when(r.created_at) : "内置"}</td>
                  <td>
                    {r.id === active?.id ? (
                      <span className="status status-ready">当前版本</span>
                    ) : (
                      <Button
                        variant="ghost"
                        disabled={busy}
                        onClick={() => activate(r.id)}
                      >
                        <RotateCcw size={14} />
                        切换至此版
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
function ReleaseForm({
  api,
  active,
  refresh,
}: {
  api: Api;
  active: Release;
  refresh: () => void;
}) {
  const [prompt, edit] = useState(active.prompt);
  const models = useResource<
    { alias: string; model: string; data_class: string }[]
  >(api, "/api/admin/models");
  const [choice, pick] = useState("");
  const allowed = models.data || [];
  const model =
    [choice, active.model_alias].find((value) =>
      allowed.some((m) => m.alias === value),
    ) ||
    allowed[0]?.alias ||
    "";
  const [tools, allow] = useState(active.tools);
  const [ids, select] = useState(active.knowledge_ids);
  const libraries = useResource<{ id: string; title: string }[]>(
    api,
    "/api/libraries",
  );
  const [error, report] = useState("");
  const [busy, wait] = useState(false);
  const publish = async (e: React.FormEvent) => {
    e.preventDefault();
    wait(true);
    report("");
    try {
      await api.send("/api/admin/releases", {
        prompt,
        model_alias: model,
        tools,
        knowledge_ids: ids,
      });
      refresh();
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  };
  return (
    <form className="panel field-form" onSubmit={publish}>
      <h2>发布智能体配置</h2>
      <label>
        系统提示词
        <textarea
          required
          value={prompt}
          onChange={(e) => edit(e.target.value)}
          rows={3}
        />
      </label>
      <label>
        模型别名
        <select value={model} required onChange={(e) => pick(e.target.value)}>
          {!allowed.length && <option value="">暂无可用模型</option>}
          {allowed.map((m) => (
            <option key={m.alias} value={m.alias}>
              {m.alias} · {m.model} · {m.data_class}
            </option>
          ))}
        </select>
      </label>
      <fieldset>
        <legend>允许工具</legend>
        <div className="checks">
          {[
            ["knowledge.search", "知识检索"],
            ["voucher.extract", "单证抽取"],
            ["projects.list", "项目列表"],
            ["projects.tasks", "项目任务查询"],
          ].map(([key, name]) => (
            <label key={key}>
              <input
                type="checkbox"
                checked={tools.includes(key)}
                onChange={(e) =>
                  allow(
                    e.target.checked
                      ? [...tools, key]
                      : tools.filter((v) => v !== key),
                  )
                }
              />
              {name}
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset>
        <legend>允许检索的知识库</legend>
        <small>留空允许检索用户有权访问的全部知识库。</small>
        <div className="checks">
          {libraries.data?.map((lib) => (
            <label key={lib.id}>
              <input
                type="checkbox"
                checked={ids.includes(lib.id)}
                onChange={(e) =>
                  select(
                    e.target.checked
                      ? [...ids, lib.id]
                      : ids.filter((v) => v !== lib.id),
                  )
                }
              />
              {lib.title}
            </label>
          ))}
        </div>
      </fieldset>
      <Notice text={error || libraries.error || models.error} />
      <Button disabled={busy || !model}>
        <Layers3 size={16} />
        发布新版本
      </Button>
    </form>
  );
}
function Quotas({ api }: { api: Api }) {
  const usage = useResource<Usage>(api, "/api/admin/usage");
  const [value, set] = useState<string | null>(null);
  const [error, report] = useState("");
  const [ok, saved] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    report("");
    saved(false);
    try {
      await api.send(
        "/api/admin/quota",
        { limit: Number(value ?? usage.data?.limit) },
        "PUT",
      );
      saved(true);
      usage.refresh();
    } catch (e) {
      report(message(e));
    }
  };
  return (
    <div className="panel">
      <h2>工作区用量</h2>
      <Notice text={error || usage.error} />
      {usage.data && (
        <>
          <dl className="usage">
            {[
              ["统计月份", usage.data.period],
              ["已运行", usage.data.runs],
              ["输入 Token", usage.data.input_tokens],
              ["输出 Token", usage.data.output_tokens],
              ["已计费运行", usage.data.priced_runs],
              ["计费金额（元）", usage.data.metered_cost_cny == null
                ? "暂无定价记录"
                : Number(usage.data.metered_cost_cny).toLocaleString("zh-CN", { maximumFractionDigits: 12 })],
            ].map(([label, v]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          <form className="form-row" onSubmit={submit}>
            <label>
              每月运行上限
              <input
                type="number"
                min="0"
                max="10000000"
                required
                value={value ?? usage.data.limit}
                onChange={(e) => {
                  set(e.target.value);
                  saved(false);
                }}
              />
            </label>
            <Button>
              <Save size={15} />
              保存配额
            </Button>
          </form>
          {ok && (
            <p className="success" role="status">
              配额已保存。
            </p>
          )}
        </>
      )}
    </div>
  );
}
function AuditLog({ api }: { api: Api }) {
  const logs = useResource<Audit[]>(api, "/api/admin/audit");
  return (
    <>
      <Notice text={logs.error} />
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>操作</th>
              <th>资源</th>
              <th>执行人</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            {logs.data?.map((l) => (
              <tr key={l.id}>
                <td>{l.action}</td>
                <td className="mono">{l.resource}</td>
                <td>{l.user_id}</td>
                <td>{when(l.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!logs.data?.length && <Empty>暂无审计记录</Empty>}
      </div>
    </>
  );
}
