import { useState, type ReactNode, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { clockTime } from '../lib/doses';
import { getFaceSession } from '../lib/face-auth';
import { CHAT_MOOD_LOOK, chatMood, TURN_MOOD } from '../lib/mood-look';
import type { ConversationDetail, ConversationTurn, TurnMetrics, TurnMood } from '../lib/reachy-api';
import { notPlayed, seconds, voiceSoundsSad } from '../lib/turns';
import Badge from './ui/Badge';
import Bubble from './ui/Bubble';
import Button from './ui/Button';
import Card from './ui/Card';
import Icon from './ui/Icon';
import type { IconName } from './ui/icons';
import Xiaoci from './ui/Xiaoci';

/** How many of its sentences a finished chat shows before "show all": some have a hundred. */
const FEW_TURNS = 12;
const SOURCE_KEY: Record<string, string> = { words: 'words', face: 'face', voice: 'voice', 'voice+face': 'voiceFace' };

/** What is known about one sentence: a drawing and a few words under its bubble. */
const Line = ({ icon, children }: { icon: IconName; children: ReactNode }) => (
  <span className="flex items-start gap-gutter-xs font-label text-label-sm text-on-surface-variant">
    <Icon name={icon} className="mt-[0.0625rem] text-title-md" />
    <span className="min-w-0 [overflow-wrap:anywhere]">{children}</span>
  </span>
);

/** metrics.robot or metrics.server; {} when the turn has none. */
function group(metrics: TurnMetrics | null, key: 'robot' | 'server'): Record<string, unknown> {
  const value = metrics?.[key];
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

const msValue = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null);

/** The model that wrote the reply: the last usable attempt. None when the fixed fallback line was used. */
function servedModel(attempts: unknown): string | null {
  if (!Array.isArray(attempts)) return null;
  const used = [...attempts].reverse().find((attempt) => attempt?.usable === true) as Record<string, unknown> | undefined;
  if (!used) return null;
  const model = used.model_served || used.model_requested;
  return typeof model === 'string' ? model : null;
}

/** How long each step of a turn took; nothing for turns recorded without timings. */
function TurnTiming({ turn }: { turn: ConversationTurn }) {
  const { t } = useTranslation();
  const robot = group(turn.metrics, 'robot');
  const parts: string[] = [];
  const add = (key: string, ms: number | null) => { if (ms !== null) parts.push(t(key, { s: seconds(ms) })); };
  if (turn.role === 'patient') {
    add('conversations.timing.heard', msValue(robot.handover_ms));
    add('conversations.timing.stt', msValue(robot.stt_ms));
  } else {
    const server = group(turn.metrics, 'server');
    const llm = msValue(server.llm_ms);
    // Safety, goodbye and turn-limit replies make no AI call, so they have no reply time.
    add('conversations.timing.reply', llm !== null && llm > 0 ? llm : null);
    const model = servedModel(server.attempts);
    if (model) parts.push(model);
    if (server.fallback_used === true) parts.push(t('conversations.timing.fallback'));
    add('conversations.timing.firstSound', msValue(robot.tts_first_audio_ms));
  }
  if (parts.length === 0) return null;
  return <Line icon="timer">{parts.join(' · ')}</Line>;
}

/** The mood of one of the patient's sentences (metrics.emotion: the words, the voice and the face, fused on the server)
 *  and what it was read from, plus how the voice sounded when it read sad but the mood does not say so (lib/turns.ts
 *  voiceSoundsSad); nothing for a turn without either. */
function TurnEmotion({ turn }: { turn: ConversationTurn }) {
  const { t } = useTranslation();
  const emotion = turn.metrics?.emotion as { label?: string; source?: string | null } | undefined;
  const label = emotion?.label;
  const mood = turn.role === 'patient' && label && label in TURN_MOOD ? TURN_MOOD[label as TurnMood] : null;
  const source = emotion?.source ? SOURCE_KEY[emotion.source] : undefined;
  return (
    <>
      {mood && (
        <Line icon={CHAT_MOOD_LOOK[mood].icon}>
          {t('conversations.turnEmotion', { mood: t(`conversations.mood.${mood}`) })}
          {source ? ` · ${t(`conversations.emotionSource.${source}`)}` : ''}
        </Line>
      )}
      {voiceSoundsSad(turn) && <Line icon="hearing">{t('conversations.voiceSoundsSad')}</Line>}
    </>
  );
}

/** One chat with 小慈, opened: who said what and when, the mood, the safety mark, and deleting it. How long each answer
 *  took is for the people who look after the system: behind a button at the end. */
export default function ChatThread({ chat, turnMood, live, title, onDelete }: {
  chat: ConversationDetail;
  /** The mood its turns told, which only the list knows. */
  turnMood?: TurnMood | null;
  /** It may still be going on. */
  live: boolean;
  title: Ref<HTMLHeadingElement>;
  onDelete: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [all, setAll] = useState(false);
  const [timings, setTimings] = useState(false);
  const { mood, fromTurns } = chatMood({ mood: chat.mood, turn_mood: turnMood });
  const name = getFaceSession()?.name || t('conversations.you');
  const started = new Date(chat.started_at);
  const day = started.toLocaleDateString(i18n.language, {
    month: 'long', day: 'numeric', ...(started.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) });
  const turns = all || live ? chat.turns : chat.turns.slice(0, FEW_TURNS);
  const timed = chat.turns.some((turn) => Object.keys({ ...group(turn.metrics, 'robot'), ...group(turn.metrics, 'server') }).length > 0);

  return (
    <Card as="article" soft raised aria-labelledby="chat-title">
      <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-outline-variant/40 pb-gutter-sm">
        <div className="flex min-w-0 items-center gap-gutter-sm">
          <Xiaoci size="sm" />
          <div className="flex min-w-0 flex-col">
            <h2 id="chat-title" ref={title} tabIndex={-1} className="font-title text-title-lg text-on-surface outline-none">{t('conversations.withXiaoci')}</h2>
            <p className="font-label text-label-sm tabular-nums text-on-surface-variant">
              {day} {clockTime(chat.started_at)}{chat.ended_at && ` – ${clockTime(chat.ended_at)}`}
            </p>
          </div>
        </div>
        <div className="flex max-w-full flex-wrap gap-gutter-xs">
          <Badge small tone={CHAT_MOOD_LOOK[mood].tone} icon={CHAT_MOOD_LOOK[mood].icon}>
            {t(`conversations.mood.${mood}`)}{fromTurns && ` · ${t('conversations.moodFromTurns')}`}
          </Badge>
          {chat.risk_flag && <Badge small tone="look" icon="warning">{t('conversations.safetyAlert')}</Badge>}
        </div>
      </header>

      {chat.turns.length === 0 && (
        <p className="font-body text-body-lg text-on-surface-variant">{t(live ? 'conversations.inProgress' : 'conversations.transcriptExpired')}</p>
      )}
      {turns.map((turn, index) => {
        const mine = turn.role === 'patient';
        const unsaid = notPlayed(turn);
        const flagged = mine && turn.flagged;
        return (
          <Bubble key={turn.turn_id ?? index} mine={mine} look={flagged ? 'flagged' : unsaid ? 'unsaid' : undefined}
            meta={`${clockTime(turn.created_at)} · ${mine ? name : t('conversations.xiaoci')}`}
            below={(
              <>
                {/* GPT-Live wrote this reply, but the robot never played it: not something 小慈 said */}
                {unsaid && <Line icon="mic_off">{t('conversations.notPlayed')}</Line>}
                {flagged && <Line icon="warning">{t('conversations.flagged')}</Line>}
                <TurnEmotion turn={turn} />
                {timings && <TurnTiming turn={turn} />}
              </>
            )}>
            {turn.text}
          </Bubble>
        );
      })}
      {turns.length < chat.turns.length && (
        <Button onClick={() => setAll(true)} end="expand_more">{t('conversations.showAll', { count: chat.turns.length })}</Button>
      )}

      <footer className="flex flex-col items-start gap-gutter-sm border-t border-outline-variant/40 pt-gutter-md">
        <p className="font-body text-body-md text-on-surface-variant">{t('conversations.retention')}</p>
        <Button look="leave" icon="delete" onClick={onDelete}>{t('conversations.delete')}</Button>
        {timed && (
          <Button look="link" icon="timer" aria-pressed={timings} onClick={() => setTimings(!timings)} className="-ml-gutter-sm">
            {t(timings ? 'conversations.timing.hide' : 'conversations.timing.show')}
          </Button>
        )}
      </footer>
    </Card>
  );
}
