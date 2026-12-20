import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmWindow } from './Dialog';

interface Answers {
  /** What "yes" does, in a word: Unpair robot, Delete. */
  yes: string;
  /** "Cancel" when left out. */
  no?: string;
  /** It removes something for good. */
  danger?: boolean;
}

/** "Are you sure?" in the middle of an action: `if (!await ask(t('…'), { yes: … })) return;`, with `confirmWindow` drawn
 *  once by the page. The question is the window's title, what follows it stands under it. */
export function useConfirm() {
  const { t } = useTranslation();
  const [asked, setAsked] = useState<Answers & { text: string; answer: (yes: boolean) => void } | null>(null);
  const ask = useCallback((text: string, answers: Answers) =>
    new Promise<boolean>((answer) => setAsked({ ...answers, text, answer })), []);

  const close = (yes: boolean) => { setAsked(null); asked?.answer(yes); };
  const end = asked ? asked.text.search(/[？?]/) + 1 || asked.text.length : 0;
  const rest = asked?.text.slice(end).trim();
  const confirmWindow = asked && (
    <ConfirmWindow key={asked.text} title={asked.text.slice(0, end)} yes={asked.yes} no={asked.no ?? t('common.cancel')} danger={asked.danger}
      onYes={() => close(true)} onNo={() => close(false)}>
      {rest && <p className="whitespace-pre-line">{rest}</p>}
    </ConfirmWindow>
  );
  return { ask, confirmWindow };
}
