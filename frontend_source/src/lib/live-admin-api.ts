import { call } from './reachy-api';

export interface LiveHold { hold: boolean }
export const isLiveHold = (value: unknown): value is LiveHold =>
  !!value && typeof value === 'object' && typeof (value as LiveHold).hold === 'boolean';
export const getLiveHold = () => call<LiveHold>('/api/admin/live/hold', { cache: 'no-store' });
export const setLiveHold = (hold: boolean) =>
  call<LiveHold>('/api/admin/live/hold', { method: 'PUT', body: JSON.stringify({ hold }) });
