import { useTranslation } from 'react-i18next';
import { percent, type EmotionClass } from '../lib/dose-emotion';
import { moodLook } from '../lib/mood-look';
import Badge from './ui/Badge';

interface Props {
  dominant: EmotionClass | null | undefined;
  score: number | null | undefined;
  /** The mouth was mostly covered, so the estimate is less reliable: a dashed edge, and said in the text. */
  occluded?: boolean;
  /** Few clear frames or a weak top class: shown the same way, with its own mark. */
  uncertain?: boolean;
  /** A shorter chip without the drawing (the before/during/after row). */
  compact?: boolean;
  label?: string;
  /** Not taken now (family said not taken, an undo): marked, so it is not read as a dose taken. */
  notTaken?: boolean;
}

/** Facial expression while a dose was taken, in the page's language. Renders nothing without a result. The
 * reliability mark is part of the visible text, not only the tooltip (phones have no hover). */
export default function DoseEmotionChip({ dominant, score, occluded = false, uncertain = false, compact = false, label,
  notTaken = false }: Props) {
  const { t } = useTranslation();
  if (!dominant) return null;
  const { icon, tone } = moodLook(dominant);
  const emotion = t(`emotion.${dominant}`);
  const value = percent(score);
  const mark = occluded ? t('doseEmotion.coveredShort') : uncertain ? t('doseEmotion.uncertainShort') : '';
  const title = [
    t('doseEmotion.chipLabel', { emotion, percent: value }),
    occluded ? t('doseEmotion.mostlyCovered') : uncertain ? t('doseEmotion.uncertain') : '',
    notTaken ? t('doseEmotion.notTaken') : '',
    t('doseEmotion.disclaimer'),
  ].filter(Boolean).join(' · ');
  const unsure = mark !== '' || notTaken;
  return (
    <span title={title} className="inline-flex max-w-full">
      <Badge small tone={unsure ? 'quiet' : tone} icon={compact ? undefined : icon} className={unsure ? 'border border-dashed border-outline' : ''}>
        {label ? `${label}: ` : ''}{emotion} {value}%{mark && ` · ${mark}`}{notTaken && ` · ${t('doseEmotion.notTakenShort')}`}
      </Badge>
    </span>
  );
}
