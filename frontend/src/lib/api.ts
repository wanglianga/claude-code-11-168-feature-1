/** Typed fetch wrapper around the JSON API (cookie sessions). */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    credentials: "same-origin",
    ...init,
    headers:
      init.body instanceof FormData
        ? undefined
        : { "Content-Type": "application/json", ...(init.headers as any) },
  });
  const text = await res.text();
  let body: any = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (!res.ok) {
    throw new ApiError(res.status, body?.detail || body?.error || `请求失败（${res.status}）`);
  }
  return (body?.data ?? body) as T;
}

const post = (path: string, data?: any) =>
  request<any>(path, { method: "POST", body: data === undefined ? undefined : JSON.stringify(data) });

export const api = {
  createMeeting: (title: string) => post("/meetings", { title }),
  join: (inviteCode: string, name: string) => post("/join", { inviteCode, name }),
  me: () => request<any>("/me"),
  leave: () => post("/leave"),
  approve: (userId: string) => post(`/members/${encodeURIComponent(userId)}/approve`),
  revoke: (userId: string) => post(`/members/${encodeURIComponent(userId)}/revoke`),
  endMeeting: () => post("/meeting/end"),
  deckMeta: (deckId: string) => request<any>(`/decks/${encodeURIComponent(deckId)}`),
  ensureSimulated: () => post("/decks/simulated"),
  uploadDeck: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<any>("/decks/upload", { method: "POST", body: form });
  },
  activateDeck: (deckId: string) => post("/decks/activate", { deckId }),
  discardDeck: (deckId: string) => post(`/decks/${encodeURIComponent(deckId)}/discard`),
  share: (page: number, x?: number, y?: number) => post("/share", { page, x, y }),
  clearPointer: () => post("/share/pointer/clear"),
  requestControl: (userId: string) => post("/control/request", { userId }),
  respondControl: (accept: boolean) => post("/control/respond", { accept }),
  cancelControl: () => post("/control/cancel"),
  returnControl: () => post("/control/return"),
  setView: (deckId: string, mode: "FOLLOW" | "SELF", page?: number) =>
    post("/view", { deckId, mode, page: page ?? null }),
  prepFetch: (deckId: string, pages: number[]) => post("/prep/fetch", { deckId, pages }),
  prepCancel: (deckId: string) => post("/prep/cancel", { deckId, pages: [] }),
  addMarker: (deckId: string, page: number, note: string) => post("/markers", { deckId, page, note }),
  markers: () => request<any[]>("/markers"),
  transportPlan: () => request<any>("/transport/plan"),
  pauseScenario: () => request<any>("/transport/pause-scenario"),
  pageUrl: (deckId: string, page: number) =>
    `/api/decks/${encodeURIComponent(deckId)}/pages/${page}`,

  // ----------------------------------------------------------- breakout rooms
  createRoom: (name: string, leaderUserId?: string | null) =>
    post("/breakout/rooms", { name, leaderUserId: leaderUserId ?? null }),
  listRooms: () => request<any>("/breakout/rooms"),
  inviteMembers: (roomId: string, userIds: string[]) =>
    post(`/breakout/rooms/${encodeURIComponent(roomId)}/invite`, { userIds }),
  respondInvite: (roomId: string, accept: boolean) =>
    post(`/breakout/rooms/${encodeURIComponent(roomId)}/invite/respond`, { accept }),
  cancelInvite: (roomId: string, userId: string) =>
    post(`/breakout/rooms/${encodeURIComponent(roomId)}/invite/cancel`, { userId }),
  leaveRoom: (roomId: string) => post(`/breakout/rooms/${encodeURIComponent(roomId)}/leave`),
  designate: (roomId: string, userId: string, kind: "LEADER" | "DEPUTY") =>
    post(`/breakout/rooms/${encodeURIComponent(roomId)}/designate`, { userId, kind }),
  sealRoom: (roomId: string) => post(`/breakout/rooms/${encodeURIComponent(roomId)}/seal`),
  endAllRooms: () => post("/breakout/end-all"),
  revokeRoom: (roomId: string) => post(`/breakout/rooms/${encodeURIComponent(roomId)}/revoke`),
  board: (roomId: string) =>
    request<any>(`/breakout/rooms/${encodeURIComponent(roomId)}/board`),
  boardPost: (
    roomId: string,
    clientOpId: string,
    content: string,
    opts: { settleAfter?: number; failAfter?: number | null } = {},
  ) =>
    post(`/breakout/rooms/${encodeURIComponent(roomId)}/board`, {
      clientOpId,
      content,
      settleAfter: opts.settleAfter ?? 0,
      failAfter: opts.failAfter ?? null,
    }),
  boardVerify: (roomId: string, clientOpId: string) =>
    post(`/breakout/rooms/${encodeURIComponent(roomId)}/board/verify`, { clientOpId }),
  summary: (roomId: string) =>
    request<any>(`/breakout/rooms/${encodeURIComponent(roomId)}/summary`),
  summaryAdd: (roomId: string, text: string, writeId?: string | null) =>
    post(`/breakout/rooms/${encodeURIComponent(roomId)}/summary`, { text, writeId: writeId ?? null }),
  summaryDecide: (itemId: string, publish: boolean) =>
    post(`/breakout/summary/${encodeURIComponent(itemId)}/decide`, { publish }),
  mainHall: () => request<any>("/breakout/main-hall"),
  myHistory: () => request<any[]>("/breakout/my-history"),
  settleNow: () => post("/breakout/settle"),
};

export async function fetchPageBytes(deckId: string, page: number, signal?: AbortSignal) {
  const res = await fetch(api.pageUrl(deckId, page), { credentials: "same-origin", signal });
  if (!res.ok) {
    let msg = `资料页加载失败（${res.status}）`;
    try {
      const j = await res.json();
      if (j?.detail) msg = j.detail;
    } catch {}
    throw new ApiError(res.status, msg);
  }
  const blob = await res.blob();
  return { blob, sha: res.headers.get("X-Page-Sha") || "", size: blob.size };
}
