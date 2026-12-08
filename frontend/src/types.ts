export type Role = "HOST" | "PARTICIPANT";
export type MemberStatus = "WAITING" | "ADMITTED" | "REMOVED";

export interface MeetingInfo {
  id: string;
  title: string;
  inviteCode: string;
  hostId: string;
  ip: string;
  ended: boolean;
  hostConnected: boolean;
  createdAt: number;
}

export interface Member {
  id: string;
  name: string;
  role: Role;
  status: MemberStatus;
  online: boolean;
  joinedAt: number;
  admitted: boolean;
}

export interface DeckSummary {
  id: string;
  title: string;
  status: "ACTIVE" | "CANDIDATE";
  pageCount: number;
  fromTransport: boolean;
  source: string;
  createdAt: number;
  activatedAt: number | null;
}

export interface PageMeta {
  page: number;
  kind: "SVG" | "IMAGE";
  mime: string;
  width: number;
  height: number;
  title: string;
  text: string;
  size: number;
  sha: string;
}

export interface DeckMeta {
  deckId: string;
  title: string;
  status: "ACTIVE" | "CANDIDATE";
  fromTransport: boolean;
  source: string;
  pageCount: number;
  width: number;
  height: number;
  byteSize: number;
  pages: PageMeta[];
}

export interface Pointer {
  deckId: string;
  page: number;
  x: number;
  y: number;
}

export interface ShareState {
  deckId: string | null;
  page: number;
  rev: number;
  pointer: Pointer | null;
  controlKind: "HOST" | "DELEGATED";
  controllerId: string | null;
  hostConnected: boolean;
  controlAlert: boolean;
  handover: { fromUserId: string; toUserId: string } | null;
}

export interface TransferState {
  mode: "FOLLOW" | "SELF";
  loadedPages: number[];
  queue: number[];
  ready: boolean;
  cancelled: boolean;
  pausedUntil: number;
  strategy: string;
}

export interface PrepParams {
  strategy: string;
  windowOffsets: number[];
  pageSize: number;
  pageCount: number;
  throughputBps: number;
  perPageSeconds: number;
  fullDeckBytes: number;
  fullDeckSeconds: number;
  nearWindowBytes: number;
  nearWindowSeconds: number;
  startPage: number;
  jumpPage: number;
  jumpAtSeconds: number;
  joinWindowPages: number[];
  jumpWindowPages: number[];
}

export interface Snapshot {
  meeting: MeetingInfo;
  members: Member[];
  decks: DeckSummary[];
  share: ShareState;
  transfers: Record<string, Record<string, TransferState>>;
  prep: PrepParams;
  breakout?: BreakoutState;
  serverTime: number;
  me: { id: string; name: string; role: Role; status: MemberStatus };
  inviteCode: string;
}

export interface Marker {
  id: string;
  deckId: string;
  page: number;
  note: string;
  createdAt: number;
}

// ------------------------------------------------------------- breakout rooms
export type RoomStatus = "OPEN" | "SEALED" | "CLOSED" | "REVOKED";
export type MembershipStatus = "PENDING" | "MEMBER" | "LEFT";
export type WriteOpStatus = "ACCEPTED" | "SUCCEEDED" | "FAILED";
export type LeaderKind = "LEADER" | "DEPUTY";

export interface RoomMember {
  userId: string;
  name: string;
  status: MembershipStatus;
  online: boolean;
  invitedAt: number;
  confirmedAt: number | null;
}

export interface Leadership {
  id: string;
  userId: string;
  kind: LeaderKind;
  grantedBy: string;
  status: "ACTIVE" | "SUPERSEDED" | "REVOKED";
  createdAt: number;
  endedAt: number | null;
}

export interface BreakoutRoom {
  id: string;
  name: string;
  status: RoomStatus;
  leaderId: string | null;
  deputyId: string | null;
  createdAt: number;
  sealedAt: number | null;
  closedAt: number | null;
  revokedAt: number | null;
  memberCount: number;
  pendingCount: number;
  pendingAccepted: number;
  myMembership: MembershipStatus | null;
  members: RoomMember[];
  leadership: Leadership[];
}

export interface BoardWrite {
  id: string;
  roomId: string;
  authorId: string;
  clientOpId: string;
  content: string;
  opStatus: WriteOpStatus;
  failReason: string | null;
  createdRoomStatus: string;
  createdAt: number;
  resolvedAt: number | null;
  duplicated: boolean;
}

export interface BoardView {
  roomId: string;
  roomStatus: RoomStatus;
  writable: boolean;
  writes: BoardWrite[];
}

export interface SummaryCitation {
  clientOpId: string;
  opStatus: WriteOpStatus;
  failReason: string | null;
}

export interface SummaryItem {
  id: string;
  roomId: string;
  writeId: string | null;
  text: string;
  publish: boolean;
  decidedBy: string | null;
  decidedAt: number | null;
  citation: SummaryCitation | null;
}

export interface Deliverable {
  id: string;
  kind: "DRAFT" | "SUPPLEMENT";
  seq: number;
  status: string;
  createdAt: number;
  pendingAccepted: number;
  failedCount: number;
  note: string;
  diffAdded: string[];
  diffWriteIds: string[];
  items: SummaryItem[];
}

export interface HallFailure {
  clientOpId: string;
  reason: string | null;
  cited: boolean;
}

export interface MainHallRoom {
  roomId: string;
  roomName: string;
  roomStatus: RoomStatus;
  pendingAccepted: number;
  failedCount: number;
  failures: HallFailure[];
  deliverables: Deliverable[];
}

export interface MainHall {
  returnMode: string;
  rooms: MainHallRoom[];
}

export interface MyHistoryLine extends BoardWrite {
  roomName: string;
  roomStatus: RoomStatus;
}

export interface BreakoutState {
  returnMode: string;
  myRoomId: string | null;
  rooms: BreakoutRoom[];
  mainHall: MainHall;
  myHistory: MyHistoryLine[];
}
