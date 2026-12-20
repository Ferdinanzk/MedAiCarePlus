import { useState, type FormEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { canOpenAnotherApp } from '../lib/kebbi';
import { lookalikes, STEPS, type FamilyForm, type Step, type SwitchedOff } from '../lib/family';
import { LINE_BOT_LINK, LINE_BOT_QR } from '../lib/line-bot';
import MessageSwitches from './MessageSwitches';
import Button from './ui/Button';
import Card, { Panel } from './ui/Card';
import Disc from './ui/Disc';
import { TextField } from './ui/Field';
import { Fold } from './ui/FoldCard';
import { PageTitle } from './ui/Heading';
import Notice from './ui/Notice';
import { Steps } from './ui/Steps';

/** Adding somebody and connecting their LINE, one thing on each screen. The page (pages/Family.tsx) owns the steps and
 *  the requests; every action answers whether it worked. */
export default function FamilyConnect({ step, isNew, form, code, off, onForm, onWho, onCreate, onStep, onCheck, onClose }: {
  step: Step;
  /** Somebody already in the list has only the two LINE steps. */
  isNew: boolean;
  form: FamilyForm;
  code: string;
  off: SwitchedOff;
  onForm: (form: FamilyForm) => void;
  onWho: (relationship: 'family' | 'user') => void;
  onCreate: () => Promise<boolean>;
  onStep: (step: 'code') => void;
  /** Whether the code has arrived: true (the page then shows "done"), not yet (false), or it could not be asked (null). */
  onCheck: () => Promise<boolean | null>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [copied, setCopied] = useState(false);
  const self = form.relationship === 'user';
  const name = form.name;

  if (step === 'done') {
    return (
      <Card raised className="items-center text-center">
        <Disc icon="check_circle" tone="full" size="lg" />
        <div role="status" className="flex flex-col gap-gutter-sm">
          <h1 className="font-headline text-headline-lg text-balance text-on-surface">{t('family.doneTitle')}</h1>
          <p className="font-body text-body-lg text-on-surface-variant [overflow-wrap:anywhere]">{t(self ? 'family.doneSelf' : 'family.doneThem', { name })}</p>
        </div>
        <Button look="filled" onClick={onClose} className="w-full">{t('family.toList')}</Button>
      </Card>
    );
  }

  const steps: readonly Step[] = isNew ? STEPS : STEPS.slice(2);
  const now = steps.indexOf(step);
  const screen = (title: string, children: ReactNode) => (
    <div className="flex flex-col gap-gutter-md">
      <PageTitle>{title}</PageTitle>
      <Steps label={t('family.stepOf', { number: now + 1, total: steps.length })} steps={steps.map(one => ({ label: t(`family.steps.${one}`) }))} now={now} />
      {children}
    </div>
  );

  if (step === 'who') {
    return screen(t('family.who'), (
      <Card raised>
        <p className="font-body text-body-lg text-on-surface-variant">{t('family.together')}</p>
        <Button look="filled" icon="family_restroom" onClick={() => onWho('family')}>{t('family.whoFamily')}</Button>
        <Button icon="person" onClick={() => onWho('user')} className="min-h-[56px]">{t('family.whoSelf')}</Button>
      </Card>
    ));
  }

  if (step === 'name') {
    const create = async (event: FormEvent) => {
      event.preventDefault();
      setBusy(true);
      setProblem('');
      if (!await onCreate()) setProblem('family.addFailed');
      setBusy(false);
    };
    return screen(t(self ? 'setup.yourName' : 'family.theirName'), (
      <Card as="form" raised onSubmit={event => void create(event)}>
        <TextField label={t('register.name')} required maxLength={100} value={name} onChange={event => onForm({ ...form, name: event.target.value })} />
        {problem && <Notice role="alert" icon="error" tone="error">{t(problem)}</Notice>}
        <Button look="filled" type="submit" busy={busy} end="chevron_right">{t('common.next')}</Button>
        <Fold title={t('family.kinds')}>
          <div className="py-gutter-md"><MessageSwitches form={form} off={off} onChange={onForm} /></div>
        </Fold>
      </Card>
    ));
  }

  if (step === 'friend') {
    return screen(t('family.friend'), (
      <Card raised className="lg:grid lg:grid-cols-2 lg:grid-rows-[auto_auto_1fr] lg:items-start lg:gap-x-gutter-lg">
        <p className="font-body text-body-lg text-on-surface">{t(self ? 'family.friendSelf' : 'family.friendThem', { name })}</p>
        {/* On white and as wide as the card allows: another phone reads it from the screen */}
        <img src={LINE_BOT_QR} alt={t('setup.lineQr')} width={336} height={327} 
          className="-mx-gutter-md h-auto w-[calc(100%+32px)] max-w-[336px] self-center bg-surface-container-lowest lg:col-start-2 lg:row-span-3 lg:row-start-1 lg:mx-0 lg:w-full lg:justify-self-center" />
        <Button look="filled" end="chevron_right" onClick={() => onStep('code')}>{t('family.friendAdded')}</Button>
        {canOpenAnotherApp() && (
          <Panel>
            <p className="font-body text-body-lg text-on-surface">{t('family.thisPhone')}</p>
            <Button to={LINE_BOT_LINK} target="_blank" rel="noreferrer" icon="open_in_new">{t('family.openLine')}</Button>
          </Panel>
        )}
      </Card>
    ));
  }

  const alike = lookalikes(code);
  const copy = () => navigator.clipboard.writeText(code).then(() => setCopied(true), () => setCopied(false));
  const check = async () => {
    setBusy(true);
    setProblem('');
    const arrived = await onCheck();
    setBusy(false);
    if (!arrived) setProblem(arrived === false ? 'family.codeNotYet' : 'family.checkFailed');
  };
  return screen(t('family.sendCode'), (
    <Card raised>
      <p className="font-body text-body-lg text-on-surface [overflow-wrap:anywhere]">{t(self ? 'family.sendCodeSelf' : 'family.sendCodeThem', { name })}</p>
      <div className="flex flex-col items-center gap-gutter-sm rounded-lg border-2 border-primary/60 bg-surface-container-low px-gutter-xs py-gutter-lg text-center">
        <p className="max-w-full font-display text-[min(2rem,9.8vw)] font-bold leading-tight tracking-[0.12em] text-primary [overflow-wrap:anywhere]">{code}</p>
        {alike.length > 0 && (
          <p className="px-gutter-sm font-body text-body-md text-on-surface-variant">{alike.map(words => t(`family.lookalike.${words}`)).join(t('family.lookalike.comma'))}</p>
        )}
        {/* Without https the browser has no clipboard. */}
        {navigator.clipboard && canOpenAnotherApp() && (
          <Button icon={copied ? 'check' : 'content_copy'} onClick={() => void copy()}>{t(copied ? 'family.copied' : 'family.copy')}</Button>
        )}
      </div>
      {problem && <Notice role="status" icon="info" tone="look">{t(problem)}</Notice>}
      <p className="font-body text-body-lg text-on-surface">{t('family.afterSending')}</p>
      <Button look="filled" icon="send" busy={busy} onClick={() => void check()}>{t('family.codeSent')}</Button>
    </Card>
  ));
}
