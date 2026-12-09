"use client";

import { createContext, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react";

type Account = { mode: "demo" | "session"; username?: string; review_role?: "owner" | "second" | "adjudicator" };
const AccountContext = createContext<Account>({ mode: "demo" });
const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
export const useAccount = () => useContext(AccountContext);

export function AccountSession({ children }: { children: ReactNode }) {
  const [account, setAccount] = useState<Account | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const response = await fetch(api + "/api/auth/me", { cache: "no-store" });
    if (response.status === 401) { setAccount(null); return; }
    if (!response.ok) throw new Error("暂时无法读取账号状态。");
    setAccount(await response.json());
  }

  useEffect(() => {
    refresh().catch(() => setError("无法连接后端。请确认服务已启动，然后刷新页面。")).finally(() => setLoading(false));
  }, []);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    const form = new FormData(event.currentTarget);
    try {
      const result = await fetch(api + "/api/auth/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: form.get("username"), password: form.get("password") }),
      });
      if (!result.ok) throw new Error(result.status === 401 ? "用户名或密码有误。" : "当前无法登录。");
      await refresh();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setBusy(true);
    setError("");
    try {
      const result = await fetch(api + "/api/auth/logout", { method: "POST" });
      if (!result.ok) throw new Error("退出失败，请重试。");
      setAccount(null);
      window.location.replace("/");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <main className="workspace"><p role="status">正在连接 DevFlow RAG…</p></main>;
  if (!account) return <main className="workspace">
    <section className="panel retrieval-lab-form"><h1>登录 DevFlow RAG</h1>
      <form className="retrieval-lab-form" onSubmit={login}>
        <label>用户名<input name="username" autoComplete="username" required maxLength={64} /></label>
        <label>密码<input name="password" type="password" autoComplete="current-password" required maxLength={256} /></label>
        <button disabled={busy}>登录</button>
        {error && <p role="alert">{error}</p>}
      </form>
    </section>
  </main>;

  return <AccountContext.Provider value={account}>
    {account.mode === "session" && <aside className="session-bar" aria-label="当前账号">
      <span>{account.username}</span><button type="button" disabled={busy} onClick={() => void logout()}>退出登录</button>
      {error && <p role="alert">{error}</p>}
    </aside>}
    {children}
  </AccountContext.Provider>;
}
