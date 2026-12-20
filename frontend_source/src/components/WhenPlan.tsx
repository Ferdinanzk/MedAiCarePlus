import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useSettled } from '../hooks/useSettled';
import type { DoseForm } from '../lib/scan';
import { verb, type planWords } from '../lib/when-words';
import Button from './ui/Button';
import Icon from './ui/Icon';
import Notice from './ui/Notice';

/** Whether 小慈 reminds: a ringing bell, or a bell that is off. */
const BELL = { fine: 'notifications_active', info: 'notifications_off', look: 'notifications_off' } as const;

/** What will happen with the medicine, in one sentence beside the save button. */
export function WhenPlan({ plan }: { plan: ReturnType<typeof planWords> }) {
  return (
    <div aria-live="polite">
      <Notice icon={BELL[plan.tone]} tone={plan.tone}>
        <p id="when-plan" className="font-label text-label-md tabular-nums text-on-surface [word-break:keep-all]">{plan.text}</p>
      </Notice>
    </div>
  );
}

/** Asked instead of saving a medicine without a time. Only the second answer saves it. */
export function WhenAsk({ doseForm, onFixed, onNeeded }: { doseForm: DoseForm; onFixed: () => void; onNeeded: () => void }) {
  const { t } = useTranslation();
  const settled = useSettled('ask');
  // The save button that was pressed is gone: the question is read from here.
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => ref.current?.focus({ preventScroll: true }), []);
  const answer = (words: string, help: string, press: () => void, look: 'filled' | 'outlined') => (
    <Button look={look} asleep={!settled} onClick={press} className="min-h-[56px] w-full">
      <span className="block [word-break:keep-all]">{words}</span>
      <span className="block font-body text-body-md [word-break:keep-all]">{help}</span>
    </Button>
  );
  return (
    <div ref={ref} tabIndex={-1} role="group" aria-labelledby="when-ask" className="flex flex-col gap-gutter-sm outline-none">
      <p id="when-ask" role="alert" className="flex items-start gap-gutter-sm pb-gutter-xs font-title text-title-lg text-on-surface">
        <Icon name="help" className="mt-[0.1875rem] text-headline-md text-secondary" />
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere] [word-break:keep-all]">{t('when.ask', verb(doseForm))}</span>
      </p>
      {answer(t('when.fixed', verb(doseForm)), t('when.fixedHelp'), onFixed, 'filled')}
      {answer(t('when.needed', verb(doseForm)), t('when.neededHelp'), onNeeded, 'outlined')}
    </div>
  );
}
