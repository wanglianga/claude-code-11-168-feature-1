import { useState } from "react";
import { api, ApiError } from "../lib/api";

/**
 * Entry screen: create a meeting (host) or join by invite code (participant).
 * Success stores only the session cookie; membership state always comes from
 * the server, never from what this tab last displayed.
 */
export function Lobby({ onReady }: { onReady: (kind: "host" | "join") => void }) {
  const [tab, setTab] = useState<"join" | "create">("join");
  const [title, setTitle] = useState("");
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (tab === "create") {
        await api.createMeeting(title || "产品评审会");
        onReady("host");
      } else {
        if (!code.trim()) throw new Error("请输入邀请码");
        await api.join(code.trim(), name);
        onReady("join");
      }
    } catch (e: any) {
      setError(e instanceof ApiError ? e.message : e?.message || "操作失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="lobby">
      <div className="lobby-hero">
        <div className="brand">
          <span className="brand-mark">随会</span>
          <span className="brand-sub">远程跟会演示协作</span>
        </div>
        <h1>
          主持人在同一页，
          <br />
          每个人看自己的那一页。
        </h1>
        <p className="hero-desc">
          资料先在本地取齐再呈现；指针只落在同一套资料的同一页。
          跟随、自由浏览、控制交接和断线恢复，全部由服务端状态决定。
        </p>
        <div className="hero-points">
          <div>
            <strong>近页准备</strong>
            <span>当前页 ±1，远跳再补</span>
          </div>
          <div>
            <strong>控制唯一</strong>
            <span>交接需接受，旧人仍有效</span>
          </div>
          <div>
            <strong>按权限</strong>
            <span>撤权后旧会话失效</span>
          </div>
        </div>
      </div>

      <form className="lobby-card" onSubmit={submit}>
        <div className="tabs">
          <button
            type="button"
            className={tab === "join" ? "active" : ""}
            onClick={() => setTab("join")}
          >
            加入会议
          </button>
          <button
            type="button"
            className={tab === "create" ? "active" : ""}
            onClick={() => setTab("create")}
          >
            发起会议
          </button>
        </div>

        {tab === "join" ? (
          <>
            <label>
              邀请码
              <input
                value={code}
                onChange={(e) => setCode(e.target.value.toUpperCase())}
                placeholder="例如 R1A2B3"
                autoFocus
              />
            </label>
            <label>
              你的名字
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="参会者姓名" />
            </label>
            <p className="hint">加入后先进入等待区，主持人批准后才能看到资料。</p>
          </>
        ) : (
          <>
            <label>
              会议名称
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="产品评审会"
                autoFocus
              />
            </label>
            <p className="hint">
              发起后你会得到邀请码和主持控制权；默认在等待区批准参会者。
            </p>
          </>
        )}

        {error && <div className="error-box">{error}</div>}

        <button className="primary" type="submit" disabled={busy}>
          {busy ? "处理中…" : tab === "create" ? "创建会议" : "加入会议"}
        </button>
      </form>
    </div>
  );
}
