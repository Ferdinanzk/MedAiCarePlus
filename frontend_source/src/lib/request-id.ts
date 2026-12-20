/**
 * An id for one thing a person saves: a new medicine, a refill, a renewal. It is made once and sent with every retry, so
 * the server adds the thing once, however often it is asked (app/services/save_once.py), and answers the same each time.
 */
export function newId(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  // Outside a secure context (plain http on the home network) randomUUID is missing; the same form from random bytes.
  const hex = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-8${hex.slice(17, 20)}-${hex.slice(20, 32)}`;
}
