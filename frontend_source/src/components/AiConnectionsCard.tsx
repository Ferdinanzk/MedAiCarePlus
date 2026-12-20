import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError } from '../lib/reachy-api';
import {
  AI_JOBS, AI_KINDS, LIVE_VOICES, addConnection, addModel, checkLive, deleteConnection, deleteModel, fetchAiSettings,
  fetchRemoteModels, liveChoice, liveUnsaved, mergeJobs, saveJobs, saveLive, testModel, updateConnection, updateModel,
  type AiJob, type AiJobChoice, type AiKind, type AiLiveChoice, type AiModel, type AiSettings, type AiTestResult,
  type AiThinkingLevel,
} from '../lib/ai-connections-api';
import { acceptedLevels, nearestLevel, offeredLevels, sentLevel, thinkingMs, tooSlow } from '../lib/ai-thinking';
import Button from './ui/Button';
import Card from './ui/Card';
import { Field, TextField } from './ui/Field';
import Icon from './ui/Icon';
import type { IconName } from './ui/icons';
import Notice from './ui/Notice';
import { Loading } from './ui/States';
import { INPUT } from './ui/input';
import { useConfirm } from './ui/useConfirm';

/** Codes api_ai.py answers with; anything else shows the general message. */
const KNOWN_ERRORS = ['in_use', 'untested_model', 'not_found', 'invalid_base_url', 'invalid_name', 'invalid_kind',
  'key_unreadable', 'no_key', 'already_exists', 'notice_incomplete', 'remote_models_unavailable', 'invalid_request'];
/** Codes a model's Test result or last call can carry instead of the service's own words (ai_profile.py). */
const MODEL_ERRORS = ['not_chat_model', 'thinking_budget'];
/** Codes a live voice Check can save as its error (live_client.CODES); anything else is shown as it came. */
const LIVE_ERRORS = ['live_auth', 'live_unavailable', 'rate_limit_exceeded', 'content_filter', 'live_closed'];
const PART = 'font-title text-title-lg text-on-surface';
const TEXT = 'font-body text-body-md text-on-surface-variant [overflow-wrap:anywhere]';
/** One connection, model or job, and the forms to add one. */
const BOX = 'flex min-w-0 flex-col gap-gutter-sm rounded-lg bg-surface-container-low p-gutter-md';
const THREE = 'grid grid-cols-1 gap-gutter-sm sm:grid-cols-3 sm:items-start';
/** The small buttons of one box, beside each other. */
const BUTTONS = 'flex flex-wrap gap-gutter-sm [&>*]:flex-[1_1_auto] sm:[&>*]:flex-none';

/** How a test went, in words with a drawing. */
function Outcome({ icon, children }: { icon?: IconName; children: ReactNode }) {
  return (
    <span className={`flex items-start gap-gutter-xs ${icon === 'error' ? 'text-error' : icon ? 'text-primary' : ''}`}>
      {icon && <Icon name={icon} className="mt-[0.1875rem] text-title-md" />}<span className="min-w-0">{children}</span>
    </span>
  );
}

interface ConnectionDraft { kind: AiKind; name: string; base_url: string; api_key: string; service_name: string }
interface ModelDraft { connection_id: number; model_id: string; company: string; region: string; retention: string }
interface NoticeDraft { ref: number; company: string; region: string; retention: string }

const errorCode = (cause: unknown) => (cause instanceof ApiError && KNOWN_ERRORS.includes(cause.message) ? cause.message : 'failed');

/** Brings a refusal into view when it appears. Outside the component, so React calls it once per mount, not on
 *  every render (it would pull the page back while the person types). */
const reveal = (node: HTMLElement | null) => { node?.scrollIntoView({ block: 'nearest' }); };

/** A refusal and where it shows: next to what caused it ('connection:<id>', 'newConnection', 'model:<ref>',
 *  'newModel' or 'jobs'), not at the top of a long card. */
interface CardError { code: string; at: string }

export default function AiConnectionsCard() {
  const { t } = useTranslation();
  const { ask, confirmWindow } = useConfirm();
  const [settings, setSettings] = useState<AiSettings | null>(null);
  const [jobs, setJobs] = useState<Record<AiJob, AiJobChoice> | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [error, setError] = useState<CardError | null>(null);
  const [jobsSaved, setJobsSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState<number | null>(null);
  const [results, setResults] = useState<Record<number, AiTestResult>>({});
  const [connectionDraft, setConnectionDraft] = useState<ConnectionDraft | null>(null);
  const [modelDraft, setModelDraft] = useState<ModelDraft | null>(null);
  const [remoteModels, setRemoteModels] = useState<string[]>([]);
  const [keyDraft, setKeyDraft] = useState<{ id: number; key: string } | null>(null);
  const [noticeDraft, setNoticeDraft] = useState<NoticeDraft | null>(null);
  /** The live voice form while it differs from the saved setup; null shows the saved setup (liveChoice). */
  const [liveDraft, setLiveDraft] = useState<AiLiveChoice | null>(null);
  const [liveChecking, setLiveChecking] = useState(false);

  useEffect(() => {
    let active = true;
    fetchAiSettings().then(
      next => { if (active) { setSettings(next); setJobs(next.jobs); } },
      () => { if (active) setLoadFailed(true); },
    );
    return () => { active = false; };
  }, []);

  /** One change; the server answers with the whole card. A refusal shows at `at`. `done` runs only after a success
   *  (e.g. closing a form). Unsaved job choices survive every change except saving the jobs themselves. */
  const run = async (at: string, action: () => Promise<AiSettings>, done?: () => void, savesJobs = false) => {
    setBusy(true);
    setError(null);
    setJobsSaved(false);
    try {
      const next = await action();
      setSettings(next);
      setJobs(current => (savesJobs || !current ? next.jobs
        : mergeJobs(current, next.jobs, next.models.filter(model => model.tested).map(model => model.model_ref))));
      done?.();
    } catch (cause) {
      setError({ code: errorCode(cause), at });
    } finally {
      setBusy(false);
    }
  };

  const runTest = async (ref: number) => {
    setTesting(ref);
    setError(null);
    try {
      const { settings: next, ...result } = await testModel(ref);
      setResults(previous => ({ ...previous, [ref]: result }));
      setSettings(next);
    } catch (cause) {
      setError({ code: errorCode(cause), at: `model:${ref}` });
    } finally {
      setTesting(null);
    }
  };

  /** Check tries the saved live setup; the server saves its time or its error code. `run` catches every failure, so
   *  the spinner always stops. */
  const runLiveCheck = async () => {
    setLiveChecking(true);
    await run('live', checkLive);
    setLiveChecking(false);
  };

  const loadRemoteModels = async (id: number) => {
    setBusy(true);
    setError(null);
    try {
      setRemoteModels((await fetchRemoteModels(id)).models);
    } catch (cause) {
      setError({ code: errorCode(cause), at: 'newModel' });
    } finally {
      setBusy(false);
    }
  };

  const heading = (
    <div className="flex items-start gap-gutter-sm">
      <Icon name="psychology" className="mt-[0.1875rem] text-headline-md text-primary" />
      <div className="min-w-0">
        <h2 id="ai-title" className={PART}>{t('aiConnections.title')}</h2>
        <p className={TEXT}>{t('aiConnections.subtitle')}</p>
      </div>
    </div>
  );

  if (!settings || !jobs) {
    return loadFailed ? (
      <Card aria-labelledby="ai-title">
        {heading}
        <Notice icon="cloud_off" tone="error">{t('aiConnections.errors.loadFailed')}</Notice>
      </Card>
    ) : <Loading title={t('aiConnections.loading')} />;
  }

  const connectionName = (id: number) => settings.connections.find(c => c.connection_id === id)?.name ?? '';
  const label = (model: AiModel) => `${connectionName(model.connection_id)} · ${model.model_id}`;
  const tested = settings.models.filter(model => model.tested);
  const errorAt = (at: string) => error?.at === at && (
    <div ref={reveal}><Notice role="alert" icon="error" tone="error">{t(`aiConnections.errors.${error.code}`)}</Notice></div>
  );

  /** A known code in the card's own words; anything else is the service's message, shown as it came. */
  const modelError = (error: string | null) =>
    (error && MODEL_ERRORS.includes(error) ? t(`aiConnections.modelErrors.${error}`) : error);

  const status = (model: AiModel) => {
    if (testing === model.model_ref) return <Outcome>{t('aiConnections.testingThinking')}</Outcome>;
    const result = results[model.model_ref];
    if (result && !result.ok) return <Outcome icon="error">{modelError(result.error)}</Outcome>;
    if (model.last_error) return <Outcome icon="error">{t('aiConnections.lastCallFailed', { error: modelError(model.last_error) })}</Outcome>;
    if (model.test_ms != null) {
      return <Outcome icon="check_circle">{t('aiConnections.testOk', { seconds: (model.test_ms / 1000).toFixed(1) })}{result?.sample ? ` · ${result.sample}` : ''}</Outcome>;
    }
    if (model.copied_from_env) return <Outcome>{t('aiConnections.copiedFromEnv')}</Outcome>;
    return <Outcome>{t('aiConnections.notTested')}</Outcome>;
  };

  /** "Can think: low · medium · high" or "Can't think", from what the model's Test found; "Not checked yet: press
   *  Test" for a profile saved before Test checked thinking (no `thinking`). Its job offers only off either way. */
  const canThink = (model: AiModel) => {
    if (model.profile?.thinking == null) return t('aiConnections.thinkingNotChecked');
    const levels = acceptedLevels(model);
    return levels.length
      ? t('aiConnections.canThink', { levels: levels.map(level => t(`aiConnections.levelShort.${level}`)).join(t('aiConnections.levelSeparator')) })
      : t('aiConnections.cantThink');
  };

  /** The job's choice with another main model. Its thinking level stays if the new model accepts it, else it becomes
   *  the nearest lower level that model accepts, else off. */
  const withMainModel = (job: AiJob, primary_ref: number): AiJobChoice => {
    const main = settings.models.find(model => model.model_ref === primary_ref);
    return { ...jobs[job], primary_ref, thinking: nearestLevel(main, jobs[job].thinking) };
  };

  /** A job's Thinking list (off, and the levels its main model accepts), the level that model really gets when it
   *  differs, its time at that level in Test, and a warning when that time is over what one call of the job may take. */
  const thinkingControls = (job: AiJob) => {
    const choice = jobs[job];
    const main = settings.models.find(model => model.model_ref === choice.primary_ref);
    const sent = sentLevel(main, choice.thinking);
    const ms = thinkingMs(main, choice.thinking);
    const notes: string[] = [];
    if (sent !== choice.thinking) notes.push(t('aiConnections.thinkingSent', { level: t(`aiConnections.levelNames.${sent}`) }));
    if (ms !== null) notes.push(t('aiConnections.thinkingTime', { seconds: (ms / 1000).toFixed(1) }));
    return (
      <>
        <Field label={t('aiConnections.thinking')}>
          {(control) => (
            <select {...control} className={INPUT} aria-label={`${t(`aiConnections.jobNames.${job}`)}: ${t('aiConnections.thinking')}`} value={choice.thinking}
              onChange={event => {
                setJobsSaved(false);
                setJobs({ ...jobs, [job]: { ...choice, thinking: event.target.value as AiThinkingLevel } });
              }}>
              {offeredLevels(main, choice.thinking).map(level => <option key={level} value={level}>{t(`aiConnections.levelNames.${level}`)}</option>)}
            </select>
          )}
        </Field>
        {notes.length > 0 && (
          <p className={`${TEXT} sm:col-span-3`}>{notes.map(note => <span key={note} className="block">{note}</span>)}</p>
        )}
        {tooSlow(job, main, choice.thinking) && (
          <Notice role="alert" icon="warning" tone="look" className="sm:col-span-3">{t('aiConnections.thinkingTooSlow')}</Notice>
        )}
      </>
    );
  };

  /** A known Check error code in the card's own words; anything else is the server's text, shown as it came. */
  const liveError = (code: string) => (LIVE_ERRORS.includes(code) ? t(`aiConnections.liveErrors.${code}`) : code);

  /** Spec E2: GPT-Live's OpenAI connection, model and voice, and its Check. Shown only with LIVE_VOICE_TEST=1. The
   *  form shows the saved setup until the person changes something; Check tries the saved setup, so a change waits
   *  for Save. The status line is always about the saved setup. */
  const liveSection = () => {
    const saved = settings.live ?? null;
    const choice = liveDraft ?? liveChoice(settings);
    const openai = settings.connections.filter(connection => connection.kind === 'openai');
    const liveStatus = () => {
      if (liveChecking) return <Outcome>{t('aiConnections.live.checking')}</Outcome>;
      if (!saved) return <Outcome>{t('aiConnections.live.notSaved')}</Outcome>;
      if (saved.last_error) return <Outcome icon="error">{t('aiConnections.live.checkFailed', { error: liveError(saved.last_error) })}</Outcome>;
      if (saved.tested_at && saved.test_ms != null) {
        return <Outcome icon="check_circle">{t('aiConnections.live.checkOk', { seconds: (saved.test_ms / 1000).toFixed(1) })}</Outcome>;
      }
      return <Outcome>{t('aiConnections.live.notChecked')}</Outcome>;
    };
    return (
      <div role="group" aria-labelledby="ai-live-title" className={BOX}>
        <h3 id="ai-live-title" className={PART}>{t('aiConnections.live.title')}</h3>
        <p className={TEXT}>{t('aiConnections.live.intro')}</p>
        {choice === null ? (
          <p className="font-body text-body-md text-on-surface">{t('aiConnections.live.noOpenAi')}</p>
        ) : (
          <form className="flex flex-col gap-gutter-sm" onSubmit={event => {
            event.preventDefault();
            void run('live', () => saveLive({ ...choice, model_id: choice.model_id.trim() }), () => setLiveDraft(null));
          }}>
            <div className={THREE}>
              <Field label={t('aiConnections.live.connection')}>
                {(control) => (
                  <select {...control} className={INPUT} value={choice.connection_id}
                    onChange={event => setLiveDraft({ ...choice, connection_id: Number(event.target.value) })}>
                    {openai.map(connection => <option key={connection.connection_id} value={connection.connection_id}>{connection.name}</option>)}
                  </select>
                )}
              </Field>
              <TextField label={t('aiConnections.live.model')} maxLength={100} value={choice.model_id}
                onChange={event => setLiveDraft({ ...choice, model_id: event.target.value })} />
              <Field label={t('aiConnections.live.voice')}>
                {(control) => (
                  <select {...control} className={INPUT} value={choice.voice}
                    onChange={event => setLiveDraft({ ...choice, voice: event.target.value })}>
                    {LIVE_VOICES.map(voice => <option key={voice} value={voice}>{voice}</option>)}
                  </select>
                )}
              </Field>
            </div>
            <div className={`${TEXT} [overflow-wrap:anywhere]`}>{liveStatus()}</div>
            {saved && liveUnsaved(choice, saved) && <p className={TEXT}>{t('aiConnections.live.unsaved')}</p>}
            <div className="flex flex-wrap gap-gutter-sm">
              <Button type="submit" disabled={busy || !choice.model_id.trim()}>{t('aiConnections.live.save')}</Button>
              <Button disabled={busy || liveUnsaved(choice, saved)} busy={liveChecking} onClick={() => void runLiveCheck()}>{t('aiConnections.live.check')}</Button>
            </div>
          </form>
        )}
        {!saved?.usable && <Notice icon="info" tone="look">{t('aiConnections.live.notReady')}</Notice>}
        {errorAt('live')}
      </div>
    );
  };

  const noticeFields = <Draft extends { company: string; region: string; retention: string }>(draft: Draft, set: (draft: Draft) => void) =>
    (['company', 'region', 'retention'] as const).map(name => (
      <TextField key={name} label={t(`aiConnections.${name}`)} value={draft[name]} onChange={event => set({ ...draft, [name]: event.target.value })} />
    ));
  /** The two buttons under each small form. */
  const formButtons = (yes: string, cancel: () => void) => (
    <div className="flex flex-wrap gap-gutter-sm">
      <Button look="strong" type="submit" disabled={busy}>{yes}</Button>
      <Button onClick={cancel}>{t('aiConnections.cancel')}</Button>
    </div>
  );

  return (
    <Card aria-labelledby="ai-title">
      {heading}

      {settings.weak_secret && <Notice role="alert" icon="warning" tone="look">{t('aiConnections.weakSecret')}</Notice>}
      {settings.no_key_in_use && <Notice role="alert" icon="warning" tone="look">{t('aiConnections.noKeyInUse')}</Notice>}
      {settings.seeded_at && <p className={TEXT}>{t('aiConnections.seeded', { date: new Date(settings.seeded_at).toLocaleDateString() })}</p>}

      <div className="flex flex-col gap-gutter-sm">
        <h3 className={PART}>{t('aiConnections.connections')}</h3>
        {settings.connections.map(connection => (
          <div key={connection.connection_id} role="group" aria-label={connection.name} className={BOX}>
            <div className="min-w-0 [overflow-wrap:anywhere]">
              <p className="font-body text-body-md text-on-surface">
                <span className="font-title text-title-md">{connection.name}</span> · {t(`aiConnections.kinds.${connection.kind}`)}
              </p>
              <p className={`flex items-start gap-gutter-xs ${TEXT}`}>
                <Icon name="lock" className="mt-[0.1875rem] text-title-md" />
                {!connection.key_readable ? t('aiConnections.keyUnreadable')
                  : connection.key_last4 ? t('aiConnections.keyShown', { last4: connection.key_last4 }) : t('aiConnections.noKey')}
              </p>
            </div>
            <div className={BUTTONS}>
              <Button look="small" disabled={busy} icon="key" onClick={() => setKeyDraft({ id: connection.connection_id, key: '' })}>{t('aiConnections.replaceKey')}</Button>
              <Button look="small" icon="delete" disabled={busy} aria-label={t('aiConnections.removeNamed', { name: connection.name })}
                onClick={async () => {
                  if (await ask(t('aiConnections.removeConfirm', { name: connection.name }), { yes: t('aiConnections.remove'), danger: true })) {
                    void run(`connection:${connection.connection_id}`, () => deleteConnection(connection.connection_id));
                  }
                }}>{t('aiConnections.remove')}</Button>
            </div>
            {keyDraft?.id === connection.connection_id && (
              <form className="flex flex-col gap-gutter-sm" onSubmit={event => {
                event.preventDefault();
                const key = keyDraft.key.trim();
                if (key) {
                  void run(`connection:${connection.connection_id}`, () => updateConnection(connection.connection_id, { api_key: key }),
                    () => setKeyDraft(null));
                }
              }}>
                <TextField type="password" autoComplete="off" label={t('aiConnections.apiKey')} value={keyDraft.key}
                  onChange={event => setKeyDraft({ id: connection.connection_id, key: event.target.value })} />
                {formButtons(t('aiConnections.save'), () => setKeyDraft(null))}
              </form>
            )}
            {errorAt(`connection:${connection.connection_id}`)}
          </div>
        ))}
        {connectionDraft ? (
          <form className={BOX} onSubmit={event => {
            event.preventDefault();
            const draft = connectionDraft;
            void run('newConnection', () => addConnection({ ...draft, base_url: draft.kind === 'openai_compatible' ? draft.base_url : undefined }),
              () => setConnectionDraft(null));
          }}>
            <Field label={t('aiConnections.kind')}>
              {(control) => (
                <select {...control} className={INPUT} value={connectionDraft.kind} onChange={event => {
                  const kind = event.target.value as AiKind;
                  const name = kind === 'openai_compatible' ? '' : t(`aiConnections.kinds.${kind}`);
                  setConnectionDraft({ ...connectionDraft, kind, name, service_name: name });
                }}>
                  {AI_KINDS.map(kind => <option key={kind} value={kind}>{t(`aiConnections.kinds.${kind}`)}</option>)}
                </select>
              )}
            </Field>
            <TextField label={t('aiConnections.name')} value={connectionDraft.name}
              onChange={event => setConnectionDraft({ ...connectionDraft, name: event.target.value })} />
            {connectionDraft.kind === 'openai_compatible' && (
              <TextField label={t('aiConnections.baseUrl')} inputMode="url" value={connectionDraft.base_url}
                onChange={event => setConnectionDraft({ ...connectionDraft, base_url: event.target.value })} />
            )}
            <TextField type="password" autoComplete="off" label={t('aiConnections.apiKey')} value={connectionDraft.api_key}
              onChange={event => setConnectionDraft({ ...connectionDraft, api_key: event.target.value })} />
            <TextField label={t('aiConnections.serviceName')} value={connectionDraft.service_name}
              onChange={event => setConnectionDraft({ ...connectionDraft, service_name: event.target.value })} />
            {formButtons(t('aiConnections.save'), () => setConnectionDraft(null))}
            {errorAt('newConnection')}
          </form>
        ) : (
          <Button icon="add_circle" disabled={busy} className="sm:self-start"
            onClick={() => {
              setError(null);
              setConnectionDraft({ kind: 'openai', name: t('aiConnections.kinds.openai'), base_url: '', api_key: '', service_name: t('aiConnections.kinds.openai') });
            }}>
            {t('aiConnections.addConnection')}
          </Button>
        )}
      </div>

      <div className="flex flex-col gap-gutter-sm">
        <h3 className={PART}>{t('aiConnections.models')}</h3>
        {settings.models.map(model => (
          <div key={model.model_ref} role="group" aria-label={label(model)} className={BOX}>
            <div className={`min-w-0 ${TEXT} [overflow-wrap:anywhere]`}>
              <p className="font-title text-title-md text-on-surface">{label(model)}</p>
              <div>{status(model)}</div>
              {model.profile && <p>{canThink(model)}</p>}
              <p>{[model.company, model.region, model.retention].map(value => value || '—').join(' · ')}</p>
            </div>
            <div className={BUTTONS}>
              <Button look="small" disabled={busy || testing !== null} busy={testing === model.model_ref} onClick={() => void runTest(model.model_ref)}>{t('aiConnections.test')}</Button>
              <Button look="small" disabled={busy}
                onClick={() => setNoticeDraft({ ref: model.model_ref, company: model.company, region: model.region, retention: model.retention })}>
                {t('aiConnections.editNotice')}
              </Button>
              <Button look="small" icon="delete" disabled={busy} aria-label={t('aiConnections.removeNamed', { name: model.model_id })}
                onClick={async () => {
                  if (await ask(t('aiConnections.removeModelConfirm', { name: label(model) }), { yes: t('aiConnections.remove'), danger: true })) {
                    void run(`model:${model.model_ref}`, () => deleteModel(model.model_ref));
                  }
                }}>{t('aiConnections.remove')}</Button>
            </div>
            {noticeDraft?.ref === model.model_ref && (
              <form className="flex flex-col gap-gutter-sm" onSubmit={event => {
                event.preventDefault();
                const { ref, ...details } = noticeDraft;
                void run(`model:${ref}`, () => updateModel(ref, details), () => setNoticeDraft(null));
              }}>
                {noticeFields(noticeDraft, setNoticeDraft)}
                {formButtons(t('aiConnections.save'), () => setNoticeDraft(null))}
              </form>
            )}
            {errorAt(`model:${model.model_ref}`)}
          </div>
        ))}
        {modelDraft ? (
          <form className={BOX} onSubmit={event => {
            event.preventDefault();
            const draft = modelDraft;
            void run('newModel', () => addModel(draft), () => setModelDraft(null));
          }}>
            <Field label={t('aiConnections.connection')}>
              {(control) => (
                <select {...control} className={INPUT} value={modelDraft.connection_id} onChange={event => {
                  setRemoteModels([]);
                  setModelDraft({ ...modelDraft, connection_id: Number(event.target.value) });
                }}>
                  {settings.connections.map(connection => <option key={connection.connection_id} value={connection.connection_id}>{connection.name}</option>)}
                </select>
              )}
            </Field>
            <TextField label={t('aiConnections.modelId')} list="ai-remote-models" value={modelDraft.model_id}
              onChange={event => setModelDraft({ ...modelDraft, model_id: event.target.value })} />
            <datalist id="ai-remote-models">{remoteModels.map(id => <option key={id} value={id} />)}</datalist>
            <Button disabled={busy} onClick={() => void loadRemoteModels(modelDraft.connection_id)}>{t('aiConnections.loadList')}</Button>
            {noticeFields(modelDraft, setModelDraft)}
            {formButtons(t('aiConnections.add'), () => setModelDraft(null))}
            {errorAt('newModel')}
          </form>
        ) : (
          <Button icon="add_circle" disabled={busy || !settings.connections.length} className="sm:self-start"
            onClick={() => {
              setError(null);
              setRemoteModels([]);
              setModelDraft({ connection_id: settings.connections[0].connection_id, model_id: '', company: '', region: '', retention: '' });
            }}>
            {t('aiConnections.addModel')}
          </Button>
        )}
      </div>

      <div className="flex flex-col gap-gutter-sm">
        <h3 className={PART}>{t('aiConnections.jobs')}</h3>
        <p className={TEXT}>{t('aiConnections.onlyTested')}</p>
        {AI_JOBS.map(job => (
          <div key={job} role="group" aria-label={t(`aiConnections.jobNames.${job}`)} className={BOX}>
            <p className="font-title text-title-md text-on-surface">{t(`aiConnections.jobNames.${job}`)}</p>
            <div className={THREE}>
              <Field label={t('aiConnections.main')}>
                {(control) => (
                  <select {...control} className={INPUT} aria-label={`${t(`aiConnections.jobNames.${job}`)}: ${t('aiConnections.main')}`} value={jobs[job].primary_ref}
                    onChange={event => {
                      setJobsSaved(false);
                      setJobs({ ...jobs, [job]: withMainModel(job, Number(event.target.value)) });
                    }}>
                    {tested.map(model => <option key={model.model_ref} value={model.model_ref}>{label(model)}</option>)}
                  </select>
                )}
              </Field>
              <Field label={t('aiConnections.backup')}>
                {(control) => (
                  <select {...control} className={INPUT} aria-label={`${t(`aiConnections.jobNames.${job}`)}: ${t('aiConnections.backup')}`} value={jobs[job].fallback_ref ?? ''}
                    onChange={event => {
                      setJobsSaved(false);
                      setJobs({ ...jobs, [job]: { ...jobs[job], fallback_ref: event.target.value ? Number(event.target.value) : null } });
                    }}>
                    <option value="">{t('aiConnections.noBackup')}</option>
                    {tested.map(model => <option key={model.model_ref} value={model.model_ref}>{label(model)}</option>)}
                  </select>
                )}
              </Field>
              {thinkingControls(job)}
            </div>
            {/* The saved setup, as the server judged it; `?.`: change answers are not shape-checked like the first load. */}
            {settings.jobs_usable?.[job] === false && (
              <Notice role="alert" icon="warning" tone="look">
                {t('aiConnections.jobUnusable')}
                {job !== 'reply' && <span className="mt-gutter-xs block">{t(`aiConnections.jobUnusableEffect.${job}`)}</span>}
              </Notice>
            )}
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-gutter-sm">
          <Button look="strong" disabled={busy}
            onClick={() => void run('jobs', () => saveJobs(jobs), () => setJobsSaved(true), true)}>{t('aiConnections.saveJobs')}</Button>
          <p role="status" className="font-label text-label-md text-primary">{jobsSaved ? t('aiConnections.jobsSaved') : ''}</p>
        </div>
        {errorAt('jobs')}
      </div>

      {/* `=== true`: change answers are not shape-checked like the first load, so a missing field hides the section. */}
      {settings.live_voice_test === true && liveSection()}
      {confirmWindow}
    </Card>
  );
}
