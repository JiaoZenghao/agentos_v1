"use client";
import { useEffect, useMemo, useState } from "react";
import {
  Layers3,
  FlaskConical,
  Clapperboard,
  Store,
  NotebookPen,
  FolderKanban,
  Workflow,
  House,
  MessagesSquare,
  Files,
  ListChecks,
  Terminal,
  Settings2,
  ChevronDown,
  ChevronRight,
  Menu,
  X,
  LogIn,
} from "lucide-react";
import { Api, message, useResource } from "../lib/api";
import { identityProvider } from "../lib/oidc";
import type { LoginConfig, Me, Section } from "../lib/types";
import { Home, Runs } from "./home";
import { Knowledge, Documents } from "./knowledge";
import { Vouchers } from "./vouchers";
import { Projects } from "./projects";
import { Notebooks } from "./notebooks";
import { WorkflowStudio } from "./workflow-studio";
import { Experiments } from "./experiments";
import { Storyboards } from "./storyboards";
import { Marketplace } from "./marketplace";
import { Admin } from "./admin";
import { Button } from "./ui/button";
import { Notice } from "./common";

const nav = [
  { id: "home", text: "工作台", icon: House },
  { id: "chat", text: "知识问答", icon: MessagesSquare },
  { id: "documents", text: "文档库", icon: Files },
  { id: "vouchers", text: "单证复核", icon: ListChecks },
  { id: "projects", text: "项目协作", icon: FolderKanban },
  { id: "notebooks", text: "笔记本", icon: NotebookPen },
  { id: "workflow", text: "流程画布", icon: Workflow },
  { id: "experiments", text: "实验分析", icon: FlaskConical },
  { id: "storyboards", text: "分镜视频", icon: Clapperboard },
  { id: "marketplace", text: "工作区市场", icon: Store },
  { id: "runs", text: "运行记录", icon: Terminal },
  { id: "admin", text: "平台管理", icon: Settings2 },
] as const;
const identities = [
  ["dev-alice", "Alice · 成员"],
  ["dev-reviewer", "复核员"],
  ["dev-admin", "管理员"],
  ["dev-bob", "Bob · 第二租户"],
];
function Brand() {
  return (
    <div className="brand">
      <i>
        <Layers3 size={23} strokeWidth={2.6} />
      </i>
      Agent<span>OS</span>
    </div>
  );
}

export function Workstation({ config }: { config: LoginConfig }) {
  const [token, setToken] = useState("");
  const [loading, wait] = useState(true);
  const [error, setError] = useState("");
  const provider = useMemo(
    () =>
      typeof window !== "undefined" && config.issuer && config.clientId
        ? identityProvider(config)
        : null,
    [config],
  );
  useEffect(() => {
    let active = true;
    const expired = () => {
      setToken("");
      setError("登录已过期，请重新登录。");
    };
    provider?.events.addAccessTokenExpired(expired);
    async function open() {
      try {
        const user = await provider?.getUser();
        const demo = sessionStorage.getItem("agentos.demo");
        if (active)
          setToken(
            user && !user.expired
              ? user.access_token
              : config.demo
                ? identities.find((i) => i[0] === demo)?.[0] || "dev-alice"
                : "",
          );
      } catch (e) {
        if (active) setError(message(e));
      } finally {
        if (active) wait(false);
      }
    }
    void open();
    return () => {
      active = false;
      provider?.events.removeAccessTokenExpired(expired);
    };
  }, [config, provider]);
  const switchIdentity = async (newToken: string) => {
    try {
      await provider?.removeUser();
      sessionStorage.setItem("agentos.demo", newToken);
      setToken(newToken);
    } catch (e) {
      setError(message(e));
    }
  };
  const login = async () => {
    try {
      await provider?.signinRedirect();
    } catch (e) {
      setError(message(e));
    }
  };
  if (!token)
    return (
      <main className="login">
        <Brand />
        <h1>{loading ? "正在打开工作台…" : "登录企业工作台"}</h1>
        <Notice text={error} />
        {!loading &&
          (provider ? (
            <Button onClick={login}>
              <LogIn size={17} />
              使用企业身份登录
            </Button>
          ) : (
            <p>请配置企业身份源后登录。</p>
          ))}
      </main>
    );
  return (
    <Shell
      key={token}
      token={token}
      demo={config.demo}
      select={switchIdentity}
      login={provider ? login : undefined}
    />
  );
}
type AccountProps = {
  token: string;
  demo: boolean;
  select: (token: string) => void;
  login?: () => void;
};
type Membership = Pick<Me, "tenant_id" | "workspace_id" | "role">;
function Shell(props: AccountProps) {
  const [workspace, setWorkspace] = useState("");
  const api = useMemo(() => new Api(props.token), [props.token]);
  const memberships = useResource<Membership[]>(api, "/api/workspaces");
  return (
    <Workspace
      key={workspace}
      {...props}
      memberships={memberships.data || []}
      workspace={workspace}
      setWorkspace={setWorkspace}
    />
  );
}
function Workspace({
  token,
  demo,
  select,
  login,
  memberships,
  workspace,
  setWorkspace,
}: AccountProps & {
  memberships: Membership[];
  workspace: string;
  setWorkspace: (id: string) => void;
}) {
  const api = useMemo(() => new Api(token, workspace), [token, workspace]);
  const { data: me, error, refresh } = useResource<Me>(api, "/api/me");
  const [section, navigate] = useState<Section>("home");
  const [drawer, showDrawer] = useState(false);
  const [account, showAccount] = useState(false);
  useEffect(() => {
    const change = () => {
      navigate(nav.find((n) => "#" + n.id === location.hash)?.id || "home");
      showDrawer(false);
      showAccount(false);
    };
    change();
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  const label = nav.find((n) => n.id === section)?.text;
  const name = me?.user_id === "alice" ? "Alice" : me?.user_id || "账户";
  return (
    <div className="app-shell">
      {drawer && (
        <button
          className="scrim"
          aria-label="关闭导航"
          onClick={() => showDrawer(false)}
        />
      )}
      <aside className={drawer ? "sidebar open" : "sidebar"}>
        <Brand />
        <nav aria-label="主导航">
          {nav
            .filter((n) => n.id !== "admin" || me?.role === "admin")
            .map(({ id, icon: Icon, text }) => (
              <a
                key={id}
                href={"#" + id}
                aria-current={section === id ? "page" : undefined}
                onClick={() => showDrawer(false)}
              >
                <Icon size={20} />
                {text}
              </a>
            ))}
        </nav>
        <div className="account">
          {account && (
            <div className="account-menu">
              <small>
                {me?.workspace_id} ·{" "}
                {demo && identities.some(([id]) => id === token)
                  ? "演示身份"
                  : "企业身份"}
              </small>
              {memberships.length > 1 && (
                <label>
                  切换工作区
                  <select
                    value={me?.workspace_id || ""}
                    onChange={(e) => setWorkspace(e.target.value)}
                  >
                    {memberships.map((m) => (
                      <option key={m.workspace_id} value={m.workspace_id}>
                        {m.tenant_id} / {m.workspace_id}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {demo &&
                identities.map(([id, title]) => (
                  <button
                    key={id}
                    onClick={() => {
                      showAccount(false);
                      select(id);
                    }}
                  >
                    {title}
                    {token === id && " ✓"}
                  </button>
                ))}
              {login && <button onClick={login}>企业登录</button>}
              {!demo && <button onClick={() => select("")}>退出工作台</button>}
            </div>
          )}
          <button
            className="account-button"
            onClick={() => showAccount(!account)}
            aria-expanded={account}
          >
            <span className="avatar">{name[0].toUpperCase()}</span>
            <span>{name}</span>
            <ChevronDown size={16} />
          </button>
        </div>
      </aside>
      <div className="main-wrap">
        <header className="crumb">
          <button
            className="mobile-menu"
            aria-label="展开导航"
            onClick={() => showDrawer(!drawer)}
          >
            {drawer ? <X /> : <Menu />}
          </button>
          <span>工作空间</span>
          <ChevronRight size={13} />
          <b>{label}</b>
        </header>
        <main className="content">
          <h1>{label}</h1>
          <Notice text={error} />
          {error && (
            <Button variant="secondary" onClick={refresh}>
              重新连接
            </Button>
          )}
          {!me && !error && <p role="status">正在加载工作空间…</p>}
          {me && section === "home" && <Home api={api} />}
          {me && section === "chat" && <Knowledge api={api} />}
          {me && section === "documents" && <Documents api={api} me={me} />}
          {me && section === "vouchers" && <Vouchers api={api} me={me} />}
          {me && section === "projects" && <Projects api={api} me={me} />}
          {me && section === "notebooks" && <Notebooks api={api} me={me} />}
          {me && section === "workflow" && <WorkflowStudio api={api} me={me} />}
          {me && section === "experiments" && <Experiments api={api} />}
          {me && section === "storyboards" && <Storyboards api={api} />}
          {me && section === "marketplace" && <Marketplace api={api} me={me} />}
          {me && section === "runs" && <Runs api={api} />}
          {me &&
            section === "admin" &&
            (me.role === "admin" ? (
              <Admin api={api} />
            ) : (
              <Notice text="当前身份无权管理此工作区。" />
            ))}
        </main>
      </div>
    </div>
  );
}
