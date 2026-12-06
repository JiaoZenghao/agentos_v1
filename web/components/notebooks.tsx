"use client";
import { useRef, useState } from "react";
import {
  BookOpen,
  Download,
  FilePenLine,
  NotebookPen,
  Plus,
  Save,
  UserRound,
} from "lucide-react";
import { Api, message, useResource, when } from "../lib/api";
import type { Citation, Library, Me } from "../lib/types";
import { Empty, Notice, Status } from "./common";
import { Button } from "./ui/button";
import "./notebooks.css";

type Employee = {
  id: string;
  name: string;
  version: number;
  instructions: string;
  knowledge_ids: string[];
};
type Book = { id: string; title: string; created_at: string };
type Entry = Book & {
  kind: "note" | "draft";
  text: string;
  employee_id?: string;
  release_id?: string;
  revision: number;
  citations: Citation[];
  status: string;
  error?: string;
};
type Props = { api: Api; me: Me };

export function Notebooks({ api, me }: Props) {
  const books = useResource<Book[]>(api, "/api/notebooks");
  const employees = useResource<Employee[]>(api, "/api/employees");
  const [pane, tab] = useState<"books" | "employees">("books");
  const [selected, open] = useState("");
  const [title, setTitle] = useState("");
  const [error, report] = useState("");
  const [busy, wait] = useState(false);
  async function create(e: React.FormEvent) {
    e.preventDefault();
    wait(true);
    report("");
    try {
      const created = await api.send<Book>("/api/notebooks", { title });
      open(created.id);
      setTitle("");
      books.refresh();
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <section className="notebook-area">
      <div className="tabs">
        <button aria-pressed={pane === "books"} onClick={() => tab("books")}>
          我的笔记本
        </button>
        <button
          aria-pressed={pane === "employees"}
          onClick={() => tab("employees")}
        >
          数字员工
        </button>
      </div>
      <Notice text={error || books.error || employees.error} />
      {pane === "employees" ? (
        <Employees
          api={api}
          me={me}
          employees={employees.data ?? []}
          refresh={employees.refresh}
        />
      ) : (
        <div className="notebook-layout">
          <aside className="panel nb-list">
            <h2>私人笔记本</h2>
            <form onSubmit={create}>
              <label>
                笔记本名称
                <input
                  required
                  maxLength={120}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <Button
                disabled={busy || !title.trim()}
                type="submit"
                variant="secondary"
              >
                <Plus size={16} />
                创建
              </Button>
            </form>
            <nav aria-label="私人笔记本">
              {books.data?.map((b) => (
                <button
                  key={b.id}
                  aria-pressed={selected === b.id}
                  onClick={() => open(b.id)}
                >
                  <BookOpen size={17} />
                  <span>{b.title}</span>
                </button>
              ))}
            </nav>
          </aside>
          {selected ? (
            <BookEditor
              key={selected}
              api={api}
              bookId={selected}
              employees={employees.data ?? []}
            />
          ) : (
            <div className="panel nb-empty">
              <NotebookPen size={30} />
              <h2>
                {books.data?.length ? "选择一个笔记本" : "创建你的第一个笔记本"}
              </h2>
              <p>在私人笔记本中记录材料，再交给数字员工生成有引用的草稿。</p>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function Employees({
  api,
  me,
  employees,
  refresh,
}: Props & { employees: Employee[]; refresh: () => void }) {
  const libs = useResource<Library[]>(api, "/api/libraries");
  const [ids, select] = useState(["default"]);
  const [name, setName] = useState("");
  const [role, setRole] = useState("");
  const [error, report] = useState("");
  const [busy, wait] = useState(false);
  async function publish(e: React.FormEvent) {
    e.preventDefault();
    wait(true);
    report("");
    try {
      await api.send("/api/employees", {
        name,
        instructions: role,
        knowledge_ids: ids,
      });
      setName("");
      setRole("");
      refresh();
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <Notice text={error || libs.error} />
      {me.role === "admin" && (
        <form className="field-form panel" onSubmit={publish}>
          <h2>发布数字员工</h2>
          <label>
            员工名称
            <input
              required
              maxLength={120}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            职责说明
            <textarea
              required
              rows={3}
              maxLength={4000}
              value={role}
              onChange={(e) => setRole(e.target.value)}
            />
          </label>
          <fieldset>
            <legend>允许检索的共享知识库</legend>
            <div className="checks">
              {libs.data
                ?.filter((l) => l.visibility === "workspace")
                .map((l) => (
                  <label key={l.id}>
                    <input
                      type="checkbox"
                      checked={ids.includes(l.id)}
                      onChange={(e) =>
                        select(
                          e.target.checked
                            ? [...ids, l.id]
                            : ids.filter((v) => v !== l.id),
                        )
                      }
                    />
                    {l.title}
                  </label>
                ))}
            </div>
          </fieldset>
          <Button
            disabled={busy || !name.trim() || !role.trim() || !ids.length}
          >
            <UserRound size={16} />
            发布版本
          </Button>
        </form>
      )}
      <div className="block">
        <h2>已发布员工</h2>
        {employees.map((p) => (
          <article key={p.id} className="panel nb-profile">
            <h3>
              {p.name} <small>v{p.version}</small>
            </h3>
            <p>{p.instructions}</p>
            <small>
              {p.knowledge_ids
                .map((id) => libs.data?.find((l) => l.id === id)?.title ?? id)
                .join(" · ")}
            </small>
          </article>
        ))}
        {!employees.length && (
          <Empty>
            工作区尚未发布数字员工。管理员可在此配置员工职责与知识范围。
          </Empty>
        )}
      </div>
    </>
  );
}

function BookEditor({
  api,
  bookId,
  employees,
}: {
  api: Api;
  bookId: string;
  employees: Employee[];
}) {
  const path = "/api/notebooks/" + bookId;
  const book = useResource<Book & { entries: Entry[] }>(api, path, 3500);
  const [mode, setMode] = useState<"note" | "draft">("note");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [employeeId, selectEmployee] = useState("");
  const [sources, setSources] = useState<string[]>([]);
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const key = useRef({ payload: "", id: "" });
  const person = employeeId || employees[0]?.id || "";
  async function save(e: React.FormEvent) {
    e.preventDefault();
    wait(true);
    report("");
    try {
      if (mode === "note") await api.send(path + "/notes", { title, text });
      else {
        const data = {
          title,
          brief: text,
          employee_id: person,
          source_note_ids: sources,
        };
        const serialized = JSON.stringify(data);
        if (key.current.payload !== serialized)
          key.current = { payload: serialized, id: crypto.randomUUID() };
        await api.send(path + "/drafts", {
          ...data,
          request_key: key.current.id,
        });
        key.current = { payload: "", id: "" };
      }
      setTitle("");
      setText("");
      setSources([]);
      book.refresh();
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  }
  const entries = book.data?.entries || [];
  return (
    <section className="nb-book">
      <h2>{book.data?.title}</h2>
      <Notice text={error || book.error} />
      <form className="field-form panel" onSubmit={save}>
        <div className="tabs">
          <button
            type="button"
            aria-pressed={mode === "note"}
            onClick={() => setMode("note")}
          >
            新增笔记
          </button>
          <button
            type="button"
            aria-pressed={mode === "draft"}
            onClick={() => setMode("draft")}
          >
            生成草稿
          </button>
        </div>
        <label>
          标题
          <input
            required
            maxLength={120}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </label>
        {mode === "draft" && (
          <label>
            数字员工
            <select
              required
              value={person}
              onChange={(e) => selectEmployee(e.target.value)}
            >
              {!employees.length && (
                <option value="">请先由管理员发布数字员工</option>
              )}
              {employees.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} · v{p.version}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          {mode === "note" ? "笔记正文" : "写作要求"}
          <textarea
            required
            rows={4}
            maxLength={mode === "note" ? 32000 : 4000}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        {mode === "draft" && entries.some((e) => e.kind === "note") && (
          <fieldset>
            <legend>使用笔记素材（可选）</legend>
            <div className="checks">
              {entries
                .filter((e) => e.kind === "note")
                .map((n) => (
                  <label key={n.id}>
                    <input
                      type="checkbox"
                      checked={sources.includes(n.id)}
                      onChange={(e) =>
                        setSources(
                          e.target.checked
                            ? [...sources, n.id]
                            : sources.filter((v) => v !== n.id),
                        )
                      }
                    />
                    {n.title}
                  </label>
                ))}
            </div>
          </fieldset>
        )}
        <Button
          disabled={
            busy ||
            !title.trim() ||
            !text.trim() ||
            (mode === "draft" && !person)
          }
        >
          <Save size={16} />
          {mode === "note" ? "保存笔记" : "提交写作"}
        </Button>
      </form>
      <div className="block">
        <h2>笔记与草稿</h2>
        {entries.map((e) => (
          <EntryCard
            key={e.id}
            api={api}
            path={path}
            entry={e}
            refresh={book.refresh}
            employees={employees}
          />
        ))}
        {!entries.length && <Empty>这个笔记本还没有条目。</Empty>}
      </div>
    </section>
  );
}

function EntryCard({
  api,
  path,
  entry,
  refresh,
  employees,
}: {
  api: Api;
  path: string;
  entry: Entry;
  refresh: () => void;
  employees: Employee[];
}) {
  const [editor, edit] = useState<{
    title: string;
    text: string;
    revision: number;
  } | null>(null);
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const url = path + "/entries/" + entry.id;
  async function save(e: React.FormEvent) {
    e.preventDefault();
    wait(true);
    report("");
    try {
      await api.send(url, editor, "PUT");
      edit(null);
      refresh();
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  }
  const ready = ["ready", "completed"].includes(entry.status);
  const person = employees.find((p) => p.id === entry.employee_id);
  return (
    <article className="panel nb-entry">
      <div className="toolbar">
        <small>
          {entry.kind === "note" ? "私人笔记" : "写作草稿"} ·{" "}
          {when(entry.created_at)}
        </small>
        {entry.kind === "draft" && <Status value={entry.status} />}
      </div>
      <h3>{entry.title}</h3>
      {person && (
        <small>
          {person.name} · v{person.version} · 发布 {entry.release_id}
        </small>
      )}
      {editor ? (
        <form className="field-form" onSubmit={save}>
          <label>
            编辑标题
            <input
              required
              maxLength={120}
              value={editor.title}
              onChange={(e) => edit({ ...editor, title: e.target.value })}
            />
          </label>
          <label>
            编辑正文
            <textarea
              rows={5}
              required
              maxLength={32000}
              value={editor.text}
              onChange={(e) => edit({ ...editor, text: e.target.value })}
            />
          </label>
          <div className="inline">
            <Button disabled={busy}>保存修改</Button>
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                edit(null);
                report("");
              }}
            >
              取消编辑
            </Button>
          </div>
        </form>
      ) : (
        <p className="nb-text">
          {entry.text || entry.error || "正在准备草稿…"}
        </p>
      )}
      {!!entry.citations.length && (
        <details>
          <summary>引用来源（{entry.citations.length}）</summary>
          <ol>
            {entry.citations.map((c, i) => (
              <li key={i}>
                <button
                  className="nb-source"
                  onClick={() =>
                    api
                      .download(c.url, c.title)
                      .catch((e) => report(message(e)))
                  }
                >
                  {c.title} · v{c.version} · {c.location}
                </button>
                <p>{c.text}</p>
              </li>
            ))}
          </ol>
        </details>
      )}
      {ready && !editor && (
        <div className="inline">
          <Button
            variant="ghost"
            onClick={() =>
              edit({
                title: entry.title,
                text: entry.text,
                revision: entry.revision,
              })
            }
          >
            <FilePenLine size={15} />
            编辑
          </Button>
          <Button
            variant="ghost"
            onClick={() =>
              api
                .download(url + "/export", entry.title + ".md")
                .catch((e) => report(message(e)))
            }
          >
            <Download size={15} />
            导出 Markdown
          </Button>
        </div>
      )}
      <Notice text={error || entry.error} />
    </article>
  );
}
