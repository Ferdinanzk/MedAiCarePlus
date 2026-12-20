import { useTranslation } from 'react-i18next';
import { percent, type DoseMood } from '../lib/dose-emotion';

/** The dose's mood from the face, the voice and the words in one plain sentence, naming only the sources used:
 * 「綜合表情、聲音和說話內容：難過（72%）」. Renders nothing for a face-only reading: the expression chip already
 * says that. */
export default function DoseMoodLine({ mood }: { mood: DoseMood | null | undefined }) {
  const { t } = useTranslation();
  if (!mood || !mood.sources.some((source) => source !== 'face')) return null;
  const names = mood.sources.map((source) => t(`doseDetails.moodSource.${source}`));
  const sources = names.length > 1
    ? `${names.slice(0, -1).join(t('doseDetails.moodComma'))}${t('doseDetails.moodAnd')}${names[names.length - 1]}`
    : names[0];
  const emotion = t(`emotion.${mood.label}`);
  const reading = mood.confidence === null ? emotion
    : t('doseDetails.moodPercent', { emotion, percent: percent(mood.confidence) });
  return (
    <span className="block font-body text-body-md text-on-surface">
      {t(names.length > 1 ? 'doseDetails.moodMany' : 'doseDetails.moodOne', { sources, mood: reading })}
    </span>
  );
}
