import { call } from './reachy-api';

export const MEMORY_KINDS = ['name', 'event', 'person', 'like', 'routine'] as const;
export type MemoryKind = typeof MEMORY_KINDS[number];

export const noteDay = (value?: string | null) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return `${date.getMonth() + 1}/${date.getDate()}`;
};

/** The day of an event (YYYY-MM-DD), with its year when that is not this one. */
export const eventDay = (date: string) => {
  const year = date.slice(0, 4);
  return `${year === String(new Date().getFullYear()) ? '' : `${year}/`}${noteDay(`${date}T00:00`)}`;
};

export interface MemoryFact {
  kind: MemoryKind;
  subject: string;
  text: string;
  event_date: string | null;
  source: 'chat' | 'patient';
  learned_at: string;
  conversation_ids: string[];
  first_said_at?: string | null;
  last_said_at?: string | null;
  mentions?: number;
}

/** One person (relation and name, as far as the notes say) or one topic, and the kind and subject of each of its notes.
 *  Made by the server (services/memory_people.py): a note that names two people is in both. */
export interface MemoryGroup {
  kind: MemoryKind;
  relation: string;
  name: string;
  notes: [MemoryKind, string][];
}
export interface MemoryList { enabled: boolean; items: MemoryFact[]; groups?: MemoryGroup[] | null }
export interface MemoryInput { kind: MemoryKind; text: string; event_date?: string | null }

const where = (kind: MemoryKind, subject: string) =>
  `kind=${encodeURIComponent(kind)}&subject=${encodeURIComponent(subject)}`;

export const fetchMemory = () => call<MemoryList>('/api/memory', { cache: 'no-store' });

export const addMemory = (input: MemoryInput) =>
  call<MemoryFact>('/api/memory', { method: 'POST', body: JSON.stringify(input) });

export const updateMemory = (kind: MemoryKind, subject: string, input: { text: string; event_date?: string | null }) =>
  call<MemoryFact>(`/api/memory/fact?${where(kind, subject)}`, { method: 'PATCH', body: JSON.stringify(input) });

export const deleteMemoryFact = (kind: MemoryKind, subject: string) =>
  call<{ deleted: number }>(`/api/memory/fact?${where(kind, subject)}`, { method: 'DELETE' });

export const deleteAllMemory = () => call<{ deleted: number }>('/api/memory?confirm=all', { method: 'DELETE' });
