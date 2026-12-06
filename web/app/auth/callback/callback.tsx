"use client";
import { useEffect, useRef, useState } from "react";
import { identityProvider } from "../../../lib/oidc";
import type { LoginConfig } from "../../../lib/types";
import { message } from "../../../lib/api";
export function Callback({ config }: { config: LoginConfig }) {
  const [error, setError] = useState("");
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    identityProvider(config)
      .signinRedirectCallback()
      .then(() => location.replace("/"))
      .catch((e) => setError(message(e)));
  }, [config]);
  return (
    <main className="login">
      <h1>{error ? "登录未完成" : "正在验证身份…"}</h1>
      <p role="alert">{error}</p>
      {error && <a href="/">返回工作台</a>}
    </main>
  );
}
