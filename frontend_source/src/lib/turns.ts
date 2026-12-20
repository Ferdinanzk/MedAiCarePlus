/** A Reachy turn of a live chat that the robot never played (metrics.live.suppressed, set by the server's
 *  live_session._close_reachy, 16 Nov 2026): GPT-Live's answer to side talk, or to a name that turned out to be a
 *  sound-alike. The Conversations page shows it as not played, never as if 小慈 said it. */
export function notPlayed(turn: { role: string; metrics: Record<string, unknown> | null }): boolean {
  if (turn.role !== 'reachy') return false;
  const live = turn.metrics?.live;
  return !!live && typeof live === 'object' && !Array.isArray(live)
    && (live as Record<string, unknown>).suppressed === true;
}

// The server's own bars for the voice: it trusts the voice for sadness from P(sad) 0.35
// (voice_emotion.VOICE_MIN, dose_emotion.VOICE_SAD_MIN) and gives a voice at or under 10 dB over the noise floor no
// weight (affect.VOICE_SNR_MIN_DB, affect.voice_weight). The page uses the first bar on the voice's top label, not on
// P(sad) whatever the top as the server does: it says the voice sounded sad only when sad was what the voice sounded
// most like.
export const VOICE_SAD_MIN = 0.35;
export const VOICE_SNR_MIN_DB = 10;

const object = (value: unknown) =>
  value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null;

/** A patient turn whose voice sounded sad (metrics.emotion.voice, the laptop's speech-emotion model): its top label
 *  sad at VOICE_SAD_MIN or more, a reading that took part (not under metrics.emotion.missing, and over
 *  VOICE_SNR_MIN_DB when it says how loud it was). The voice may never decide a turn's mood alone, so the mood can
 *  say calm while the voice sounded sad, and the page says so apart; not when the mood already says sad from the
 *  voice. */
export function voiceSoundsSad(turn: { role: string; metrics: Record<string, unknown> | null }): boolean {
  if (turn.role !== 'patient') return false;
  const emotion = object(turn.metrics?.emotion);
  const voice = object(emotion?.voice);
  if (!emotion || !voice) return false;
  if (voice.top !== 'sad' || typeof voice.confidence !== 'number' || !(voice.confidence >= VOICE_SAD_MIN)) return false;
  if (object(emotion.missing)?.voice) return false;
  if (typeof voice.snr_db === 'number' && !(voice.snr_db > VOICE_SNR_MIN_DB)) return false;
  const source = typeof emotion.source === 'string' ? emotion.source.split('+') : [];
  return !(emotion.label === 'sad' && source.includes('voice'));
}

/** Milliseconds as seconds, for the staff's response times: 0.85, 1.2. */
export const seconds = (ms: number) => (ms / 1000).toFixed(ms < 1000 ? 2 : 1);
