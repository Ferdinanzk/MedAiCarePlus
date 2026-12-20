// unanswered.ts: what a person saved and nobody answered yet. The only owner of when a save is settled.
//
// A request without an answer may be stored. The server adds a thing once for each id (app/services/save_once.py), so the
// same id can go again, but a new id for the same thing would add it twice. So the save is kept here, outside the window
// it was made in, from the moment it is sent until the server has spoken about it: the window shows it again whenever it is
// opened, also after another page. In memory only: loading the page again (as signing in does) forgets it.
import { fetchWithin, type Answer } from './api-deadline.ts';
import { getFaceAuthHeaders, getFaceSession } from './face-auth.ts';

/** What a window has to send. */
interface Sendable<V> {
  /** The window it belongs to ("new medicine", "refill 7", "scan"), or null for an edit: that adds nothing, so it needs no id
   *  and is not kept; the list says what is stored. */
  readonly about: string | null;
  readonly url: string;
  readonly body: object;
  /** What the window showed when it was sent. */
  readonly values: V;
  readonly id: string;
}
export interface Save<V> extends Sendable<V> {
  readonly who: number | undefined;
  /** How often it was sent. */
  tries: number;
  /** The status of the last answer; null without one. */
  status: number | null;
  /** The person stopped waiting for it. It may be stored all the same. */
  aside: boolean;
}

const kept: Save<unknown>[] = [];
const person = () => getFaceSession()?.u_id;
const mine = <V>() => kept.filter(({ who }) => who === person()) as Save<V>[];

/** The saves of `about` without an answer, also those set aside. */
export const savesOf = <V>(about: string) => mine<V>().filter((save) => save.about === about);

/** The one a window opens with: its values, locked, and the same button. */
export const unanswered = <V>(about: string) => savesOf<V>(about).find(({ aside }) => !aside);

/** A save to send. Exactly what an unanswered one holds is that one again, also when the person had stopped waiting for it:
 *  it keeps its id. `id` is for anything else. */
export const saveOf = <V>(save: Sendable<V>): Save<V> =>
  mine<V>().find(({ url, body }) => url === save.url && JSON.stringify(body) === JSON.stringify(save.body))
  ?? { ...save, who: person(), tries: 0, status: null, aside: false };

/** Refusals that speak about what was sent. The others speak about the person or the moment. */
const ABOUT_IT = [400, 404, 409, 422];
const SIGNED_OUT: Answer = { ok: false, status: 401, body: null, unknown: false, late: false };

/** Sends it. 'unanswered': it may be stored, so its values stay as they are and only it can be sent again; once there was no
 *  answer, only the server's word about it ends that. */
export async function send(save: Save<unknown>): Promise<Answer & { state: 'stored' | 'refused' | 'unanswered' }> {
  save.tries += 1;
  save.aside = false;
  if (save.about !== null && !kept.includes(save)) kept.push(save);
  const answer = save.who !== person() ? SIGNED_OUT : await fetchWithin(save.url, {
    method: save.about === null ? 'PATCH' : 'POST',
    headers: { ...getFaceAuthHeaders(), 'Content-Type': 'application/json' },
    body: JSON.stringify(save.about === null ? save.body : { ...save.body, request_id: save.id }),
  });
  save.status = answer.status;
  // An answer without the server's JSON is somebody else's: a Wi-Fi's login page says 200 too.
  const stored = answer.ok && answer.body !== null && typeof answer.body === 'object';
  const refused = !answer.ok && !answer.unknown && (save.tries === 1 || ABOUT_IT.includes(answer.status!));
  if (stored || refused) settled(save);
  return { ...answer, state: stored ? 'stored' : refused ? 'refused' : 'unanswered' };
}

/** The server has spoken about it, here or in its list. */
export function settled(save: Save<unknown>) {
  const at = kept.indexOf(save);
  if (at >= 0) kept.splice(at, 1);
}

/** The person wants to fill in something else: the window opens empty again. It stays known, with its id (saveOf). */
export function setAside(save: Save<unknown>) {
  save.aside = true;
}

/** What a locked window says (an i18n key), by the status of the last answer. */
export const whyWaiting = (status: number | null) => (status === 401 ? 'medications.unansweredSignedOut'
  : status === 403 ? 'medications.unansweredTerms' : 'medications.unanswered');
