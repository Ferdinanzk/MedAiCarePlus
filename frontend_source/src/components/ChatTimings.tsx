import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { downloadBlob } from '../lib/download';
import { canDownload } from '../lib/kebbi';
import { fetchConversationMetricTurns, type ConversationMetricTurn, type ConversationMetricsSummary } from '../lib/reachy-api';
import { seconds } from '../lib/turns';
import Button from './ui/Button';
import FoldCard from './ui/FoldCard';
import Notice from './ui/Notice';

// The wait the patient feels first, then each step of a turn in order.
const STAGES = [
  'speech_end_to_first_sound_ms', 'vad_release_ms', 'stt_ms', 'handover_ms',
  'round_trip_ms', 'llm_ms', 'tts_first_audio_ms', 'tts_total_ms',
] as const;

/** {"robot": {...}, "server": {...}} → {"robot.stt_ms": ..., "server.attempts": "[...]"}; lists become JSON. */
function flatten(value: Record<string, unknown>, prefix = '', into: Record<string, unknown> = {}) {
  for (const [key, inner] of Object.entries(value)) {
    const name = prefix ? `${prefix}.${key}` : key;
    if (inner && typeof inner === 'object' && !Array.isArray(inner)) flatten(inner as Record<string, unknown>, name, into);
    else into[name] = Array.isArray(inner) ? JSON.stringify(inner) : inner;
  }
  return into;
}

function csvCell(value: unknown): string {
  if (value === null || value === undefined) return '';
  let text = String(value);
  // A text cell starting with = + - @ would run as a spreadsheet formula.
  if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** One row per turn, one column per metric key (sorted, so robot.* then server.*). */
function timingsCsv(items: ConversationMetricTurn[]): string {
  const rows = items.map((item) => ({ item, metrics: flatten(item.metrics ?? {}) }));
  const keys = [...new Set(rows.flatMap((row) => Object.keys(row.metrics)))].sort();
  const header = ['conversation_id', 'turn_id', 'role', 'created_at', 'text_chars', ...keys];
  const lines = rows.map(({ item, metrics }) =>
    [item.conversation_id, item.turn_id, item.role, item.created_at, item.text_chars, ...keys.map((key) => metrics[key])]);
  return [header, ...lines].map((cells) => cells.map(csvCell).join(',')).join('\r\n') + '\r\n';
}

function saveFile(name: string, text: string) {
  // The byte-order mark makes Excel read the file as UTF-8.
  downloadBlob(new Blob(['\uFEFF', text], { type: 'text/csv;charset=utf-8' }), name);
}

/** How fast 小慈 answered lately, for the people who look after the system: folded away, and not there without numbers. */
export default function ChatTimings({ summary }: { summary: ConversationMetricsSummary }) {
  const { t } = useTranslation();
  const [downloading, setDownloading] = useState(false);
  const [failed, setFailed] = useState(false);
  const stages = STAGES.filter((stage) => (summary.stages?.[stage]?.count ?? 0) > 0);
  const models = summary.models ?? [];
  if (stages.length === 0 && models.length === 0 && summary.fallback_rate == null) return null;
  const cell = (ms: number | null | undefined) => (ms == null ? '–' : t('conversations.timings.seconds', { s: seconds(ms) }));

  const download = async () => {
    setDownloading(true);
    setFailed(false);
    try {
      const { items } = await fetchConversationMetricTurns(summary.days);
      saveFile(`reachy-timings-${new Date().toISOString().slice(0, 10)}.csv`, timingsCsv(items));
    } catch {
      setFailed(true);
    }
    setDownloading(false);
  };

  const head = 'py-gutter-xs font-label text-label-sm';
  const number = 'py-gutter-sm text-right tabular-nums';
  return (
    <FoldCard icon="timer" title={t('conversations.timings.title', { days: summary.days })} help={t('conversations.timings.help')}>
      <div className="flex flex-col gap-gutter-md font-body text-body-md text-on-surface">
        {stages.length > 0 && (
          <table className="w-full">
            <thead>
              <tr className="text-on-surface-variant">
                <th className={`${head} text-left`}>{t('conversations.timings.stage')}</th>
                <th className={`${head} text-right`}>{t('conversations.timings.median')}</th>
                <th className={`${head} pl-gutter-sm text-right`}>{t('conversations.timings.p90')}</th>
                <th className={`${head} hidden pl-gutter-sm text-right sm:table-cell`}>{t('conversations.timings.count')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/40">
              {stages.map((stage) => {
                const timing = summary.stages[stage];
                return (
                  <tr key={stage} title={stage} className={stage === 'speech_end_to_first_sound_ms' ? 'font-label text-label-md' : ''}>
                    <td className="py-gutter-sm pr-gutter-sm [overflow-wrap:anywhere]">{t(`conversations.timings.stages.${stage}`)}</td>
                    <td className={`${number} whitespace-nowrap`}>{cell(timing.median_ms)}</td>
                    <td className={`${number} whitespace-nowrap pl-gutter-sm`}>{cell(timing.p90_ms)}</td>
                    <td className={`${number} hidden pl-gutter-sm sm:table-cell`}>{timing.count}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {summary.fallback_rate != null && (
          <p>{t('conversations.timings.fallbackRate', { percent: Math.round(summary.fallback_rate * 100) })}</p>
        )}
        {models.length > 0 && (
          <div>
            <p className="text-on-surface-variant">{t('conversations.timings.models')}</p>
            <ul className="flex flex-col gap-gutter-xs pt-gutter-xs">
              {models.map((model) => (
                <li key={model.model} className="flex flex-wrap justify-between gap-x-gutter-md">
                  <span className="break-all">{model.model}</span>
                  <span className="tabular-nums text-on-surface-variant">
                    {t('conversations.timings.modelLine', { count: model.count, s: model.median_ms == null ? '–' : seconds(model.median_ms) })}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {failed && <Notice role="alert" icon="error" tone="error">{t('conversations.timings.downloadFailed')}</Notice>}
        {canDownload() ? <Button icon="download" busy={downloading} onClick={() => void download()} className="self-start">{t('conversations.timings.download')}</Button>
          : <p className="font-body text-body-md text-on-surface">{t('common.downloadElsewhere')}</p>}
      </div>
    </FoldCard>
  );
}
