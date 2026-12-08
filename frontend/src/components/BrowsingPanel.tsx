import { fmtBytes } from "../lib/format";
import type { DeckMeta } from "../types";

/**
 * Personal page grid. Clicking a page switches THIS user into SELF mode and
 * fetches that page's near window; the meeting shared page and everyone else
 * are untouched. The "回到跟随" button re-aligns to the shared page only after
 * the shared window is obtained.
 */
export function BrowsingPanel({
  deck,
  loadedPages,
  followPage,
  mode,
  onOpen,
  onFollow,
  followsHost,
}: {
  deck: DeckMeta | null;
  loadedPages: number[];
  followPage: number;
  mode: "FOLLOW" | "SELF";
  onOpen: (page: number) => void;
  onFollow: () => void;
  followsHost: boolean;
}) {
  const loaded = new Set(loadedPages);
  return (
    <section className="panel browse-panel">
      <div className="panel-title">
        <h3>资料浏览</h3>
        <span className={`mode-chip ${mode.toLowerCase()}`}>
          {mode === "FOLLOW" ? "跟随主持人" : "自由浏览"}
        </span>
      </div>
      {mode === "SELF" && (
        <div className="self-banner">
          你正在自行浏览；你的翻页不会改变其他人的画面。
          <button className="primary small" onClick={onFollow}>
            回到跟随（第 {followPage} 页）
          </button>
        </div>
      )}
      {mode === "FOLLOW" && !followsHost && (
        <div className="self-banner warn">正在对齐主持人的当前页，请稍候…</div>
      )}
      <div className="page-grid">
        {(deck?.pages || []).map((p) => {
          const isLoaded = loaded.has(p.page);
          const isShared = p.page === followPage;
          return (
            <button
              key={p.page}
              className={`page-cell ${isLoaded ? "loaded" : "unloaded"} ${isShared ? "shared" : ""}`}
              onClick={() => onOpen(p.page)}
              title={`第 ${p.page} 页 · ${isLoaded ? "已取" : "未取"}`}
            >
              <span className="num">{p.page}</span>
              <span className="size">{Math.round(p.size / 1024)}KB</span>
              {isLoaded && <span className="tick">✓</span>}
              {isShared && <span className="shared-tag">共享</span>}
            </button>
          );
        })}
        {!deck && <div className="empty">暂无资料</div>}
      </div>
      <div className="browse-foot">
        <span>
          已取 {loadedPages.length} 页 · {fmtBytes(loadedPages.length * 10 * 1024)}
        </span>
        <span>未取页需先补取，取齐才呈现</span>
      </div>
    </section>
  );
}
