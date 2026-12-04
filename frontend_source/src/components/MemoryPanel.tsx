import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Brain, Loader2, Pencil, Plus, Trash2 } from 'lucide-react';
import { addMemory, deleteMemoryFact, fetchMemory, updateMemory, type MemoryFact, type MemoryGraphData, type MemoryKind } from '../lib/memory-api';
import MemoryGraph from './MemoryGraph';

const ORDER: MemoryKind[] = ['name', 'event', 'person', 'like', 'routine'];
const ERRORS: Record<string, string> = { invalid_fact: 'memory.invalid', memory_consent_required: 'memory.consentRequired' };

const localDay = (value?: string | null) => {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
};

const localMonthDay = (value?: string | null) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return `${date.getMonth() + 1}/${date.getDate()}`;
};

export default function MemoryPanel() {
  const { t } = useTranslation();
  const [items, setItems] = useState<MemoryFact[]>([]);
  const [enabled, setEnabled] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState<MemoryFact | null>(null);
  const [form, setForm] = useState<{ kind: MemoryKind; text: string; event_date: string } | null>(null);
  const [view, setView] = useState<'list' | 'map'>('list');
  const [graph, setGraph] = useState<MemoryGraphData | null>(null);

  const load = useCallback(async () => {
    try {
      const list = await fetchMemory();
      setItems(list.items);
      setEnabled(list.enabled);
      setGraph(list.graph ?? null);
      setError('');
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

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError('');
    try {
      await action();
      setForm(null);
      setEditing(null);
      await load();
    } catch (cause) {
      setError(ERRORS[cause instanceof Error ? cause.message : ''] ?? 'memory.saveFailed');
    } finally {
      setBusy(false);
    }
  };

  const save = () => form && run(() => (editing
    ? updateMemory(editing.kind, editing.subject, { text: form.text, event_date: form.event_date || null })
    : addMemory({ kind: form.kind, text: form.text, event_date: form.event_date || null })));

  const remove = (fact: MemoryFact) => {
    if (!confirm(t('memory.deleteConfirm'))) return;
    void run(() => deleteMemoryFact(fact.kind, fact.subject));
  };

  const startEdit = (fact: MemoryFact) => {
    setEditing(fact);
    setForm({ kind: fact.kind, text: fact.text, event_date: fact.event_date ?? '' });
  };

  if (loading) return <p role="status" className="flex items-center gap-2 text-base text-gray-600 dark:text-gray-300"><Loader2 className="w-4 h-4 animate-spin" />{t('common.loading')}</p>;

  return (
    <section aria-labelledby="memory-title" className="bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-700 shadow-sm p-4 space-y-4">
      <div className="flex items-start gap-3">
        <div className="w-10 h-10 bg-blue-50 rounded-full flex items-center justify-center shrink-0"><Brain className="w-5 h-5 text-[#0057B8]" /></div>
        <div>
          <h3 id="memory-title" className="text-lg font-semibold text-gray-900 dark:text-gray-100">{t('memory.title')}</h3>
          <p className="text-base text-gray-600 dark:text-gray-300">{enabled ? t('memory.subtitle') : t('memory.off')}</p>
        </div>
      </div>

      {error && <p role="alert" className="rounded-xl bg-red-50 dark:bg-red-950 p-3 text-base text-red-700 dark:text-red-200">{t(error)}</p>}

      <div className="flex gap-2" role="group" aria-label={t('memory.viewLabel')}>
        <button type="button" onClick={() => setView('list')} aria-pressed={view === 'list'} className={`min-h-12 flex-1 rounded-xl border px-4 py-2 text-base font-semibold ${view === 'list' ? 'border-[#0057B8] bg-blue-50 dark:bg-blue-950 text-[#0057B8] dark:text-blue-200' : 'border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-200'}`}>
          {t('memory.listView')}
        </button>
        <button type="button" onClick={() => setView('map')} aria-pressed={view === 'map'} className={`min-h-12 flex-1 rounded-xl border px-4 py-2 text-base font-semibold ${view === 'map' ? 'border-[#0057B8] bg-blue-50 dark:bg-blue-950 text-[#0057B8] dark:text-blue-200' : 'border-gray-300 dark:border-gray-600 text-gray-700 dark:text-gray-200'}`}>
          {t('memory.mapView')}
        </button>
      </div>

      {view === 'map' ? <MemoryGraph graph={graph} items={items} /> : <>
      {items.length === 0 && <p className="text-base text-gray-600 dark:text-gray-300">{t('memory.empty')}</p>}

      {ORDER.map(kind => {
        const group = items.filter(item => item.kind === kind);
        if (group.length === 0) return null;
        return (
          <div key={kind} className="space-y-2">
            <h4 className="text-base font-semibold text-gray-700 dark:text-gray-200">{t(`memory.kind.${kind}`)}</h4>
            <ul className="space-y-2">
              {group.map(fact => (
                <li key={`${fact.kind}:${fact.subject}`} className="flex items-start gap-3 rounded-xl bg-gray-50 dark:bg-gray-800 p-3">
                  <div className="flex-1 min-w-0">
                    <p className="text-base text-gray-900 dark:text-gray-100 break-words">{fact.text}</p>
                    {fact.last_said_at && <p className="text-base text-gray-600 dark:text-gray-300 mt-1">
                      {t('memory.saidOn', { date: localMonthDay(fact.last_said_at) })}
                      {fact.mentions && fact.mentions > 1 ? ` · ${t('memory.mentions', { count: fact.mentions })}` : ''}
                      {fact.first_said_at && localDay(fact.first_said_at) !== localDay(fact.last_said_at)
                        ? ` · ${t('memory.firstSaid', { date: localMonthDay(fact.first_said_at) })}` : ''}
                    </p>}
                    <p className="text-base text-gray-600 dark:text-gray-300 mt-1">
                      {fact.event_date && <span className="mr-2">{fact.event_date}</span>}
                      {fact.source === 'patient' ? t('memory.youAdded') : t('memory.fromChats', { count: fact.conversation_ids.length })}
                    </p>
                  </div>
                  {enabled && (
                    <button onClick={() => startEdit(fact)} disabled={busy} aria-label={t('memory.edit')} className="min-h-12 min-w-12 flex items-center justify-center rounded-lg text-gray-600 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-700">
                      <Pencil className="w-4 h-4" />
                    </button>
                  )}
                  <button onClick={() => remove(fact)} disabled={busy} aria-label={t('common.delete')} className="min-h-12 min-w-12 flex items-center justify-center rounded-lg text-red-600 dark:text-red-300 hover:bg-red-50 dark:hover:bg-red-950">
                    <Trash2 className="w-4 h-4" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        );
      })}

      {enabled && !form && (
        <button onClick={() => { setEditing(null); setForm({ kind: 'person', text: '', event_date: '' }); }} className="min-h-12 px-4 py-2 rounded-xl border border-[#0057B8] text-[#0057B8] font-medium flex items-center gap-2">
          <Plus className="w-4 h-4" />{t('memory.add')}
        </button>
      )}
      </>}

      {form && (
        <div className="space-y-3 rounded-xl border border-gray-200 dark:border-gray-700 p-3">
          {!editing && (
            <label className="block text-base text-gray-700 dark:text-gray-200">{t('memory.kindLabel')}
              <select value={form.kind} onChange={event => setForm({ ...form, kind: event.target.value as MemoryKind })} className="mt-1 block w-full min-h-12 rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3">
                {ORDER.map(kind => <option key={kind} value={kind}>{t(`memory.kind.${kind}`)}</option>)}
              </select>
            </label>
          )}
          <label className="block text-base text-gray-700 dark:text-gray-200">{form.kind === 'name' ? t('memory.nameLabel') : t('memory.textLabel')}
            <input value={form.text} maxLength={160} onChange={event => setForm({ ...form, text: event.target.value })} className="mt-1 block w-full min-h-12 rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3" />
          </label>
          {form.kind === 'event' && (
            <label className="block text-base text-gray-700 dark:text-gray-200">{t('memory.dateLabel')}
              <input type="date" value={form.event_date} onChange={event => setForm({ ...form, event_date: event.target.value })} className="mt-1 block w-full min-h-12 rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3" />
            </label>
          )}
          <div className="flex gap-3">
            <button onClick={() => void save()} disabled={busy || !form.text.trim()} className="min-h-12 px-5 py-2 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50">{t('memory.save')}</button>
            <button onClick={() => { setForm(null); setEditing(null); }} className="min-h-12 px-5 py-2 rounded-xl bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-100 font-medium">{t('common.cancel')}</button>
          </div>
        </div>
      )}

      <p className="text-base text-gray-600 dark:text-gray-300">{t('memory.deleteNote')}</p>
    </section>
  );
}
