/**
 * Participant waiting area. Nothing about the material is exposed here: the
 * client does not even request deck metadata until the server reports
 * ADMITTED in the snapshot. Revocation flips the session to WAITING/REMOVED
 * server-side, and this component then shows the removed state instead.
 */
export function WaitingRoom({
  meetingTitle,
  hostName,
  status,
  removed,
  onLeave,
}: {
  meetingTitle: string;
  hostName: string;
  status: "WAITING" | "ADMITTED" | "REMOVED";
  removed: boolean;
  onLeave: () => void;
}) {
  if (removed) {
    return (
      <div className="waiting">
        <div className="waiting-card removed">
          <h2>你已被移出会议</h2>
          <p>
            主持人撤回了你的入场许可。新的资料与共享操作对你已停止；
            此前已下载到本机的页面只会作为已披露副本保留说明，远程移会无法消除本机副本。
          </p>
          <button className="ghost" onClick={onLeave}>
            退出
          </button>
        </div>
      </div>
    );
  }
  return (
    <div className="waiting">
      <div className="waiting-card">
        <div className="pulse-ring" />
        <h2>等待主持人批准入场</h2>
        <p>
          你已进入「{meetingTitle}」的等待区。批准后你才能获取资料并跟随
          主持人 <strong>{hostName}</strong> 的演示；未获准期间不会下载任何资料页。
        </p>
        <div className="waiting-meta">
          <span className="badge waiting">等待区</span>
          <span>资料与共享内容对等待成员不可见</span>
        </div>
        <button className="ghost" onClick={onLeave}>
          离开等待区
        </button>
      </div>
    </div>
  );
}
