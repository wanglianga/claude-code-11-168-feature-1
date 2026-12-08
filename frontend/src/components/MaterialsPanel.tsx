import { useRef, useState } from "react";
import { api } from "../lib/api";
import { fmtBytes } from "../lib/format";
import type { DeckSummary, Marker } from "../types";

/**
 * Host material control + per-user personal markers. Uploads always land as a
 * CANDIDATE deck; the host must explicitly activate the switch. Markers are
 * bound to deck+page, so a personal marker on the old suite never slides onto
 * the new suite's same page number.
 */
export function MaterialsPanel({
  isHost,
  decks,
  activeDeckId,
  markerDeckId,
  markers,
  canMark,
  onUpload,
  onSimulated,
  onActivate,
  onDiscard,
  onAddMarker,
}: {
  isHost: boolean;
  decks: DeckSummary[];
  activeDeckId: string | null;
  markerDeckId: string | null;
  markers: Marker[];
  canMark: boolean;
  onUpload: (f: File) => Promise<void>;
  onSimulated: () => Promise<void>;
  onActivate: (d: DeckSummary) => Promise<void>;
  onDiscard: (d: DeckSummary) => Promise<void>;
  onAddMarker: (note: string) => Promise<void>;
}) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const guard = async (key: string, fn: () => Promise<void>) => {
    setErr(null);
    setBusy(key);
    try {
      await fn();
    } catch (e: any) {
      setErr(e?.message || "操作失败");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="panel materials-panel">
      <div className="panel-title">
        <h3>资料套</h3>
        <span className="count">{decks.length} 套</span>
      </div>

      {isHost && (
        <div className="upload-row">
          <input
            ref={fileRef}
            type="file"
            accept=".svg,.png,.jpg,.jpeg,.webp,.zip"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) guard("upload", () => onUpload(f));
              e.target.value = "";
            }}
          />
          <button className="ghost small" disabled={busy === "upload"} onClick={() => fileRef.current?.click()}>
            上传资料（候选）
          </button>
          <button className="ghost small" disabled={busy === "sim"} onClick={() => guard("sim", onSimulated)}>
            导入模拟资料
          </button>
        </div>
      )}
      {isHost && (
        <p className="hint tiny">
          支持安全 SVG / PNG / JPEG / WebP / 成套 ZIP；HTML 与脚本不会被执行。
          上传后先成为候选，需点击“切换”才正式共享。
        </p>
      )}

      <ul className="deck-list">
        {decks.map((d) => {
          const isActive = d.id === activeDeckId;
          return (
            <li key={d.id} className={`deck ${isActive ? "active" : "candidate"}`}>
              <div className="deck-main">
                <span className={`deck-badge ${d.status.toLowerCase()}`}>
                  {d.status === "ACTIVE" ? "共享中" : "候选"}
                </span>
                <div>
                  <strong>{d.title}</strong>
                  <span className="sub">
                    {d.pageCount} 页 · {d.source === "SIMULATION" ? "模拟传输" : d.source === "UPLOAD" ? "本地上传" : d.source}
                  </span>
                </div>
              </div>
              {isHost && (
                <div className="deck-actions">
                  {!isActive && (
                    <button
                      className="primary tiny"
                      disabled={busy === d.id}
                      onClick={() => guard(d.id, () => onActivate(d))}
                    >
                      切换共享
                    </button>
                  )}
                  {!isActive && (
                    <button
                      className="ghost tiny"
                      disabled={busy === d.id}
                      onClick={() => guard(d.id, () => onDiscard(d))}
                    >
                      丢弃
                    </button>
                  )}
                </div>
              )}
            </li>
          );
        })}
        {decks.length === 0 && <li className="empty">暂无资料</li>}
      </ul>

      <div className="markers">
        <div className="panel-sub">
          <h4>我的标记</h4>
          <span className="small">按套号+页号绑定</span>
        </div>
        {canMark && (
          <div className="marker-add">
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder={markerDeckId ? "给当前页写备注…" : "当前没有可标记的资料页"}
              disabled={!markerDeckId || busy === "note"}
              maxLength={200}
            />
            <button
              className="ghost small"
              disabled={!markerDeckId || busy === "note" || !note.trim()}
              onClick={() =>
                guard("note", async () => {
                  await onAddMarker(note.trim());
                  setNote("");
                })
              }
            >
              标记
            </button>
          </div>
        )}
        <ul className="marker-list">
          {markers.map((k) => (
            <li key={k.id}>
              <span className="marker-page">P{k.page}</span>
              <span className="marker-note">{k.note}</span>
              <span className="marker-deck">{k.deckId === activeDeckId ? "当前套" : "旧套"}</span>
            </li>
          ))}
          {markers.length === 0 && <li className="empty">还没有标记</li>}
        </ul>
      </div>

      {err && <div className="error-box">{err}</div>}
    </section>
  );
}
