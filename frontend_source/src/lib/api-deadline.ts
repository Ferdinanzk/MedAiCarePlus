// api-deadline.ts: a request to the server that has an end. The laptop's server is reached through a tunnel, and fetch by
// itself waits for minutes when an answer gets lost: a page that waits for it can do nothing meanwhile.

/** How long a person waits for an answer before the page says that none came. */
export const ANSWER_MS = 10_000;

export interface Answer {
  /** 2xx. */
  ok: boolean;
  /** null: no whole answer came, too late or lost on the way. */
  status: number | null;
  /** The JSON of the answer, also of a refusal ({ detail }); null when there is none. */
  body: unknown;
  /** Nobody knows whether the server did it: no answer, a 408 or a 5xx. Only something the server does once, however often it is
   *  asked, may be sent again. */
  unknown: boolean;
  /** The whole limit passed without an answer: the next request would wait as long. */
  late: boolean;
}

/** fetch with an end: the whole answer, its body included, within `ms`. It never throws. (Chrome 88 on Kebbi has no
 *  AbortSignal.timeout.) */
export async function fetchWithin(url: string, init: RequestInit = {}, ms = ANSWER_MS): Promise<Answer> {
  const limit = new AbortController();
  const timer = setTimeout(() => limit.abort(), ms);
  try {
    const response = await fetch(url, { ...init, signal: limit.signal });
    const text = await response.text();
    let body: unknown = null;
    try {
      body = JSON.parse(text);
    } catch {
      // An empty answer, or the tunnel's own error page.
    }
    return { ok: response.ok, status: response.status, body, unknown: response.status >= 500 || response.status === 408, late: false };
  } catch {
    return { ok: false, status: null, body: null, unknown: true, late: limit.signal.aborted };
  } finally {
    clearTimeout(timer);
  }
}
