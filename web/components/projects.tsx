"use client";

import { useRef, useState, type FormEvent } from "react";
import { FolderOpen, Plus, UserRoundCheck } from "lucide-react";
import { Api, message, useResource, when } from "../lib/api";
import type { Me } from "../lib/types";
import { Empty, Notice } from "./common";
import { Button } from "./ui/button";
import "./projects.css";

type Project = {
  id: string;
  name: string;
  description: string;
  created_by: string;
  created_at: string;
};
const states = { todo: "待处理", in_progress: "进行中", done: "已完成" };
type TaskStatus = keyof typeof states;
type Task = {
  id: string;
  title: string;
  description: string;
  status: TaskStatus;
  assignee_id: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  revision: number;
};
type TaskChange = { assignment: "claim" | "release" } | { status: TaskStatus };

export function Projects({ api, me }: { api: Api; me: Me }) {
  const list = useResource<Project[]>(api, "/api/projects", 10000);
  const [selected, open] = useState("");
  const [adding, setAdding] = useState(false);
  const id = selected || list.data?.[0]?.id;

  return (
    <section className="projects">
      <div className="toolbar">
        <h2>工作区项目</h2>
        <Button
          variant="secondary"
          aria-expanded={adding}
          onClick={() => setAdding(!adding)}
        >
          <Plus size={16} />
          新建项目
        </Button>
      </div>
      <Notice text={list.error} />
      {adding && (
        <CreateForm
          api={api}
          kind="project"
          path="/api/projects"
          onCreated={(id) => {
            open(id);
            setAdding(false);
            list.refresh();
          }}
        />
      )}
      {id ? (
        <>
          <label className="project-picker">
            当前项目
            <select value={id} onChange={(e) => open(e.target.value)}>
              {!list.data?.some((p) => p.id === id) && (
                <option value={id}>正在读取项目…</option>
              )}
              {list.data?.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <ProjectDetails key={id} api={api} me={me} id={id} />
        </>
      ) : (
        !list.error && (
          <Empty>
            {list.data ? "当前工作区还没有项目。" : "正在读取项目…"}
          </Empty>
        )
      )}
    </section>
  );
}

function CreateForm({
  api,
  kind,
  path,
  onCreated,
}: {
  api: Api;
  kind: "project" | "task";
  path: string;
  onCreated: (id: string) => void;
}) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const retry = useRef({ body: "", key: "" });
  const project = kind === "project";
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!title.trim() || busy) return;
    const body = JSON.stringify({
      [project ? "name" : "title"]: title.trim(),
      description: description.trim(),
    });
    wait(true);
    report("");
    try {
      if (retry.current.body !== body) {
        retry.current = { body, key: crypto.randomUUID() };
      }
      const response = await api.request(path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": retry.current.key,
        },
        body,
      });
      const created: { id: string } = await response.json();
      onCreated(created.id);
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <form className="panel field-form project-create" onSubmit={submit}>
      <label>
        {project ? "项目名称" : "任务标题"}
        <input
          required
          maxLength={120}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label>
        {project ? "项目说明（可选）" : "任务说明（可选）"}
        <textarea
          maxLength={4000}
          rows={2}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <Notice text={error} />
      <Button disabled={busy || !title.trim()}>
        {busy ? "正在保存…" : project ? "创建项目" : "创建任务"}
      </Button>
    </form>
  );
}

function ProjectDetails({ api, me, id }: { api: Api; me: Me; id: string }) {
  const path = "/api/projects/" + id;
  const project = useResource<Project & { tasks: Task[] }>(api, path, 3500);
  const [adding, setAdding] = useState(false);
  return (
    <>
      <Notice text={project.error} />
      {project.data ? (
        <>
          <section className="panel project-heading">
            <FolderOpen size={26} />
            <div>
              <h2>{project.data.name}</h2>
              {project.data.description && <p>{project.data.description}</p>}
              <small>
                {project.data.created_by} 创建于 {when(project.data.created_at)}
              </small>
            </div>
          </section>
          <section className="block">
            <div className="toolbar">
              <h2>项目任务</h2>
              <Button
                variant="secondary"
                aria-expanded={adding}
                onClick={() => setAdding(!adding)}
              >
                <Plus size={16} />
                新建任务
              </Button>
            </div>
            {adding && (
              <CreateForm
                api={api}
                kind="task"
                path={path + "/tasks"}
                onCreated={() => {
                  setAdding(false);
                  project.refresh();
                }}
              />
            )}
            {project.data.tasks.length === 0 ? (
              <Empty>项目中还没有任务。</Empty>
            ) : (
              <ul className="project-tasks">
                {project.data.tasks.map((task) => (
                  <TaskRow
                    key={task.id}
                    api={api}
                    me={me}
                    path={path + "/tasks/" + task.id}
                    task={task}
                    refresh={project.refresh}
                  />
                ))}
              </ul>
            )}
          </section>
        </>
      ) : (
        !project.error && <p role="status">正在读取项目…</p>
      )}
    </>
  );
}

function TaskRow({
  api,
  me,
  path,
  task,
  refresh,
}: {
  api: Api;
  me: Me;
  path: string;
  task: Task;
  refresh: () => void;
}) {
  const [updated, setUpdated] = useState<Task | null>(null);
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const current = updated && updated.revision > task.revision ? updated : task;
  const mine = current.assignee_id === me.user_id;
  const canEdit = mine || me.role === "admin";

  async function apply(change: TaskChange) {
    if (busy) return;
    wait(true);
    report("");
    try {
      setUpdated(
        await api.send<Task>(
          path,
          { revision: current.revision, ...change },
          "PATCH",
        ),
      );
    } catch (e) {
      report(message(e));
    } finally {
      refresh();
      wait(false);
    }
  }
  return (
    <li className="panel project-task">
      <div className="task-detail">
        <span className={"status task-state-" + current.status}>
          {states[current.status]}
        </span>
        <h3>{current.title}</h3>
        {current.description && <p>{current.description}</p>}
        <small>
          负责人　{current.assignee_id || "待认领"} · 更新于{" "}
          {when(current.updated_at)}
        </small>
      </div>
      <div className="task-actions">
        {canEdit && (
          <label>
            任务状态
            <select
              value={current.status}
              disabled={busy}
              onChange={(e) => apply({ status: e.target.value as TaskStatus })}
            >
              {Object.entries(states).map(([key, text]) => (
                <option key={key} value={key}>
                  {text}
                </option>
              ))}
            </select>
          </label>
        )}
        {!current.assignee_id ? (
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => apply({ assignment: "claim" })}
          >
            <UserRoundCheck size={15} />
            认领任务
          </Button>
        ) : (
          canEdit && (
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => apply({ assignment: "release" })}
            >
              解除认领
            </Button>
          )
        )}
      </div>
      {error && (
        <div className="task-error">
          <Notice text={error} />
        </div>
      )}
    </li>
  );
}
