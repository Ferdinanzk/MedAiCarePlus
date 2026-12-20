import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import DoseVideoCard from '../components/DoseVideoCard';
import FamilyConnect from '../components/FamilyConnect';
import FamilyPerson from '../components/FamilyPerson';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Card from '../components/ui/Card';
import { PageTitle } from '../components/ui/Heading';
import Notice from '../components/ui/Notice';
import Row from '../components/ui/Row';
import { Empty, Failed, Loading } from '../components/ui/States';
import { useQuestion } from '../components/ui/useQuestion';
import { useStillHere } from '../hooks/useStillHere';
import { getFaceAuthHeaders, getFaceSession } from '../lib/face-auth';
import { goneIsDone } from '../lib/gone';
import { formOf, NEW_PERSON, type FamilyContact, type FamilyForm, type Step, type SwitchedOff } from '../lib/family';
import { notifyApi } from '../lib/notify-api';

/** Who is being added or connected. Kept in the page's memory, so a reload goes back to the list. */
interface Flow {
  /** null until the person is added. */
  id: number | null;
  /** Somebody already in the list has only the two LINE steps. */
  isNew: boolean;
  form: FamilyForm;
  code: string;
}

const send = (path: string, method: string, body?: unknown) => fetch(`/api/family/contacts${path}`, {
  method,
  headers: { ...getFaceAuthHeaders(), 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
}).catch(() => null);

/** Who gets a message about the patient, and is their LINE connected? The list first; one person's settings, and the
 *  way to connect a LINE, each have a screen of their own (?person=, ?step=, so the phone's back key goes one back). */
export default function Family() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const [contacts, setContacts] = useState<FamilyContact[] | null>(null);
  const [unread, setUnread] = useState(false);
  const [off, setOff] = useState<SwitchedOff>({});
  const [flow, setFlow] = useState<Flow | null>(null);
  const [connectingId, setConnectingId] = useState<number | null>(null);
  const [failedId, setFailedId] = useState<number | null>(null);
  /** Said on the list, also when the answer came after the person had left that screen. */
  const [notice, setNotice] = useState<{ text: string; failed?: boolean } | null>(null);
  const asked = useRef(0);
  const removing = useQuestion<number>();

  /** The people as the server has them now; null when they cannot be read. The list shows only the newest answer. */
  const fetchContacts = useCallback(async (): Promise<FamilyContact[] | null> => {
    const request = ++asked.current;
    const response = await fetch('/api/family/contacts', { headers: getFaceAuthHeaders() }).catch(() => null);
    const rows = response?.ok ? await response.json().catch(() => null) as FamilyContact[] | null : null;
    if (request === asked.current) {
      setUnread(rows === null);
      if (rows) setContacts(rows);
    }
    return rows;
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void fetchContacts(); }, 0);
    fetch('/api/notify/settings', { headers: getFaceAuthHeaders() }).then(async response => {
      if (!response.ok) return;
      const settings = await response.json();
      setOff({
        notify_missed: !settings.notify_family_on_missed,
        notify_emotion: !settings.notify_family_on_bad_mood,
        notify_taken: !settings.notify_family_on_taken,
      });
    }).catch(() => undefined);
    return () => window.clearTimeout(timer);
  }, [fetchContacts]);

  // A step that no longer fits (a reload, or back after the person was added) shows the list. "Done" also needs the
  // server's word that this very person is connected.
  const wanted = params.get('step') as Step | null;
  const fits = wanted === 'who' || wanted === 'name' ? flow?.id === null
    : wanted === 'done' ? !!contacts?.some(contact => contact.id === flow?.id && contact.verified) : flow?.id != null;
  const step = flow && wanted && fits ? wanted : null;
  const person = step ? undefined : contacts?.find(contact => String(contact.id) === params.get('person'));
  const view = step ? `${step} ${flow?.id}` : person ? `person ${person.id}` : 'list';
  useEffect(() => { window.scrollTo(0, 0); }, [view]);
  // The list then says so in its address too. Not at once: a new step's person is there a moment before the step itself
  useEffect(() => {
    if (!wanted || step) return;
    const timer = window.setTimeout(() => setParams({}, { replace: true }), 300);
    return () => window.clearTimeout(timer);
  }, [wanted, step, setParams]);
  const stillHere = useStillHere(view);

  const showList = () => setParams({}, { replace: true });

  const startAdding = () => {
    setNotice(null);
    setFlow({ id: null, isNew: true, form: NEW_PERSON, code: '' });
    setParams({ step: 'who' });
  };

  const generateCodeForContact = async (contactId: number, form: FamilyForm): Promise<boolean> => {
    const here = stillHere();
    const { code } = await notifyApi.generateCode(contactId).catch(() => ({ code: undefined }));
    setFailedId(code ? null : contactId);
    if (!code) return false;
    void fetchContacts();
    if (!here()) return true;
    setFlow({ id: contactId, isNew: false, form, code });
    setParams({ step: 'friend' });
    return true;
  };

  const connect = async (contact: FamilyContact) => {
    setNotice(null);
    setConnectingId(contact.id);
    await generateCodeForContact(contact.id, formOf(contact));
    setConnectingId(null);
  };

  const create = async (form: FamilyForm): Promise<boolean> => {
    if (!getFaceAuthHeaders().Authorization) return false;
    const here = stillHere();
    const response = await send('', 'POST', form);
    if (!response?.ok) {
      if (!here()) setNotice({ text: t('family.addFailedFor', { name: form.name }), failed: true });
      return false;
    }
    const { id, name, code } = await response.json();
    void fetchContacts();
    if (!here()) return true;
    if (!code) { showList(); return true; }
    setFlow({ id, isNew: true, form: { ...form, name }, code });
    setParams({ step: 'friend' }, { replace: true });   // back never adds the same person twice
    return true;
  };

  const changed = async (text: string, here: () => boolean) => {
    await fetchContacts();
    setNotice({ text });
    if (here()) showList();
  };

  /** A change of one person, then back to the list; `done` and `failed` say how it went there, with the name. */
  const change = async (request: Promise<Response | null>, name: string, done: string, failed: string): Promise<boolean> => {
    const here = stillHere();
    const response = await request;
    if (!response?.ok) {
      if (!here()) setNotice({ text: t(failed, { name }), failed: true });
      return false;
    }
    await changed(t(done, { name }), here);
    return true;
  };

  const remove = async ({ id, name }: FamilyContact) => {
    const here = stillHere();
    const answer = await removing.send(async () => !!goneIsDone(await send(`/${id}`, 'DELETE'))?.ok);
    if (answer === 'done') await changed(t('family.removed', { name }), here);
    if (answer === 'failed' && !here()) setNotice({ text: t('family.removeFailedFor', { name }), failed: true });
  };

  /** Whether the code has arrived; null: it could not be asked. Only the person on the screen can become connected. */
  const check = async (id: number): Promise<boolean | null> => {
    const here = stillHere();
    const rows = await fetchContacts();
    if (!rows) return null;
    const arrived = rows.some(contact => contact.id === id && contact.verified);
    if (arrived && here()) setParams({ step: 'done' });
    return arrived;
  };

  if (flow && step) {
    return (
      <div className={`mx-auto max-w-xl ${step === 'friend' ? 'lg:max-w-4xl' : ''}`}>
        <FamilyConnect key={view} step={step} isNew={flow.isNew} form={flow.form} code={flow.code} off={off}
          onForm={form => setFlow({ ...flow, form })}
          onWho={relationship => {
            setFlow({ ...flow, form: { ...flow.form, relationship, name: relationship === 'user' ? getFaceSession()?.name ?? '' : '' } });
            setParams({ step: 'name' });
          }}
          onCreate={() => create(flow.form)}
          onStep={next => setParams({ step: next })}
          onCheck={() => check(flow.id!)}
          onClose={() => { setFlow(null); showList(); }} />
      </div>
    );
  }

  /** Whether this person's LINE gets messages, in words. */
  const state = (contact: FamilyContact) => {
    if (!contact.verified) return <Badge tone="look" icon="link_off">{t('family.notConnected')}</Badge>;
    return contact.notify_missed || contact.notify_taken || contact.notify_emotion || contact.notify_weekly
      ? <Badge tone="fine" icon="check_circle">{t('family.connected')}</Badge>
      : <Badge tone="quiet" icon="notifications_off">{t('family.connectedSilent')}</Badge>;
  };

  if (person) {
    return (
      <div className="mx-auto flex max-w-2xl flex-col gap-gutter-md">
        <PageTitle badge={state(person)}>{person.name}</PageTitle>
        <FamilyPerson key={person.id} contact={person} off={off}
          onSave={form => change(send(`/${person.id}`, 'PATCH', form), form.name, 'family.saved', 'family.saveFailedFor')}
          removing={removing} onRemove={() => void remove(person)}
          onTest={async () => !!(await send(`/${person.id}/test`, 'POST'))?.ok}
          onConnect={() => generateCodeForContact(person.id, formOf(person))} />
      </div>
    );
  }

  const switchedOff = (['notify_missed', 'notify_emotion'] as const).filter(kind => off[kind]);
  let help = '';
  let people: ReactNode;
  if (!contacts) {
    people = unread ? <Failed title={t('family.unread')} onRetry={() => { setUnread(false); void fetchContacts(); }} /> : <Loading />;
  } else if (contacts.length === 0) {
    people = (
      <Empty icon="family_restroom" title={t('family.empty')} action={<Button look="filled" icon="person_add" onClick={startAdding}>{t('family.add')}</Button>}>
        {t('family.emptyHelp')}
      </Empty>
    );
  } else {
    // Who is not connected yet comes first, with the way to connect; the page's one filled button is the first one's
    const waiting = contacts.filter(contact => !contact.verified);
    const connected = contacts.filter(contact => contact.verified);
    help = [connected.length > 0 ? t('family.connectedCount', { count: connected.length }) : '',
      waiting.length > 0 ? t('family.waitingCount', { count: waiting.length }) : ''].filter(Boolean).join(t('family.and')) + t('family.stop');
    const settings = (contact: FamilyContact) => { setNotice(null); setParams({ person: String(contact.id) }); };
    const role = (contact: FamilyContact) => t(contact.relationship === 'user' ? 'family.roleUser' : 'family.roleFamily');
    people = (
      <>
        {(waiting.length > 0 || switchedOff.length === 0) && (
          <Notice icon="info">{switchedOff.length === 0 && t('family.receives')} {waiting.length > 0 && t('family.waitingHelp')}</Notice>
        )}
        {switchedOff.length > 0 && (
          <Notice icon="notifications_off" tone="look" action={<Button look="link" to="/settings/reminders" end="chevron_right">{t('family.goToSettings')}</Button>}>
            {t('family.someOff', { kinds: switchedOff.map(kind => t(`family.kind.${kind}.title`)).join(t('family.lookalike.comma')) })}
          </Notice>
        )}
        <div className="grid grid-cols-1 items-start gap-gutter-md empty:hidden lg:grid-cols-2">
          {waiting.map((contact, index) => (
            <Card key={contact.id} as="article" edge={index === 0 ? 'now' : 'none'} raised={index === 0} className="min-w-0">
              <div className="flex flex-col items-start gap-gutter-sm">
                <div className="min-w-0 max-w-full">
                  <h2 className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{contact.name}</h2>
                  <p className="font-body text-body-md text-on-surface-variant">{role(contact)}</p>
                </div>
                {state(contact)}
              </div>
              {failedId === contact.id && <Notice role="alert" icon="error" tone="error">{t('family.codeFailed')}</Notice>}
              <div className="flex flex-col gap-gutter-sm">
                <Button look={index === 0 ? 'filled' : 'strong'} icon="link" busy={connectingId === contact.id} disabled={connectingId !== null}
                  onClick={() => void connect(contact)} aria-label={`${t('family.connect')}: ${contact.name}`}>{t('family.connect')}</Button>
                <Button end="chevron_right" onClick={() => settings(contact)} aria-label={`${t('family.open')}: ${contact.name}`}>{t('family.open')}</Button>
              </div>
            </Card>
          ))}
        </div>
        <div className="flex flex-col gap-gutter-sm empty:hidden">
          {connected.map(contact => (
            <Row key={contact.id} icon="person" title={contact.name} badge={state(contact)} onClick={() => settings(contact)}>
              {role(contact)} · {t('family.open')}
            </Row>
          ))}
        </div>
        <Button look="strong" icon="person_add" onClick={startAdding}>{t('family.add')}</Button>
      </>
    );
  }

  return (
    <div className="flex flex-col gap-gutter-md">
      <PageTitle help={help}>{t('family.title')}</PageTitle>
      {notice && (
        <Notice role={notice.failed ? 'alert' : 'status'} icon={notice.failed ? 'error' : 'check_circle'} tone={notice.failed ? 'error' : 'fine'}>{notice.text}</Notice>
      )}
      {people}
      <DoseVideoCard />
    </div>
  );
}
