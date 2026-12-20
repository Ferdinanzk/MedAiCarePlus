import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { MEMORY_KINDS, eventDay, noteDay, addMemory, deleteMemoryFact, fetchMemory, updateMemory, type MemoryFact, type MemoryGroup, type MemoryKind } from '../lib/memory-api';
import { factKey, type Remembered } from '../lib/memory-groups';
import { orGone } from '../lib/gone';
import { useStillHere } from '../hooks/useStillHere';
import MemoryPicture from './MemoryPicture';
import Button from './ui/Button';
import { Panel } from './ui/Card';
import Dialog, { ConfirmWindow } from './ui/Dialog';
import { Field, TextField } from './ui/Field';
import FoldCard from './ui/FoldCard';
import type { IconName } from './ui/icons';
import { INPUT } from './ui/input';
import Notice from './ui/Notice';
import { Empty, Failed, Loading } from './ui/States';
import { Choices } from './ui/Steps';
import { useQuestion } from './ui/useQuestion';

/** How many notes fit without folding, and how many a group shows before "show all". */
const FEW = 5;
const ERRORS: Record<string, string> = { invalid_fact: 'memory.invalid', memory_consent_required: 'memory.consentRequired' };
const DRAWINGS: Record<MemoryKind, IconName> = { name: 'chat_bubble', event: 'event_available', person: 'group', like: 'favorite', routine: 'wb_sunny' };

const localDay = (value?: string | null) => {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
};

/** When a note was said, how often, and where it comes from. */
function Origin({ fact }: { fact: MemoryFact }) {
  const { t } = useTranslation();
  const parts = [
    fact.event_date && t('memory.eventOn', { date: eventDay(fact.event_date) }),
    fact.last_said_at && t('memory.saidOn', { date: noteDay(fact.last_said_at) }),
    fact.last_said_at && fact.mentions && fact.mentions > 1 && t('memory.mentions', { count: fact.mentions }),
    fact.last_said_at && fact.first_said_at && localDay(fact.first_said_at) !== localDay(fact.last_said_at)
      && t('memory.firstSaid', { date: noteDay(fact.first_said_at) }),
    fact.source === 'patient' ? t('memory.youAdded') : t('memory.fromChats', { count: fact.conversation_ids.length }),
  ];
  return <p className="font-label text-label-sm text-on-surface-variant">{parts.filter(Boolean).join(' · ')}</p>;
}

/** What 小慈 remembers: the picture of people and topics, or every note as a sentence that can be changed and deleted. */
export default function MemoryPanel() {
  const { t } = useTranslation();
  const [items, setItems] = useState<MemoryFact[]>([]);
  const [enabled, setEnabled] = useState<boolean | null>(null);   // null: not read yet
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState<MemoryFact | null>(null);
  const [form, setForm] = useState<{ kind: MemoryKind; text: string; event_date: string } | null>(null);
  const removing = useQuestion<MemoryFact>(fact => factKey(fact.kind, fact.subject));
  const [view, setView] = useState<'people' | 'list'>('people');
  const [openKinds, setOpenKinds] = useState<MemoryKind[] | null>(null);   // null: nobody opened or closed one yet
  const [allOf, setAllOf] = useState<MemoryKind | null>(null);
  const [groups, setGroups] = useState<MemoryGroup[]>([]);
  // Come from a person or topic of the picture: its notes stand first in the list
  const [first, setFirst] = useState<string[]>([]);
  const box = useRef<HTMLElement>(null);

  const load = useCallback(async () => {
    try {
      const list = await fetchMemory();
      setItems(list.items);
      setEnabled(list.enabled);
      setGroups(list.groups ?? []);
      setError(now => (now === 'memory.loadFailed' ? '' : now));
    } catch {
      setError('memory.loadFailed');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void load(); }, 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const closeForm = () => { setForm(null); setEditing(null); setBusy(false); setError(''); };
  // An answer that comes after the form was closed touches no other note's form
  const stillHere = useStillHere(form ? `form ${editing ? factKey(editing.kind, editing.subject) : ''}` : 'list');

  const save = async () => {
    if (!form) return;
    const here = stillHere();
    setBusy(true);
    setError('');
    const problem = await (editing ? updateMemory(editing.kind, editing.subject, { text: form.text, event_date: form.event_date || null })
      : addMemory({ kind: form.kind, text: form.text, event_date: form.event_date || null }))
      .then(() => '', cause => ERRORS[cause instanceof Error ? cause.message : ''] ?? 'memory.saveFailed');
    if (here()) {
      if (!problem) closeForm();
      setError(problem);
      setBusy(false);
    }
    if (!problem) await load();
  };

  const remove = async (fact: MemoryFact) => {
    if (await removing.send(() => deleteMemoryFact(fact.kind, fact.subject).catch(orGone).then(() => true)) === 'done') await load();
  };

  const changeNotesOf = (group: Remembered) => {
    setFirst(group.notes.map(fact => factKey(fact.kind, fact.subject)));
    setOpenKinds([group.kind]);
    setAllOf(group.kind);
    setView('list');
  };
  // After the list is there: before, it would scroll for the picture it replaces
  useEffect(() => {
    if (first.length === 0) return;
    box.current?.scrollIntoView({ block: 'start' });
    box.current?.querySelector<HTMLElement>('[role="group"] [aria-pressed="true"]')?.focus({ preventScroll: true });
  }, [first]);

  const startEdit = (fact: MemoryFact) => {
    setError('');
    setEditing(fact);
    setForm({ kind: fact.kind, text: fact.text, event_date: fact.event_date ?? '' });
  };
  const startAdding = () => {
    setError('');
    setEditing(null);
    setForm({ kind: 'person', text: '', event_date: '' });
  };

  if (loading) return <Loading />;
  if (enabled === null) return <Failed title={t('memory.loadFailed')} onRetry={() => { setLoading(true); void load(); }} />;

  const folded = items.length > FEW;
  const opened = openKinds ?? (folded ? [] : [...MEMORY_KINDS]);
  const picture = groups.length > 0 && view === 'people';
  const isFirst = (fact: MemoryFact) => Number(first.includes(factKey(fact.kind, fact.subject)));
  const problem = error && <Notice role="alert" icon="error" tone="error">{t(error)}</Notice>;

  return (
    <section ref={box} aria-label={t('memory.title')} className="flex flex-col gap-gutter-md">
      {enabled ? <p className="font-body text-body-lg text-on-surface-variant">{t('memory.subtitle')}</p> : (
        <Notice icon="pause_circle" action={<Button look="link" to="/settings/robot" end="chevron_right">{t('memory.toSettings')}</Button>}>{t('memory.off')}</Notice>
      )}
      {!form && problem}

      {groups.length > 0 && (
        <div className="lg:max-w-md">
          <Choices label={t('memory.viewLabel')} value={view} onChange={next => { setView(next); setFirst([]); }}
            options={[{ value: 'people', label: t('memory.peopleView'), icon: 'group' },
              { value: 'list', label: `${t('memory.listView')} (${items.length})`, icon: 'description' }]} />
        </div>
      )}

      {picture && <MemoryPicture groups={groups} items={items} onChange={changeNotesOf} />}

      {!picture && (
        <>
          {items.length === 0 ? enabled && (
            <Empty icon="psychology" title={t('memory.empty')} action={<Button look="filled" icon="add" onClick={startAdding}>{t('memory.add')}</Button>}>
              {t('memory.emptyHelp')}
            </Empty>
          ) : enabled && <Button look="filled" icon="add" onClick={startAdding} className="sm:self-start">{t('memory.add')}</Button>}

          <div className="flex flex-col gap-gutter-sm">
            {MEMORY_KINDS.map(kind => {
              const group = items.filter(item => item.kind === kind).sort((a, b) => isFirst(b) - isFirst(a));
              if (group.length === 0) return null;
              const notes = folded && allOf !== kind ? group.slice(0, FEW) : group;
              return (
                <FoldCard key={kind} icon={DRAWINGS[kind]} title={`${t(`memory.kind.${kind}`)} (${group.length})`} open={opened.includes(kind)}
                  onOpen={() => {
                    setOpenKinds(opened.includes(kind) ? opened.filter(one => one !== kind) : [...opened, kind]);
                    setAllOf(null);
                  }}>
                  <ul className="flex flex-col gap-gutter-sm">
                    {notes.map(fact => (
                      <li key={factKey(fact.kind, fact.subject)}>
                        <Panel className="lg:flex-row lg:items-center lg:gap-gutter-md">
                          <div className="flex min-w-0 flex-1 flex-col gap-gutter-xs">
                            <p className="font-body text-body-lg text-on-surface [overflow-wrap:anywhere]">{fact.text}</p>
                            <Origin fact={fact} />
                          </div>
                          <div className="mt-gutter-xs flex flex-wrap justify-end gap-gutter-sm border-t border-outline-variant/40 pt-gutter-sm lg:mt-0 lg:border-0 lg:pt-0">
                            {enabled && <Button look="small" icon="edit" disabled={busy} onClick={() => startEdit(fact)}>{t('memory.edit')}</Button>}
                            <Button look="small" icon="delete" disabled={busy} onClick={() => { setError(''); removing.ask(fact); }}>{t('common.delete')}</Button>
                          </div>
                        </Panel>
                      </li>
                    ))}
                  </ul>
                  {notes.length < group.length && (
                    <Button end="expand_more" onClick={() => setAllOf(kind)} className="mt-gutter-sm w-full">{t('memory.showAll', { count: group.length })}</Button>
                  )}
                </FoldCard>
              );
            })}
          </div>
          {items.length > 0 && <p className="font-body text-body-md text-on-surface-variant">{t('memory.deleteNote')}</p>}
        </>
      )}

      {form && (
        <Dialog title={t(editing ? 'memory.editTitle' : 'memory.add')} onClose={closeForm} buttons={(
          <>
            <Button onClick={closeForm}>{t('common.cancel')}</Button>
            <Button look="filled" busy={busy} disabled={!form.text.trim()} onClick={() => void save()}>{t('memory.save')}</Button>
          </>
        )}>
          <div className="flex flex-col gap-gutter-md">
            {!editing && (
              <Field label={t('memory.kindLabel')}>
                {control => (
                  <select {...control} value={form.kind} onChange={event => setForm({ ...form, kind: event.target.value as MemoryKind })} className={INPUT}>
                    {MEMORY_KINDS.map(kind => <option key={kind} value={kind}>{t(`memory.kind.${kind}`)}</option>)}
                  </select>
                )}
              </Field>
            )}
            {form.kind === 'name' ? (
              <TextField label={t('memory.nameLabel')} value={form.text} maxLength={160} onChange={event => setForm({ ...form, text: event.target.value })} />
            ) : (
              <Field label={t('memory.textLabel')}>
                {control => (   // a note is one line for the server: longer ones only wrap here
                  <textarea {...control} rows={3} value={form.text} maxLength={160} className={INPUT}
                    onChange={event => setForm({ ...form, text: event.target.value.replace(/\n/g, ' ') })} />
                )}
              </Field>
            )}
            {form.kind === 'event' && (
              <TextField label={t('memory.dateLabel')} type="date" value={form.event_date} onChange={event => setForm({ ...form, event_date: event.target.value })} />
            )}
            {problem}
          </div>
        </Dialog>
      )}

      {removing.about && (
        <ConfirmWindow danger question={removing} title={t('memory.deleteConfirm')} yes={t('memory.deleteYes')} no={t('memory.keep')}
          failed={t('conversations.deleteFailed')} onYes={() => void remove(removing.about!)}>
          <Panel className="mb-gutter-sm"><p className="text-on-surface">{removing.about.text}</p></Panel>
          {t('memory.deleteHelp')}
        </ConfirmWindow>
      )}
    </section>
  );
}
