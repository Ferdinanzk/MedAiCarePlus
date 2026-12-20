import { useEffect, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { formOf, type FamilyContact, type FamilyForm, type SwitchedOff } from '../lib/family';
import MessageSwitches from './MessageSwitches';
import Button from './ui/Button';
import Card from './ui/Card';
import { ConfirmWindow } from './ui/Dialog';
import { Field, TextField } from './ui/Field';
import { INPUT } from './ui/input';
import Notice from './ui/Notice';
import type { Question } from './ui/useQuestion';

const TITLE = 'font-title text-title-lg text-on-surface';

/** One person of the family page: their LINE, which messages they get, their name, and removing them. */
export default function FamilyPerson({ contact, off, removing, onSave, onRemove, onTest, onConnect }: {
  contact: FamilyContact;
  off: SwitchedOff;
  /** The page's question before this person is removed: it outlives this screen, as its answer may. */
  removing: Question<number>;
  /** After it the page goes back to the list, as after onSave. */
  onRemove: () => void;
  /** Each answers whether it worked. */
  onSave: (form: FamilyForm) => Promise<boolean>;
  onTest: () => Promise<boolean>;
  onConnect: () => Promise<boolean>;
}) {
  const { t, i18n } = useTranslation();
  const [form, setForm] = useState(() => formOf(contact));
  const [busy, setBusy] = useState<'save' | 'test' | 'connect' | null>(null);
  const [failed, setFailed] = useState<'save' | 'connect' | null>(null);
  const [test, setTest] = useState<'sent' | 'failed' | null>(null);
  const self = contact.relationship === 'user';
  const { leave } = removing;
  useEffect(() => leave, [leave]);   // the question goes with the screen

  const run = async (what: 'save' | 'connect', action: () => Promise<boolean>) => {
    setBusy(what);
    setFailed(null);
    if (!await action()) setFailed(what);
    setBusy(null);
  };

  const sendTest = async () => {
    setBusy('test');
    setTest(null);
    setTest(await onTest() ? 'sent' : 'failed');
    setBusy(null);
  };

  const connect = (
    <>
      <Button look={contact.verified ? 'outlined' : 'filled'} icon="link" busy={busy === 'connect'} disabled={busy !== null} onClick={() => void run('connect', onConnect)}>
        {t(contact.verified ? 'family.connectAgain' : 'family.connect')}
      </Button>
      {failed === 'connect' && <Notice role="alert" icon="error" tone="error">{t('family.codeFailed')}</Notice>}
    </>
  );

  return (
    <>
      <Card raised={!contact.verified} edge={contact.verified ? 'none' : 'now'} aria-labelledby="line-title">
        <div className="flex flex-col gap-gutter-xs">
          <h2 id="line-title" className={TITLE}>LINE</h2>
          <p className="font-body text-body-lg text-on-surface-variant">
            {!contact.verified ? t('family.notConnectedHelp')
              : contact.verified_at ? t('family.connectedOn', { date: new Date(contact.verified_at)
                .toLocaleDateString(i18n.language, { year: 'numeric', month: 'long', day: 'numeric' }) })
                : t('family.connected')}
          </p>
          {contact.line_id && <p className="break-all font-label text-label-sm text-on-surface-variant">{t('family.lineId', { id: contact.line_id })}</p>}
        </div>
        {!contact.verified && connect}
        {contact.verified && contact.line_id && (
          <>
            <Button icon="send" busy={busy === 'test'} disabled={busy !== null} onClick={() => void sendTest()}>{t('family.sendTest')}</Button>
            {test === 'sent' && <Notice role="status" icon="check_circle" tone="fine">{t('family.testSent', { name: contact.name })}</Notice>}
            {test === 'failed' && (
              <>
                <Notice role="alert" icon="error" tone="error" title={t('family.testFailed')}>{t('family.connectAgainHelp', { name: contact.name })}</Notice>
                {connect}
              </>
            )}
          </>
        )}
      </Card>

      <form onSubmit={(event: FormEvent) => { event.preventDefault(); void run('save', () => onSave(form)); }} className="flex flex-col gap-gutter-md">
        <Card aria-labelledby="kinds-title">
          <h2 id="kinds-title" className={TITLE}>{t('family.kinds')}</h2>
          <MessageSwitches form={form} off={off} onChange={setForm} />
        </Card>
        <Card as="div">
          <TextField label={t('register.name')} required maxLength={100} value={form.name} onChange={event => setForm({ ...form, name: event.target.value })} />
          <Field label={t('family.relationship')}>
            {control => (
              <select {...control} value={form.relationship} className={INPUT} onChange={event => setForm({ ...form, relationship: event.target.value })}>
                <option value="family">{t('family.roleFamily')}</option>
                <option value="user">{t('family.roleUser')}</option>
              </select>
            )}
          </Field>
        </Card>
        {failed === 'save' && <Notice role="alert" icon="error" tone="error">{t('family.saveFailed')}</Notice>}
        <Button look={contact.verified ? 'filled' : 'strong'} type="submit" busy={busy === 'save'} disabled={busy !== null}>{t('common.save')}</Button>
      </form>

      <Button look="leave" icon="delete" disabled={busy !== null} onClick={() => removing.ask(contact.id)}>{t('family.remove')}</Button>
      {removing.about === contact.id && (
        <ConfirmWindow danger question={removing} title={t('family.removeAsk', { name: contact.name })} yes={t('family.removeYes')} no={t('family.keep')}
          failed={t('family.removeFailed')} onYes={onRemove}>{t(self ? 'family.removeSelf' : 'family.removeFamily', { name: contact.name })}</ConfirmWindow>
      )}
    </>
  );
}
