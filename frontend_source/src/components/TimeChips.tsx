import { useTranslation } from 'react-i18next';
import { timeWords } from '../lib/when-words';
import Button from './ui/Button';

/** Dose times beside the four parts of the day, each with a cross that takes it away. */
export default function TimeChips({ times, onRemove }: { times: string[]; onRemove: (time: string) => void }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap gap-gutter-sm">
      {times.map((time) => (
        <Button key={time} look="small" end="close" aria-label={t('medications.removeTime', { time: timeWords(t, time) })} onClick={() => onRemove(time)}>
          <span className="tabular-nums">{timeWords(t, time)}</span>
        </Button>
      ))}
    </div>
  );
}
