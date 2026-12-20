import type { IconName } from '../components/ui/icons';
import type { Tone } from '../components/ui/tones';
import type { EmotionClass } from './dose-emotion';
import type { Mood, TurnMood } from './reachy-api';

const LOOKS: Record<EmotionClass, { icon: IconName; tone: Tone }> = {
  happy: { icon: 'sentiment_very_satisfied', tone: 'fine' },
  neutral: { icon: 'sentiment_calm', tone: 'fine' },
  surprise: { icon: 'sentiment_surprised', tone: 'fine' },
  sad: { icon: 'sentiment_dissatisfied', tone: 'info' },
  fear: { icon: 'sentiment_worried', tone: 'info' },
  angry: { icon: 'sentiment_extremely_dissatisfied', tone: 'info' },
  disgust: { icon: 'sentiment_content', tone: 'info' },
};

/** The one drawing and tone of each mood, wherever it is shown. Quiet colours on purpose: a reading is an estimate, never
 *  an alarm. The words always stand beside it. */
export const moodLook = (mood: EmotionClass) => LOOKS[mood] ?? LOOKS.neutral;

/** The same for the mood of a chat, which has names of its own on the server. */
export const CHAT_MOOD_LOOK: Record<Mood, { icon: IconName; tone: Tone }> = {
  happy: LOOKS.happy, calm: LOOKS.neutral, sad: LOOKS.sad, worried: LOOKS.fear, angry: LOOKS.angry,
  unknown: { icon: 'help', tone: 'quiet' },
};

/** A turn's mood in the words of a chat's: neutral is shown as calm. */
export const TURN_MOOD: Record<TurnMood, Mood> = { sad: 'sad', worried: 'worried', happy: 'happy', neutral: 'calm' };

/** A chat's mood: its summary's, else (`fromTurns`) the one its turns told. */
export function chatMood(chat: { mood: Mood | null; turn_mood?: TurnMood | null }): { mood: Mood; fromTurns: boolean } {
  const fromTurns = (!chat.mood || chat.mood === 'unknown') && !!chat.turn_mood;
  return { mood: fromTurns ? TURN_MOOD[chat.turn_mood!] : chat.mood ?? 'unknown', fromTurns };
}
