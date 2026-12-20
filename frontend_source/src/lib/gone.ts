import { ApiError } from './reachy-api';

/** To remove what is already gone worked: an earlier press arrived, and its answer did not. For a request with `fetch`, and
 *  for one with `call` (reachy-api), which throws. */
export const goneIsDone = (response: Response | null) => (response?.status === 404 ? new Response() : response);
export function orGone(cause: unknown) {
  if (!(cause instanceof ApiError && cause.status === 404)) throw cause;
}
