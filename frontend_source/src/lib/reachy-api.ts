import { getFaceAuthHeaders } from './face-auth';

/** The robot's camera as its last heartbeat reported it (robot app 0.7.0+; older robots send none). */
export type RobotCamera = {
  state: 'idle' | 'ok' | 'stalled' | 'recovering' | 'unavailable';
  fps?: number | null;
  since?: number | null;
  media?: Record<string, unknown> | null;
};

export interface ReachyStatus {
  paired: boolean;
  /** Server-controlled testing feature, also returned when no robot is paired. */
  demo_mode?: boolean;
  device_id?: string;
  label?: string;
  auto_record?: boolean;
  /** What Reachy calls the patient when memory gives no name: the name saved on this card, else the registered name
   *  (null: neither can be used, so Reachy greets without a name). */
  call_name?: string | null;
  /** True when call_name was saved on this card; false when it is the registered name. */
  call_name_custom?: boolean;
  /** This robot's check-ins use the live voice (a test). */
  live_voice?: boolean;
  /** The server allows the live voice test (LIVE_VOICE_TEST=1 in its .env); the card shows the switch only then. */
  live_voice_test?: boolean;
  /** Reachy comes back 20 minutes after "not eaten yet" (at most 3 times); off by default. */
  meal_retry?: boolean;
  /** The robot's microphone is off: the robot app sets the daemon's microphone volume to 0. False by default. */
  mic_muted?: boolean;
  /** The attention gate: in a live chat 小慈 answers only when called or looked at, and reacts a little to side talk the
   *  home server hears in memory. True by default. */
  attention?: boolean;
  /** The wake call (test only, shown with live_voice_test): 小慈 listens for its name while it rests, and a voice that
   *  says it starts a chat, even with nobody in front of the camera. True by default. */
  wake?: boolean;
  /** The daemon's microphone volume (0-100) from the robot's last heartbeat; null: none reported (robot app before
   *  0.17.1, or its daemon did not answer). */
  mic_volume?: number | null;
  /** Only in the answer of a PATCH that switched the microphone (quick fix 9): true when the robot applied it at once
   *  (the server called the robot app directly); false when its next heartbeat will, within about 10 s. */
  mic_applied?: boolean;
  last_seen_at?: string | null;
  online?: boolean;
  robot_reachable?: boolean | null;
  landmark_fps?: number | null;
  camera?: RobotCamera | null;
  alert_contacts?: number;
  /** The check-in chat 小慈 holds now (its conversation id), null when none: the card's End conversation shows only
   *  then. */
  chat_id?: string | null;
  last_task?: { task_id: string; status: string; slot_time: string; finished_at: string | null } | null;
}

/** A failed request; `message` is the server's `detail`, `body` the rest (e.g. a dose's time with dose_not_due_yet). */
export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, detail: string, body: unknown) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

export async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: { ...getFaceAuthHeaders(), ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...init.headers },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new ApiError(response.status, typeof body.detail === 'string' ? body.detail : `request_failed_${response.status}`, body);
  }
  return body as T;
}

export const fetchReachyStatus = () => call<ReachyStatus>('/api/reachy/status', { cache: 'no-store' });

export const resetTodayDoses = () =>
  call<{ reset: number; by_status: Record<string, number>; confirmations_closed: number; skipped_past_window: number }>(
    '/api/reachy/demo/reset-today', { method: 'POST' });

export const pairReachy = () => call<{ device_id: string; token: string }>('/api/reachy/pairing', { method: 'POST' });

/** What the Kebbi app (D:/medcare-kebbi, Dashboard.java) gives the pages it shows on Kebbi's own screen. */
declare global {
  interface Window {
    Kebbi?: {
      /** Whether Kebbi can change to another account now: not while a medicine visit is on ('medicine'), nor without
       *  its link to the laptop program that runs it ('offline'). */
      state(): 'ready' | 'medicine' | 'offline';
      /** Hands that program the key to use from now on; false when the link is down. */
      connect(key: string): boolean;
    };
  }
}

export const unpairReachy = () => call<ReachyStatus>('/api/reachy/pairing', { method: 'DELETE' });

/** What PATCH /api/reachy/settings takes. A field left out keeps its value on the server. */
export interface ReachySettings {
  auto_record?: boolean;
  /** What Reachy calls the patient; "" goes back to the registered name. */
  call_name?: string;
  live_voice?: boolean;
  /** Off also cancels a meal retry still waiting. */
  meal_retry?: boolean;
  /** True turns the robot's microphone off (its volume set to 0 at once when the server reaches the robot app, else
   *  at the robot's next heartbeat: the answer's mic_applied). */
  mic_muted?: boolean;
  /** The attention gate; a running live chat follows it within about 10 s. */
  attention?: boolean;
  /** The wake call; the robot follows it at its next heartbeat (about 10 s). */
  wake?: boolean;
}

/** Sends only the fields given: JSON.stringify leaves out the ones that are undefined. */
export const updateReachySettings = (partial: ReachySettings) =>
  call<ReachyStatus>('/api/reachy/settings', { method: 'PATCH', body: JSON.stringify(partial) });

export const queueReachyTask = (intkId: number) =>
  call<{ task_id: string; status: string }>('/api/reachy/tasks', { method: 'POST', body: JSON.stringify({ intk_id: intkId }) });

export const startCheckin = () =>
  call<{ task_id: string; status: string }>('/api/reachy/checkin', { method: 'POST' });

/** The card's End conversation: 小慈's running check-in chat (status chat_id) ends as after the patient's goodbye.
 *  `live`: the live chat ended at once; false: today's text chat, which the robot stops at its next turn. 409
 *  no_chat_running (it already ended); the live chat's 409 medicine_in_progress (a medicine step or a reminder runs),
 *  patient_speaking (the patient's words are not handled yet) and chat_ending (it is ending or falling back by itself):
 *  press again in a moment. */
export const endCheckin = (conversationId: string) =>
  call<{ ended: boolean; live: boolean }>('/api/reachy/checkin/end',
    { method: 'POST', body: JSON.stringify({ conversation_id: conversationId }) });

/** The Reachy card's demo dose (quick fix 6): a dose of Acetal 500mg made now, and Reachy sent for it at once. The
 *  server clears the earlier demo doses first. 409 robot_not_paired, 403 robot_consent_required. */
export const startDemoDose = () =>
  call<{ task_id: string; status: string; intk_id: number; med_id: number; med_name: string }>(
    '/api/reachy/demo-dose', { method: 'POST' });

/** End the demo dose's visit (8 Dec 2026): the demo doses, their tasks and family requests are cleared, and Reachy
 *  stops and rests when it was in that visit (robot_stopped). Nothing to end gives cleared 0. */
export const endDemoDose = () =>
  call<{ cleared: number; robot_stopped: boolean }>('/api/reachy/demo-dose/end', { method: 'POST' });

export type Mood = 'happy' | 'calm' | 'sad' | 'worried' | 'angry' | 'unknown';

export interface ConversationSummary {
  id: string;
  started_at: string;
  ended_at: string | null;
  end_reason: string | null;
  summary: string | null;
  mood: Mood | null;
  risk_flag: boolean;
  language: string;
  patient_turns: number;
  first_words: string | null;
  /** The patient's turns' most telling mood (a clear one over neutral), for a chat whose summary mood is unknown;
   * null for a flagged chat or one without turn moods. */
  turn_mood?: TurnMood | null;
}

/** One patient turn's mood (conversation_turn.metrics.emotion, services/affect.fuse on the server). */
export type TurnMood = 'sad' | 'worried' | 'happy' | 'neutral';

/** Stage timings in ms. Patient turn: {robot: {...}}; Reachy turn: {server: {...}, robot: {...}}. */
export type TurnMetrics = Record<string, unknown>;

export interface ConversationTurn {
  turn_id: number;
  role: 'patient' | 'reachy';
  text: string;
  flagged: boolean;
  created_at: string;
  metrics: TurnMetrics | null;
}

export interface ConversationDetail extends Omit<ConversationSummary, 'patient_turns' | 'first_words'> {
  model: string | null;
  turns: ConversationTurn[];
}

export const fetchConversations = (limit = 20, offset = 0) =>
  call<{ items: ConversationSummary[]; total: number; has_more: boolean }>(
    `/api/conversations?limit=${limit}&offset=${offset}`, { cache: 'no-store' });

export const fetchConversation = (id: string) =>
  call<ConversationDetail>(`/api/conversations/${id}`, { cache: 'no-store' });

export const deleteConversation = (id: string) =>
  call<{ deleted: string }>(`/api/conversations/${id}`, { method: 'DELETE' });

export interface StageTiming {
  count: number;
  median_ms: number | null;
  p90_ms: number | null;
}

export interface ConversationMetricsSummary {
  days: number;
  turns: number;
  /** Keyed by stage name, e.g. "stt_ms" or "speech_end_to_first_sound_ms". */
  stages: Record<string, StageTiming>;
  /** Share (0..1) of AI replies that fell back to the fixed line; null when no AI reply was made. */
  fallback_rate: number | null;
  models: { model: string; count: number; median_ms: number | null }[];
}

/** One turn's timings for export: the text itself is never sent, only its length. */
export interface ConversationMetricTurn {
  conversation_id: string;
  turn_id: number;
  role: 'patient' | 'reachy';
  created_at: string;
  text_chars: number;
  metrics: TurnMetrics | null;
}

export const fetchConversationMetricsSummary = (days = 7) =>
  call<ConversationMetricsSummary>(`/api/conversations/metrics/summary?days=${days}`, { cache: 'no-store' });

export const fetchConversationMetricTurns = (days = 7) =>
  call<{ items: ConversationMetricTurn[] }>(`/api/conversations/metrics/turns?days=${days}`, { cache: 'no-store' });

export interface TodayDose {
  id: number;
  med_id: number;
  name: string;
  status: string;
  scheduled_time: string | null;
  /** From when the server lets this dose be started or recorded. */
  due_from: string | null;
  /** When the server stops counting it if not taken (null: never). */
  expires_at?: string | null;
}

export const fetchTodayDoses = () => call<TodayDose[]>('/api/medications/today', { cache: 'no-store' });
