/**
 * Material preparation: ONLY ONE strategy — NEAR_PAGE_WINDOW.
 *
 * When a participant must render a page P of deck D, they need P-1, P, P+1
 * (clamped to the suite). Pages are fetched strictly serially at the link
 * throughput (the server-side harness measures serial throughput; the browser
 * sees bytes arrive from the same endpoint). Nothing is rendered until every
 * page in the window has arrived. Already-loaded pages stay viewable while a
 * new window is being fetched, and switching to a page whose window is loaded
 * renders immediately.
 */
export const PAGE_BPS = 40 * 1024;
export const PAGE_SIZE = 10 * 1024;
export const PER_PAGE_SECONDS = PAGE_SIZE / PAGE_BPS;

export interface LoadedPage {
  page: number;
  sha: string;
  url: string;
  size: number;
}

export interface PrepStatus {
  deckId: string;
  targetPage: number;
  mode: "FOLLOW" | "SELF";
  window: number[];
  missing: number[];
  inFlight: boolean;
  blockedReason: string | null;
  lastError: string | null;
  /** Human-readable description of the current transport phase. */
  phase: "idle" | "fetching" | "ready" | "stale" | "cancelled" | "error";
}

export function windowFor(page: number, pageCount: number): number[] {
  return [page - 1, page, page + 1].filter((p) => p >= 1 && p <= pageCount);
}

export function loadedBytes(pages: number): number {
  return pages * PAGE_SIZE;
}

export function secondsFor(pages: number): number {
  return pages * PER_PAGE_SECONDS;
}

/** Pointer is drawn only when the pinned deck+page match what is displayed. */
export function pointerApplies(
  pointer: { deckId: string; page: number; x: number; y: number } | null,
  deckId: string | null,
  page: number | null,
): boolean {
  return !!(pointer && deckId && page !== null && pointer.deckId === deckId && pointer.page === page);
}

export class PageStore {
  deckId: string;
  pages = new Map<number, LoadedPage>();
  pending = new Map<number, AbortController>();
  objectUrls: string[] = [];

  constructor(deckId: string) {
    this.deckId = deckId;
  }

  has(page: number) {
    return this.pages.has(page);
  }

  loadedPages(): number[] {
    return [...this.pages.keys()].sort((a, b) => a - b);
  }

  clear() {
    for (const url of this.objectUrls) URL.revokeObjectURL(url);
    this.objectUrls = [];
    this.pages.clear();
  }

  add(page: number, blob: Blob, sha: string) {
    if (this.pages.has(page)) return this.pages.get(page)!;
    const url = URL.createObjectURL(blob);
    this.objectUrls.push(url);
    const rec: LoadedPage = { page, sha, url, size: blob.size };
    this.pages.set(page, rec);
    return rec;
  }

  cancelAll() {
    for (const ac of this.pending.values()) ac.abort();
    this.pending.clear();
  }
}
