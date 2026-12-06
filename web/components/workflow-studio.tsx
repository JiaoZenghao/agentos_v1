"use client";
import { useState } from "react";
import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  addEdge,
  useNodesState,
  useEdgesState,
  type Connection,
  type Node,
  type NodeProps,
  type Edge,
} from "@xyflow/react";
import {
  ArrowDownToLine,
  BookOpen,
  Bot,
  GitBranch,
  LogIn,
  Pencil,
  Play,
  Plus,
  Save,
  Trash2,
  UserCheck,
} from "lucide-react";
import { Api, message, useResource } from "../lib/api";
import type { Me } from "../lib/types";
import { Notice } from "./common";
import { Button } from "./ui/button";
import "@xyflow/react/dist/style.css";
import "./workflow-studio.css";

const kinds = {
  input: ["输入", LogIn],
  retrieval: ["知识检索", BookOpen],
  condition: ["证据判断", GitBranch],
  agent: ["智能体", Bot],
  human: ["人工审批", UserCheck],
  output: ["输出", ArrowDownToLine],
} as const;
type Kind = keyof typeof kinds;
type GraphNode = {
  id: string;
  type: Kind;
  label: string;
  x?: number | null;
  y?: number | null;
};
type GraphEdge = { source: string; target: string; when?: "true" | "false" };
type Graph = { nodes: GraphNode[]; edges: GraphEdge[] };
type Workflow = { id: string; name: string; graph: Graph; evaluation?: string };
type Run = {
  id: string;
  workflow_id: string;
  status: string;
  output: string;
  node_id: string;
  error?: string;
  trace: { node_id: string; status: string }[];
};
type Schedule = {
  id: string;
  workflow_id: string;
  input: string;
  interval_minutes: number | null;
  cron_expression: string | null;
  timezone: string | null;
  next_at: string;
  enabled: boolean;
  last_run_id?: string;
  last_error?: string;
};
type CanvasNode = Node<{ kind: Kind; label: string }, "step">;
const states: Record<string, string> = {
  running: "运行中",
  waiting: "待审批",
  completed: "已完成",
  rejected: "已驳回",
  failed: "失败",
};
const template: Graph = {
  nodes: [
    { id: "input", type: "input", label: "提交问题", x: 10, y: 115 },
    { id: "lookup", type: "retrieval", label: "检索可见资料", x: 180, y: 115 },
    { id: "check", type: "condition", label: "是否有证据", x: 350, y: 115 },
    { id: "answer", type: "agent", label: "生成回答", x: 525, y: 20 },
    { id: "review", type: "human", label: "复核回答", x: 700, y: 20 },
    { id: "end", type: "output", label: "交付结果", x: 875, y: 115 },
  ],
  edges: [
    { source: "input", target: "lookup" },
    { source: "lookup", target: "check" },
    { source: "check", target: "answer", when: "true" },
    { source: "check", target: "end", when: "false" },
    { source: "answer", target: "review" },
    { source: "review", target: "end" },
  ],
};
const asNode = (node: GraphNode, index = 0): CanvasNode => ({
  id: node.id,
  type: "step",
  position: { x: node.x ?? index * 175, y: node.y ?? 90 },
  data: { kind: node.type, label: node.label },
});
const asEdge = (edge: GraphEdge): Edge => ({
  ...edge,
  id: [edge.source, edge.when, edge.target].join(":"),
  sourceHandle: edge.when,
  label: edge.when ? (edge.when === "true" ? "有证据" : "无证据") : undefined,
});
function Step({ data, selected }: NodeProps<CanvasNode>) {
  const [name, Icon] = kinds[data.kind];
  return (
    <div className={"flow-node" + (selected ? " selected" : "")}>
      {data.kind !== "input" && (
        <Handle type="target" position={Position.Left} />
      )}
      <span>
        <Icon size={14} />
        {name}
      </span>
      <strong>{data.label || name}</strong>
      {data.kind === "condition" ? (
        <>
          <Handle
            type="source"
            position={Position.Right}
            id="true"
            title="有证据"
            style={{ top: "30%" }}
          />
          <Handle
            type="source"
            position={Position.Right}
            id="false"
            title="无证据"
            style={{ top: "74%" }}
          />
        </>
      ) : (
        data.kind !== "output" && (
          <Handle type="source" position={Position.Right} />
        )
      )}
    </div>
  );
}
const nodeTypes = { step: Step };

export function WorkflowStudio({ api, me }: { api: Api; me: Me }) {
  const admin = me.role === "admin";
  const versions = useResource<Workflow[]>(api, "/api/workflows");
  const history = useResource<Run[]>(api, "/api/workflow-runs", 12000);
  const schedules = useResource<Schedule[]>(api, "/api/schedules", 15000);
  const [timing, setTiming] = useState("interval");
  const [cron, setCron] = useState("0 9 * * 1-5");
  const [zone, setZone] = useState("Asia/Shanghai");
  const [intervalMinutes, setIntervalMinutes] = useState(60);
  const [nodes, setNodes, onNodesChange] = useNodesState<CanvasNode>(
    template.nodes.map(asNode),
  );
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(
    template.edges.map(asEdge),
  );
  const [evaluation, setEvaluation] = useState("");
  const [name, setName] = useState("知识问答复核");
  const [version, setVersion] = useState("");
  const [dirty, setDirty] = useState(false);
  const [kind, setKind] = useState<Kind>("retrieval");
  const [text, setText] = useState("");
  const [run, setRun] = useState<Run | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [key, setKey] = useState("");
  const selection = nodes.find((n) => n.selected);
  const selectedEdge = edges.find((e) => e.selected);
  function load(id: string) {
    const saved = versions.data?.find((v) => v.id === id);
    const graph = saved?.graph ?? template;
    setNodes(graph.nodes.map(asNode));
    setEdges(graph.edges.map(asEdge));
    setName(saved?.name ?? "知识问答复核");
    setEvaluation(saved?.evaluation || "");
    setVersion(id);
    setRun(null);
    setDirty(false);
    setKey("");
    setError("");
  }
  async function action(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  function connect(c: Connection) {
    const when =
      c.sourceHandle === "true" || c.sourceHandle === "false"
        ? c.sourceHandle
        : undefined;
    setEdges((es) =>
      addEdge(
        {
          ...c,
          label: when ? (when === "true" ? "有证据" : "无证据") : undefined,
        },
        es,
      ),
    );
    setDirty(true);
  }
  async function publish() {
    const graph: Graph = {
      nodes: nodes.map((n) => ({
        id: n.id,
        type: n.data.kind,
        label: n.data.label,
        ...n.position,
      })),
      edges: edges.map((e) => ({
        source: e.source,
        target: e.target,
        ...(e.sourceHandle ? { when: e.sourceHandle as "true" | "false" } : {}),
      })),
    };
    const saved = await api.send<Workflow>("/api/workflows", {
      name,
      graph,
      evaluation,
    });
    setVersion(saved.id);
    setDirty(false);
    setKey("");
    versions.refresh();
  }
  async function start() {
    const idempotency = key || crypto.randomUUID();
    setKey(idempotency);
    const response = await api.request("/api/workflows/" + version + "/runs", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotency,
      },
      body: JSON.stringify({ input: text }),
    });
    setRun(await response.json());
    setKey("");
    history.refresh();
  }
  async function transition(path: string, body: unknown) {
    if (!run) return;
    setRun(await api.send<Run>("/api/workflow-runs/" + run.id + path, body));
    history.refresh();
  }
  return (
    <div className="studio">
      <Notice
        text={error || versions.error || history.error || schedules.error}
      />
      <section className="studio-panel">
        <div className="studio-bar">
          <label>
            流程版本
            <select value={version} onChange={(e) => load(e.target.value)}>
              <option value="">知识问答复核 · 模板</option>
              {versions.data?.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} · {v.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
          {admin && (
            <>
              <label>
                名称
                <input
                  value={name}
                  maxLength={100}
                  onChange={(e) => {
                    setName(e.target.value);
                    setDirty(true);
                  }}
                />
              </label>
              <label>
                评估记录
                <input
                  value={evaluation}
                  placeholder="例：已复查引用与审批分支"
                  maxLength={1600}
                  onChange={(e) => {
                    setEvaluation(e.target.value);
                    setDirty(true);
                  }}
                />
              </label>
              <Button
                disabled={busy || !name.trim() || (!!version && !dirty)}
                onClick={() => action(publish)}
              >
                <Save size={15} />
                发布新版本
              </Button>
            </>
          )}
        </div>
        <div className="studio-canvas">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            fitView
            minZoom={0.2}
            nodesDraggable={admin}
            nodesConnectable={admin}
            deleteKeyCode={admin ? ["Backspace", "Delete"] : null}
            onNodesChange={(changes) => {
              onNodesChange(changes);
              if (
                changes.getByType("position").length ||
                changes.getByType("remove").length
              ) {
                setDirty(true);
              }
            }}
            onEdgesChange={(changes) => {
              onEdgesChange(changes);
              if (changes.getByType("remove").length) setDirty(true);
            }}
            onConnect={connect}
          >
            <Background color="#d5c6b7" gap={19} />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        {admin && (
          <div className="studio-bar studio-tools">
            <label>
              节点类型
              <select
                value={kind}
                onChange={(e) => setKind(e.target.value as Kind)}
              >
                {(Object.keys(kinds) as Kind[]).map((k) => (
                  <option key={k} value={k}>
                    {kinds[k][0]}
                  </option>
                ))}
              </select>
            </label>
            <Button
              variant="secondary"
              onClick={() => {
                setNodes((ns) => [
                  ...ns,
                  asNode({
                    id: "n" + crypto.randomUUID().slice(0, 8),
                    type: kind,
                    label: kinds[kind][0],
                    x: 60 + (ns.length % 5) * 150,
                    y: 225,
                  }),
                ]);
                setDirty(true);
              }}
            >
              <Plus size={14} />
              添加节点
            </Button>
            {selection && (
              <label>
                <Pencil size={13} />
                节点名称
                <input
                  value={selection.data.label}
                  onChange={(e) => {
                    const label = e.target.value;
                    setNodes((ns) =>
                      ns.map((n) =>
                        n.id === selection.id
                          ? { ...n, data: { ...n.data, label } }
                          : n,
                      ),
                    );
                    setDirty(true);
                  }}
                />
              </label>
            )}
            {(selection || selectedEdge) && (
              <Button
                variant="ghost"
                onClick={() => {
                  setNodes((ns) => ns.filter((n) => !n.selected));
                  setEdges((es) =>
                    es.filter(
                      (e) =>
                        !e.selected &&
                        !nodes.some(
                          (n) =>
                            n.selected &&
                            (n.id === e.source || n.id === e.target),
                        ),
                    ),
                  );
                  setDirty(true);
                }}
              >
                <Trash2 size={14} />
                删除选中项
              </Button>
            )}
          </div>
        )}
      </section>
      <section className="studio-panel studio-run">
        <h2>试运行</h2>
        <label>
          输入问题
          <textarea
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setKey("");
            }}
          />
        </label>
        <div>
          <Button
            disabled={!version || dirty || !text.trim() || busy}
            onClick={() => action(start)}
          >
            <Play size={14} />
            开始运行
          </Button>
          {(!version || dirty) && (
            <small>
              {admin ? "发布当前配置后可试运行。" : "请选择已发布的版本。"}
            </small>
          )}
        </div>
        {run && (
          <article>
            <h3>{states[run.status] || run.status}</h3>
            <small>运行 {run.id}</small>
            <p>{run.output || run.error}</p>
            {run.trace?.length > 0 && (
              <p>{run.trace.map((t) => t.node_id).join(" → ")}</p>
            )}
            {run.status === "waiting" &&
              ["admin", "reviewer"].includes(me.role) && (
                <>
                  <Button
                    disabled={busy}
                    onClick={() =>
                      action(() =>
                        transition("/review", {
                          approve: true,
                          node_id: run.node_id,
                        }),
                      )
                    }
                  >
                    通过
                  </Button>{" "}
                  <Button
                    variant="secondary"
                    disabled={busy}
                    onClick={() =>
                      action(() =>
                        transition("/review", {
                          approve: false,
                          node_id: run.node_id,
                        }),
                      )
                    }
                  >
                    驳回
                  </Button>
                </>
              )}
            {run.status === "running" && (
              <Button
                disabled={busy}
                onClick={() => action(() => transition("/advance", {}))}
              >
                继续运行
              </Button>
            )}
          </article>
        )}
      </section>
      <section className="studio-panel studio-run">
        <h2>定时运行</h2>
        <div className="studio-bar">
          <label>
            调度方式
            <select value={timing} onChange={(e) => setTiming(e.target.value)}>
              <option value="interval">固定间隔</option>
              <option value="cron">Cron 计划</option>
            </select>
          </label>
          {timing === "cron" ? (
            <>
              <label>
                五段 Cron 表达式
                <input value={cron} maxLength={120} onChange={(e) => setCron(e.target.value)} />
              </label>
              <label>
                IANA 时区
                <input value={zone} maxLength={100} onChange={(e) => setZone(e.target.value)} />
              </label>
            </>
          ) : (
            <label>
              间隔（分钟）
              <input
                type="number"
                min={1}
                max={43200}
                value={intervalMinutes || ""}
                onChange={(e) => setIntervalMinutes(Number(e.target.value))}
              />
            </label>
          )}
          <Button
            variant="secondary"
            disabled={
              busy ||
              !version ||
              dirty ||
              !text.trim() ||
              (timing === "cron"
                ? !cron.trim() || !zone.trim()
                : !Number.isInteger(intervalMinutes) || intervalMinutes < 1 || intervalMinutes > 43200)
            }
            onClick={() =>
              action(async () => {
                await api.send("/api/schedules", {
                  workflow_id: version,
                  input: text,
                  ...(timing === "cron"
                    ? { cron_expression: cron.trim(), timezone: zone.trim() }
                    : { interval_minutes: intervalMinutes }),
                });
                schedules.refresh();
              })
            }
          >
            按当前问题创建计划
          </Button>
        </div>
        {schedules.data?.map((s) => (
          <div key={s.id} className="studio-schedule">
            <strong>{s.input}</strong>
            <small>
              {s.enabled
                ? "下次 " + new Date(s.next_at).toLocaleString("zh-CN")
                : "已暂停"}{" "}
              · {s.cron_expression ? `${s.cron_expression} (${s.timezone})` : `每 ${s.interval_minutes} 分钟`}
            </small>
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() =>
                action(async () => {
                  await api.send(
                    "/api/schedules/" + s.id,
                    { enabled: !s.enabled },
                    "PATCH",
                  );
                  schedules.refresh();
                })
              }
            >
              {s.enabled ? "暂停" : "恢复"}
            </Button>
            {s.last_error && <Notice text={s.last_error} />}
          </div>
        ))}
      </section>
      <section className="studio-panel studio-run">
        <h2>运行与审批</h2>
        {history.data?.length ? (
          <ul>
            {history.data.map((r) => (
              <li key={r.id}>
                <button
                  disabled={busy}
                  onClick={() =>
                    action(async () =>
                      setRun(await api.get<Run>("/api/workflow-runs/" + r.id)),
                    )
                  }
                >
                  {r.id.slice(0, 8)} · {states[r.status] || r.status}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p>暂无流程运行记录。</p>
        )}
      </section>
    </div>
  );
}
