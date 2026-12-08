import type { Member, ShareState } from "../types";

interface Props {
  members: Member[];
  me: Member | undefined;
  share: ShareState;
  isHost: boolean;
  busyId?: string | null;
  onApprove: (m: Member) => void;
  onRevoke: (m: Member) => void;
  onPickController: (m: Member) => void;
  onReturnControl: () => void;
  onCancelHandover: () => void;
  onRespondHandover: (accept: boolean) => void;
}

/** Member roster with roles, admission state and the single control owner. */
export function MemberPanel({
  members,
  me,
  share,
  isHost,
  busyId,
  onApprove,
  onRevoke,
  onPickController,
  onReturnControl,
  onCancelHandover,
  onRespondHandover,
}: Props) {
  const controller = members.find((m) => m.id === share.controllerId);
  const ho = share.handover;
  const handoverTo = ho ? members.find((m) => m.id === ho.toUserId) : null;
  const handoverFrom = ho ? members.find((m) => m.id === ho.fromUserId) : null;
  const incoming = me && ho && ho.toUserId === me.id ? ho : null;
  const outgoing = me && ho && ho.fromUserId === me.id ? ho : null;
  const canControlAny = me?.role === "HOST" || share.controllerId === me?.id;

  return (
    <section className="panel members-panel">
      <div className="panel-title">
        <h3>成员</h3>
        <span className="count">{members.filter((m) => m.status !== "REMOVED").length} 人在会</span>
      </div>

      <div className={`control-card kind-${share.controlKind.toLowerCase()}`}>
        <div className="control-line">
          <span className="k">演示控制</span>
          <span className="v">
            {controller ? controller.name : "—"}
            <span className="small">
              {share.controlKind === "HOST" ? "主持人" : "已交接"}
            </span>
          </span>
        </div>
        {!share.hostConnected && (
          <div className="alert-line">
            主持人已掉线：共享页保持在第 {share.page} 页，控制待交接；不会自动转给任一客户端。
          </div>
        )}
        {incoming && (
          <div className="handover-in">
            <p>
              {handoverFrom?.name || "对方"} 想把演示控制交给你。你需要明确<b>接受</b>后才会生效。
            </p>
            <div className="row">
              <button className="primary small" onClick={() => onRespondHandover(true)}>
                接受控制权
              </button>
              <button className="ghost small" onClick={() => onRespondHandover(false)}>
                婉拒
              </button>
            </div>
          </div>
        )}
        {outgoing && (
          <div className="handover-out">
            <p>
              已向 {handoverTo?.name} 发出交接请求，等待对方接受。旧控制人仍保持控制。
            </p>
            <button className="ghost small" onClick={onCancelHandover}>
              撤销请求
            </button>
          </div>
        )}
        {share.controlKind === "DELEGATED" && share.controllerId === me?.id && !share.handover && (
          <div className="row">
            <button className="ghost small" onClick={onReturnControl}>
              交回主持
            </button>
          </div>
        )}
        {share.controlAlert && me?.role === "HOST" && (
          <div className="alert-line soft">你暂时离线过：共享页仍为你上次页，重连后已对齐。</div>
        )}
      </div>

      <ul className="member-list">
        {members.map((m) => {
          const isController = share.controllerId === m.id;
          return (
            <li key={m.id} className={`member status-${m.status.toLowerCase()}`}>
              <div className="member-main">
                <span className={`avatar ${m.role === "HOST" ? "host" : ""}`}>
                  {m.name.slice(0, 1)}
                </span>
                <div className="member-info">
                  <div className="name-row">
                    <strong>{m.name}</strong>
                    {m.id === me?.id && <span className="tag me">你</span>}
                    {m.role === "HOST" ? (
                      <span className="tag host">主持人</span>
                    ) : (
                      <span className="tag">参会者</span>
                    )}
                    {isController && <span className="tag control">控制中</span>}
                  </div>
                  <div className="sub-row">
                    <span className={`dot ${m.online ? "on" : "off"}`} />
                    {m.online ? "在线" : "离线"}
                    <span className="sep">·</span>
                    <span className={`badge ${m.status.toLowerCase()}`}>
                      {m.status === "WAITING" ? "等待区" : m.status === "ADMITTED" ? "已入场" : "已移出"}
                    </span>
                    {isController && share.handover && share.handover.toUserId !== m.id && (
                      <span className="small">（交接中，控制仍有效）</span>
                    )}
                  </div>
                </div>
              </div>
              {isHost && m.role === "PARTICIPANT" && (
                <div className="member-actions">
                  {m.status === "WAITING" && (
                    <>
                      <button className="primary tiny" disabled={busyId === m.id} onClick={() => onApprove(m)}>
                        批准入场
                      </button>
                      <button className="ghost tiny" disabled={busyId === m.id} onClick={() => onRevoke(m)}>
                        拒绝
                      </button>
                    </>
                  )}
                  {m.status === "ADMITTED" && (
                    <>
                      {canControlAny && share.controllerId === me?.id && !share.handover && (
                        <button className="ghost tiny" onClick={() => onPickController(m)}>
                          交给 TA 控制
                        </button>
                      )}
                      <button className="danger tiny" disabled={busyId === m.id} onClick={() => onRevoke(m)}>
                        移出
                      </button>
                    </>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
