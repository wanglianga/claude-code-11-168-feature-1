import { useEffect, useState } from "react";
import type { Member, Snapshot } from "../../types";
import { BreakoutPanel } from "./BreakoutPanel";
import { RoomBoard } from "./RoomBoard";
import { MainHallResults, MyHistory } from "./MainHallResults";

interface Props {
  snap: Snapshot;
  me: Member;
  isHost: boolean;
  notify: (kind: "ok" | "err" | "info", text: string) => void;
  refresh: () => void;
}

type Tab = "rooms" | "board" | "hall";

export function BreakoutView({ snap, me, isHost, notify, refresh }: Props) {
  const bo = snap.breakout!;
  const [tab, setTab] = useState<Tab>("rooms");
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null);

  // Default to the room I belong to, else a room whose invite I have not yet
  // confirmed, else the first room.
  const myPendingRoom = bo.rooms.find((r) => r.myMembership === "PENDING") || null;
  useEffect(() => {
    if (bo.myRoomId) {
      setSelectedRoomId(bo.myRoomId);
      setTab("board");
    } else if (myPendingRoom) {
      setSelectedRoomId(myPendingRoom.id);
      setTab("board");
    } else if (!selectedRoomId && bo.rooms.length > 0) {
      setSelectedRoomId(bo.rooms[0].id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bo.myRoomId, myPendingRoom?.id]);

  const selectedRoom = bo.rooms.find((r) => r.id === selectedRoomId) || null;
  const myRoom = bo.rooms.find((r) => r.id === bo.myRoomId) || null;

  const selectRoom = (id: string) => {
    setSelectedRoomId(id);
    setTab("board");
  };

  return (
    <div className="breakout-view">
      <div className="bo-tabs">
        <button className={tab === "rooms" ? "active" : ""} onClick={() => setTab("rooms")}>
          分房管理
        </button>
        <button className={tab === "board" ? "active" : ""} onClick={() => setTab("board")}
          disabled={!selectedRoom}>
          讨论板{myRoom ? `（${myRoom.name}）` : ""}
        </button>
        <button className={tab === "hall" ? "active" : ""} onClick={() => setTab("hall")}>
          主会成果
          {bo.mainHall.rooms.some((r) => r.pendingAccepted > 0) && (
            <span className="bo-tab-dot" title="有未决受理" />
          )}
        </button>
      </div>

      {tab === "rooms" && (
        <BreakoutPanel breakout={bo} members={snap.members} me={me} isHost={isHost}
          selectedRoomId={selectedRoomId} onSelect={selectRoom} notify={notify}
          onChanged={refresh} />
      )}

      {tab === "board" && selectedRoom && (
        <>
          {bo.rooms.length > 1 && (
            <div className="bo-room-switcher">
              {bo.rooms.map((r) => (
                <button key={r.id}
                  className={`bo-switch ${r.id === selectedRoom.id ? "active" : ""}`}
                  onClick={() => setSelectedRoomId(r.id)}>
                  {r.name}
                  {r.myMembership === "PENDING" && <span className="bo-pill bo-warn">邀请待确认</span>}
                  {r.pendingAccepted > 0 && <span className="bo-pill bo-warn">未决 {r.pendingAccepted}</span>}
                </button>
              ))}
            </div>
          )}
          <RoomBoard room={selectedRoom} me={me} members={snap.members} notify={notify}
            onChanged={refresh} />
          <MyHistory history={bo.myHistory} />
        </>
      )}

      {tab === "hall" && (
        <>
          <MainHallResults hall={bo.mainHall} isHost={isHost} />
          <MyHistory history={bo.myHistory} />
        </>
      )}
    </div>
  );
}
