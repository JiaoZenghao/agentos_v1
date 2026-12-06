import { useEffect, useRef, useState } from "react";
import {
  Upload,
  Download,
  ArrowUpRight,
  Send,
  BookOpenText,
  History,
  Paperclip,
} from "lucide-react";
import { Api, message, useResource, when } from "../lib/api";
import type {
  DocumentItem,
  Me,
  Question,
  Citation,
  Library,
} from "../lib/types";
import { Button } from "./ui/button";
import { Empty, Notice, Status } from "./common";

export function Documents({ api, me }: { api: Api; me: Me }) {
  const libraries = useResource<Library[]>(api, "/api/libraries");
  const [library, chooseLibrary] = useState("default");
  const [libraryName, nameLibrary] = useState("");
  const [privateLibrary, setPrivate] = useState(false);
  const { data, error, refresh } = useResource<DocumentItem[]>(
    api,
    "/api/documents?knowledge_id=" + library,
    4000,
  );
  const [file, pick] = useState<File | null>(null);
  const [visibility, share] = useState("workspace");
  const [target, replace] = useState("");
  const [busy, wait] = useState(false);
  const [feedback, report] = useState("");
  const [success, confirm] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const upload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file || busy) return;
    wait(true);
    report("");
    confirm("");
    try {
      const body = new FormData();
      body.set("knowledge_id", library);
      body.set("file", file);
      body.set("visibility", visibility);
      if (target) body.set("document_id", target);
      await api.request("/api/documents", { method: "POST", body });
      confirm("已提交 " + file.name);
      pick(null);
      replace("");
      refresh();
      if (input.current) input.current.value = "";
    } catch (e) {
      report(message(e));
    } finally {
      wait(false);
    }
  };
  return (
    <>
      <div className="library-bar">
        <label>
          知识库
          <select
            value={library}
            onChange={(e) => {
              chooseLibrary(e.target.value);
              replace("");
            }}
          >
            {(libraries.data ?? [{ id: "default", title: "工作区知识库" }]).map(
              (l) => (
                <option key={l.id} value={l.id}>
                  {l.title}
                </option>
              ),
            )}
          </select>
        </label>
        <details>
          <summary>新建知识库</summary>
          <form
            className="field-form"
            onSubmit={async (e) => {
              e.preventDefault();
              report("");
              try {
                const created = await api.send<Library>("/api/libraries", {
                  title: libraryName.trim(),
                  visibility: privateLibrary ? "private" : "workspace",
                });
                libraries.refresh();
                chooseLibrary(created.id);
                nameLibrary("");
                replace("");
              } catch (e) {
                report(message(e));
              }
            }}
          >
            <label>
              知识库名称
              <input
                value={libraryName}
                required
                maxLength={180}
                onChange={(e) => nameLibrary(e.target.value)}
              />
            </label>
            <div className="checks">
              <label>
                <input
                  type="checkbox"
                  checked={privateLibrary}
                  onChange={(e) => setPrivate(e.target.checked)}
                />
                仅自己可见
              </label>
            </div>
            <Button>创建知识库</Button>
          </form>
        </details>
      </div>
      <form className="panel upload-form" onSubmit={upload}>
        <h2>上传文档</h2>
        <label className="file-field">
          <Paperclip size={18} />
          <span>{file?.name || "选择文档"}</span>
          <input
            ref={input}
            type="file"
            required
            onChange={(e) => pick(e.target.files?.[0] || null)}
          />
        </label>
        <div className="form-row">
          <label>
            可见范围
            <select
              disabled={!!target}
              value={visibility}
              onChange={(e) => share(e.target.value)}
            >
              <option value="workspace">工作区成员</option>
              <option value="private">仅自己</option>
            </select>
          </label>
          <label>
            文档版本
            <select
              value={target}
              onChange={(e) => {
                replace(e.target.value);
                const doc = data?.find((d) => d.id === e.target.value);
                if (doc) share(doc.visibility);
              }}
            >
              <option value="">创建新文档</option>
              {data
                ?.filter((d) => d.owner_id === me.user_id)
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    更新 · {d.title}
                  </option>
                ))}
            </select>
          </label>
          <Button disabled={!file || busy}>
            <Upload size={16} />
            {busy ? "正在上传…" : "上传并建立索引"}
          </Button>
        </div>
      </form>
      <Notice text={feedback || error || libraries.error} />
      <p className="success" role="status">
        {success}
      </p>
      <section className="block">
        <h2>可访问的文档</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>文件名</th>
                <th>版本</th>
                <th>可见范围</th>
                <th>状态</th>
                <th>原件</th>
              </tr>
            </thead>
            <tbody>
              {data?.map((d) => (
                <tr key={d.id}>
                  <td>
                    <b>{d.title}</b>
                    <small>{when(d.created_at)}</small>
                  </td>
                  <td>
                    v{d.latest_version}
                    {d.version > 0 && d.version !== d.latest_version && (
                      <small>生效中 v{d.version}</small>
                    )}
                  </td>
                  <td>{d.visibility === "private" ? "仅自己" : "工作区"}</td>
                  <td>
                    <Status value={d.status} />
                    {d.error && <small>{d.error}</small>}
                  </td>
                  <td>
                    <Button
                      type="button"
                      variant="ghost"
                      aria-label={"下载 " + d.title}
                      onClick={() =>
                        api
                          .download(
                            "/api/documents/" +
                              d.id +
                              "/versions/" +
                              d.latest_version +
                              "/download",
                            d.title,
                          )
                          .catch((e) => report(message(e)))
                      }
                    >
                      <Download size={16} />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!data?.length && (
            <Empty>
              {data ? "暂无文档，上传后可用于知识问答" : "正在读取文档…"}
            </Empty>
          )}
        </div>
      </section>
    </>
  );
}

type EventBlock = {
  id: number;
  type: string;
  payload: {
    text?: string;
    citations?: Citation[];
    answer?: string;
    status?: string;
    error?: string;
  };
};
async function readEvents(
  response: Response,
  apply: (event: EventBlock) => void,
) {
  if (!response.body) throw new Error("服务未返回事件流。");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (value) buffer += value;
    let boundary: RegExpExecArray | null;
    while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
      const packet = buffer.slice(0, boundary.index).split(/\r?\n/);
      buffer = buffer.slice(boundary.index + boundary[0].length);
      const field = (key: string) =>
        packet
          .filter((line) => line.startsWith(key + ":"))
          .map((line) => line.slice(key.length + 1).trimStart())
          .join("\n");
      const data = field("data");
      if (data)
        apply({
          id: Number(field("id")),
          type: field("event"),
          payload: JSON.parse(data),
        });
    }
    if (done) return;
  }
}
export function Knowledge({ api }: { api: Api }) {
  const libraries = useResource<Library[]>(api, "/api/libraries");
  const [library, choose] = useState("");
  const history = useResource<Question[]>(api, "/api/questions");
  const [question, edit] = useState("");
  const [current, show] = useState<Question | null>(null);
  const [busy, wait] = useState(false);
  const [error, report] = useState("");
  const [interrupted, mark] = useState(false);
  const [showHistory, toggleHistory] = useState(false);
  const cursor = useRef(0);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const listen = async (item: Question, signal: AbortSignal) => {
    let completed = false;
    const response = await api.request(
      "/api/questions/" + item.id + "/events?after=" + cursor.current,
      { signal },
    );
    await readEvents(response, ({ id, type, payload }) => {
      if (signal.aborted) return;
      if (id) cursor.current = id;
      if (type === "done") completed = true;
      if (payload.error) report(payload.error);
      show(
        (prev) =>
          prev && {
            ...prev,
            answer:
              type === "token"
                ? prev.answer + (payload.text || "")
                : (payload.answer ?? prev.answer),
            citations: payload.citations ?? prev.citations,
            status: payload.status ?? prev.status,
          },
      );
    });
    if (!signal.aborted && !completed)
      throw new Error("连接已中断，可继续接收回答。");
  };
  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim() || busy) return;
    const ctl = new AbortController();
    controller.current = ctl;
    wait(true);
    report("");
    mark(false);
    cursor.current = 0;
    show(null);
    let created = false;
    try {
      const item = await api.send<Question>("/api/questions", {
        question: question.trim(),
        knowledge_id: library || null,
      });
      if (ctl.signal.aborted) return;
      created = true;
      show({ ...item, answer: "", citations: [] });
      edit("");
      await listen(item, ctl.signal);
    } catch (e) {
      if (!ctl.signal.aborted) {
        report(message(e));
        mark(created);
      }
    } finally {
      if (!ctl.signal.aborted) {
        wait(false);
        history.refresh();
      }
    }
  };
  const open = async (item: Question, resume = false) => {
    wait(true);
    report("");
    mark(false);
    toggleHistory(false);
    const ctl = new AbortController();
    controller.current = ctl;
    try {
      const result = await api.get<Question>(
        "/api/questions/" + item.id,
        ctl.signal,
      );
      if (
        !["queued", "pending", "running", "processing"].includes(result.status)
      ) {
        show(result);
        return;
      }
      if (!resume) {
        cursor.current = 0;
        show({ ...result, answer: "", citations: [] });
      }
      await listen(result, ctl.signal);
    } catch (e) {
      if (!ctl.signal.aborted) {
        report(message(e));
        mark(true);
      }
    } finally {
      if (!ctl.signal.aborted) {
        wait(false);
        history.refresh();
      }
    }
  };
  return (
    <>
      <div className="toolbar">
        <p>根据当前身份可访问的文档回答，并保留原文依据。</p>
        <Button variant="secondary" onClick={() => toggleHistory(!showHistory)}>
          <History size={16} />
          提问记录
        </Button>
      </div>
      {showHistory && (
        <div className="panel history">
          {history.data?.map((q) => (
            <button key={q.id} disabled={busy} onClick={() => open(q)}>
              {q.question}
              <ArrowUpRight size={14} />
            </button>
          ))}
          {!history.data?.length && <Empty>暂无提问记录</Empty>}
        </div>
      )}
      <label className="library-select">
        检索范围
        <select value={library} onChange={(e) => choose(e.target.value)}>
          <option value="">全部可见知识库</option>
          {libraries.data?.map((l) => (
            <option key={l.id} value={l.id}>
              {l.title}
            </option>
          ))}
        </select>
      </label>
      <div className="conversation">
        {current ? (
          <>
            <div className="query">{current.question}</div>
            <div className="answer">
              <div className="answer-title">
                <BookOpenText size={18} /> 文档回答
              </div>
              <p aria-live="polite">
                {current.answer || (busy ? "正在检索证据…" : "尚无回答")}
              </p>
            </div>
            {!!current.citations?.length && (
              <section className="sources">
                <h3>引用来源</h3>
                {current.citations.map((c, i) => (
                  <details key={c.document_id + ":" + i}>
                    <summary>
                      <b>[{i + 1}]</b> {c.title}{" "}
                      <span>
                        v{c.version} · {c.location}
                      </span>
                    </summary>
                    <blockquote>{c.text}</blockquote>
                    <Button
                      variant="ghost"
                      onClick={() =>
                        api
                          .download(c.url, c.title)
                          .catch((e) => report(message(e)))
                      }
                    >
                      <Download size={15} />
                      下载此版本原件
                    </Button>
                  </details>
                ))}
              </section>
            )}
          </>
        ) : (
          <div className="chat-empty">
            <i>
              <BookOpenText />
            </i>
            <h2>向工作区文档提问</h2>
            <p>
              先将资料上传到<a href="#documents">文档库</a>，再输入问题。
            </p>
          </div>
        )}
        <Notice
          text={error || current?.error || history.error || libraries.error}
        />
        {busy && current && (
          <Button
            variant="ghost"
            onClick={async () => {
              try {
                const updated = await api.send<Question>(
                  "/api/questions/" + current.id + "/cancel",
                  {},
                );
                show(updated);
              } catch (e) {
                report(message(e));
              }
            }}
          >
            取消回答
          </Button>
        )}
        {current?.status === "cancelled" && <p role="status">回答已取消。</p>}
        {interrupted && current && (
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => open(current, true)}
          >
            重新连接
          </Button>
        )}
        <form className="composer" onSubmit={ask}>
          <label className="sr-only" htmlFor="question">
            问题
          </label>
          <textarea
            id="question"
            required
            maxLength={4000}
            placeholder="输入关于文档的问题…"
            value={question}
            onChange={(e) => edit(e.target.value)}
          />
          <Button disabled={busy || !question.trim()}>
            <Send size={16} />
            {busy ? "回答中…" : "发送问题"}
          </Button>
        </form>
      </div>
    </>
  );
}
