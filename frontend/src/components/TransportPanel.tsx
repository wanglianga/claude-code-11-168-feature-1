import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { fmtSeconds } from "../lib/format";
import type { PrepParams } from "../types";

interface Props {
  prep: PrepParams;
  loaded: number;
  targetPage: number | null;
  phase: string;
  missing: number[];
  paused: boolean;
  onTogglePause: () => void;
  onCancel: () => void;
}

/**
 * Transport status page: one implemented strategy (near-page window), live
 * per-page transfer progress and the canonical side-by-side comparison of the
 * two candidate routes under identical throughput.
 */
export function TransportPanel({
  prep,
  loaded,
  targetPage,
  phase,
  missing,
  paused,
  onTogglePause,
  onCancel,
}: Props) {
  const [plan, setPlan] = useState<any>(null);
  const [pause, setPause] = useState<any>(null);
  useEffect(() => {
    api.transportPlan().then(setPlan).catch(() => undefined);
    api.pauseScenario().then(setPause).catch(() => undefined);
  }, []);

  const full = plan?.strategies?.find((s: any) => s.key === "FULL_SUITE");
  const near = plan?.strategies?.find((s: any) => s.key === "NEAR_PAGE_WINDOW");

  return (
    <section className="panel transport-panel">
      <div className="panel-title">
        <h3>传输状态</h3>
        <span className="count">近页窗口 · 串行 {Math.round(prep.throughputBps / 1024)}KB/s</span>
      </div>

      <div className="transport-live">
        <div className={`live-chip phase-${phase}`}>
          {phase === "fetching" && missing.length ? `补取第 ${missing.join("、")} 页` : null}
          {phase === "ready" && "窗口就绪"}
          {phase === "stale" && "等待资料"}
          {phase === "cancelled" && "已取消下载"}
          {phase === "error" && "传输错误"}
          {phase === "idle" && "空闲"}
        </div>
        <div className="transport-stats">
          <div>
            <span>已取页</span>
            <strong>
              {loaded} / {prep.pageCount}
            </strong>
          </div>
          <div>
            <span>已取字节</span>
            <strong>{Math.round((loaded * prep.pageSize) / 1024)} KB</strong>
          </div>
          <div>
            <span>当前目标</span>
            <strong>第 {targetPage ?? "—"} 页</strong>
          </div>
          <div>
            <span>距取齐整套</span>
            <strong>{fmtSeconds(prep.fullDeckSeconds)}</strong>
          </div>
        </div>
        <div className="transport-bar">
          <div
            className="fill"
            style={{ width: `${Math.min(100, (loaded / prep.pageCount) * 100)}%` }}
          />
        </div>
        <div className="row">
          <button className={paused ? "primary small" : "ghost small"} onClick={onTogglePause}>
            {paused ? "恢复资料端" : "暂停资料端 2s"}
          </button>
          <button className="ghost small" onClick={onCancel}>
            取消下载
          </button>
        </div>
      </div>

      {plan && (
        <div className="compare">
          <div className="compare-head">两路候选 · 同一网络同一吞吐（不偏袒）</div>
          <table>
            <thead>
              <tr>
                <th>指标</th>
                <th>先取齐整套</th>
                <th className="adopted">近页窗口（采用）</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>加入等待</td>
                <td>{fmtSeconds(full.joinWaitSeconds ?? plan.params.fullDeckSeconds)}</td>
                <td className="adopted">
                  {fmtSeconds(near.joinWaitSeconds ?? plan.params.nearWindowSeconds)}
                </td>
              </tr>
              <tr>
                <td>开始共享第2页即取</td>
                <td>第1–40页</td>
                <td className="adopted">第{plan.params.joinWindowPages?.join("/")}页</td>
              </tr>
              <tr>
                <td>5 秒时已取页</td>
                <td>{full.pagesAt5s} 页（未呈现）</td>
                <td className="adopted">{near.pagesAt5s} 页（呈现第2页）</td>
              </tr>
              <tr>
                <td>跳到第30页未就绪</td>
                <td>{fmtSeconds(full.jumpNotReadySeconds)}</td>
                <td className="adopted">{fmtSeconds(near.jumpNotReadySeconds)}</td>
              </tr>
              <tr>
                <td>第30页呈现时刻</td>
                <td>t={full.firstFarJumpRenderAt}s</td>
                <td className="adopted">t={near.firstFarJumpRenderAt}s</td>
              </tr>
              <tr>
                <td>第二次远跳（12页）</td>
                <td>需再取 {fmtSeconds(full.secondFarJumpDelaySeconds)}</td>
                <td className="adopted">需再取 {fmtSeconds(near.secondFarJumpDelaySeconds)}</td>
              </tr>
              <tr>
                <td>最终呈现页</td>
                <td>第 {full.renderedPagesAtEnd?.join("、")} 页</td>
                <td className="adopted">第 {near.renderedPagesAtEnd?.join("、")} 页</td>
              </tr>
            </tbody>
          </table>
          <p className="compare-note">{near.label}</p>
        </div>
      )}

      {pause && (
        <div className="pause-card">
          <span className="k">资料端暂停 2 秒</span>
          <p>
            暂停期间共享消息仍可达，已取页照常可看，未取页必须等待；
            取消下载不会让你离会，重连后重新对齐当前获准共享状态。
          </p>
          <span className="small">
            未取页恢复可用：第 {pause.pauseAtSeconds}s + {pause.pauseSeconds}s + 0.75s ={" "}
            {fmtSeconds(pause.unloadedReadyAtSeconds)} 时刻
          </span>
        </div>
      )}
    </section>
  );
}
