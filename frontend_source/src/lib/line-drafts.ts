/** Medicine photos the patient sent on LINE, read and waiting: one row is one session (app/routers/api_line_drafts.py). */
export interface LineDraftRow {
  id: string;
  created_at: string;
  /** When the session closes by itself; older servers do not send it. */
  expires_at?: string;
  count: number;
}

/** The waiting LINE lists, newest first; [] when there are none or the list can't be read. */
export async function lineDraftRows(headers: Record<string, string>): Promise<LineDraftRow[]> {
  if (!headers.Authorization) return [];
  try {
    const res = await fetch('/api/line-drafts', { headers });
    if (!res.ok) return [];
    const list: unknown = await res.json();
    return Array.isArray(list) ? (list as LineDraftRow[]) : [];
  } catch {
    return [];
  }
}

/** Whole hours and minutes until `expiresAt`; null when it is missing, unreadable or already past. */
export function timeLeft(expiresAt: string | undefined, now: number): { hours: number; minutes: number } | null {
  if (!expiresAt) return null;
  const left = new Date(expiresAt).getTime() - now;
  if (!Number.isFinite(left) || left <= 0) return null;
  const minutes = Math.floor(left / 60000);
  return { hours: Math.floor(minutes / 60), minutes: minutes % 60 };
}

const WANTED_KEY = 'medcare.lineDraftWanted';
const DRAFT_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * LINE's "Open the app" button opens /scan?line=<id>. A browser that is not logged in is sent to the login page
 * and then to the dashboard, and the address is lost on the way: the wanted list is kept here (this browser
 * session only), so the dashboard's pop-up offers that list and not another one.
 */
export function rememberWantedLineDraft(pathname: string, search: string): void {
  if (pathname !== '/scan') return;
  const id = new URLSearchParams(search).get('line');
  if (!id || !DRAFT_ID.test(id)) return;
  try {
    sessionStorage.setItem(WANTED_KEY, id);
  } catch {
    // Private mode: the pop-up then offers the newest waiting list.
  }
}

export function wantedLineDraft(): string | null {
  try {
    const id = sessionStorage.getItem(WANTED_KEY);
    return id && DRAFT_ID.test(id) ? id : null;
  } catch {
    return null;
  }
}

export function forgetWantedLineDraft(): void {
  try {
    sessionStorage.removeItem(WANTED_KEY);
  } catch {
    // nothing to forget
  }
}
