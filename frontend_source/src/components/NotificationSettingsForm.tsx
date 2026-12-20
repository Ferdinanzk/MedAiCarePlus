import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { forgetRefusals } from '../lib/doses';
import { rememberOverdoseProtection } from '../lib/notify-api';
import Button from './ui/Button';
import Card from './ui/Card';
import { Field, TextField } from './ui/Field';
import FormEnd from './ui/FormEnd';
import Notice from './ui/Notice';
import { Failed, Loading } from './ui/States';
import SwitchRow, { Switches } from './ui/SwitchRow';
import { INPUT } from './ui/input';
import { useConfirm } from './ui/useConfirm';

/** As the server's reminder_settings.REMIND_BEFORE_OFF: no reminder before a dose (0 is at its time). */
const REMIND_BEFORE_OFF = -1;

interface TimingStatus {
  state: 'using' | 'pending' | 'unconfirmed';
  applied_at: string | null;
}

const TIMING_FIELDS = [
  { key: 'medicine_search_seconds', min: 10, max: 300 },
  { key: 'medicine_retry_seconds', min: 5, max: 600 },
  { key: 'chat_rest_seconds', min: 30, max: 3600 },
] as const;

interface NotificationSettings {
  medicine_search_seconds: number;
  medicine_retry_seconds: number;
  chat_rest_seconds: number;
  remind_before_minutes: number;
  remind_after_minutes: number;
  remind_after_retries: number;
  notify_family_on_missed: boolean;
  notify_family_on_bad_mood: boolean;
  notify_family_on_taken: boolean;
  /** Refuse doses too early, too close together, past the daily maximum or missed (server default: on). */
  overdose_protection: boolean;
}

function getAuthHeaders(): Record<string, string> {
  return getFaceAuthHeaders();
}

/** The patient's reminders and family alerts, or 小慈's waiting times: two parts of the same saved settings. */
export default function NotificationSettingsForm({ part }: { part: 'reminders' | 'robot' }) {
  const { t } = useTranslation();
  const { ask, confirmWindow } = useConfirm();
  const [settings, setSettings] = useState<NotificationSettings>({
    medicine_search_seconds: 30,
    medicine_retry_seconds: 10,
    chat_rest_seconds: 600,
    remind_before_minutes: 5,
    remind_after_minutes: 10,
    remind_after_retries: 3,
    notify_family_on_missed: true,
    notify_family_on_bad_mood: true,
    notify_family_on_taken: true,
    overdose_protection: true,
  });
  // What the server has: the protection switch saves at once with these, not with unsaved edits in the form below.
  const [saved, setSaved] = useState<NotificationSettings | null>(null);
  const [protectionBusy, setProtectionBusy] = useState(false);
  const [protectionError, setProtectionError] = useState('');

  const [timingStatus, setTimingStatus] = useState<TimingStatus>({ state: 'unconfirmed', applied_at: null });
  const [timingPoll, setTimingPoll] = useState(0);
  // 30 Nov 2026: a save alone did not change the installed robot. Wait for its next heartbeat acknowledgement.
  useEffect(() => {
    if (!timingPoll) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    let attempts = 0;
    const poll = async () => {
      attempts += 1;
      let confirmed = false;
      try {
        const res = await fetch('/api/notify/settings', { headers: getAuthHeaders() });
        if (res.ok) {
          const body = await res.json();
          if (!cancelled && body.timing_status) {
            setTimingStatus(body.timing_status);
            confirmed = body.timing_status.state === 'using';
          }
        }
      } catch { /* A failed status read cannot confirm delivery. */ }
      if (cancelled) return;
      if (!confirmed && attempts < 9) timer = setTimeout(poll, 5000);
      else if (!confirmed) setTimingStatus({ state: 'unconfirmed', applied_at: null });
    };
    void poll();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [timingPoll]);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  // Split UI states for enabling/disabling reminders
  const [remindAfterEnabled, setRemindAfterEnabled] = useState(true);

  useEffect(() => {
    fetchSettings();
  }, []);

  const fetchSettings = async () => {
    setLoading(true);
    const headers = getAuthHeaders();
    try {
      const res = await fetch('/api/notify/settings', { headers });
      if (res.ok) {
        const body = await res.json();
        // An older server does not send the switch; it is on by default.
        const data: NotificationSettings = {
          medicine_search_seconds: 30, medicine_retry_seconds: 10, chat_rest_seconds: 600,
          ...body, overdose_protection: body.overdose_protection !== false,
        };
        setTimingStatus(body.timing_status ?? { state: 'unconfirmed', applied_at: null });
        setSettings(data);
        setSaved(data);
        rememberOverdoseProtection(data.overdose_protection);
        setRemindAfterEnabled(data.remind_after_retries > 0);
      }
    } catch {
      setMessage({ type: 'error', text: t('settings.fetchFailed') });
    }
    setLoading(false);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMessage(null);

    const payload: NotificationSettings = {
      ...settings,
      remind_after_retries: remindAfterEnabled ? settings.remind_after_retries : 0,
    };

    const headers = getAuthHeaders();
    try {
      const res = await fetch('/api/notify/settings', {
        method: 'POST',
        headers: { ...headers, 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        setSaved(payload);
        setTimingStatus({ state: 'pending', applied_at: null });
        setTimingPoll((current) => current + 1);
        setMessage({ type: 'success', text: t('settings.savedSuccess') });
      } else {
        setMessage({ type: 'error', text: t('settings.saveFailed') });
      }
    } catch {
      setMessage({ type: 'error', text: t('settings.networkError') });
    }
    setSaving(false);
  };

  // Saved at once, like the robot's switches. Turning it off is confirmed first: the server tells family on LINE.
  const toggleProtection = async (value: boolean) => {
    if (!saved || (!value && !await ask(t('overdose.offConfirm'), { yes: t('settings.turnOff'), no: t('settings.keepOn') }))) return;
    setProtectionBusy(true);
    setProtectionError('');
    try {
      const next = { ...saved, overdose_protection: value };
      const res = await fetch('/api/notify/settings', {
        method: 'POST',
        headers: { ...getAuthHeaders(), 'Content-Type': 'application/json' },
        body: JSON.stringify(next),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setSaved(next);
      setSettings((current) => ({ ...current, overdose_protection: value }));
      rememberOverdoseProtection(value);
      forgetRefusals();
    } catch {
      setProtectionError(t('overdose.saveFailed'));
    }
    setProtectionBusy(false);
  };

  if (loading) return <Loading title={t('settings.loading')} />;
  // Without the saved settings there is nothing to show: the first values here are not the person's own, and saving them
  // would write over the real ones.
  if (!saved) return <Failed title={t('settings.fetchFailed')} onRetry={() => void fetchSettings()} />;

  const saveArea = (
    <>
      {message && (
        <Notice role={message.type === 'success' ? 'status' : 'alert'} icon={message.type === 'success' ? 'check_circle' : 'error'}
          tone={message.type === 'success' ? 'fine' : 'error'}>
          {message.text}
        </Notice>
      )}
      <Button look="filled" type="submit" disabled={protectionBusy} busy={saving} className="w-full">{t('settings.timingsSave')}</Button>
    </>
  );

  if (part === 'robot') {
    return (
      <form onSubmit={handleSave} className="flex flex-col gap-gutter-md px-gutter-sm">
        <p className="font-body text-body-md text-on-surface-variant">{t('settings.timingsHelp')}</p>
        {TIMING_FIELDS.map(({ key, min, max }) => (
          <TextField key={key} type="number" required min={min} max={max} step={1}
            label={t(`settings.${key}`)} help={t('settings.timingRange', { min, max })}
            value={Number.isNaN(settings[key]) ? '' : settings[key]}
            onChange={(e) => setSettings({ ...settings, [key]: e.target.valueAsNumber })} />
        ))}
        <p role="status" aria-live="polite" className="font-body text-body-md text-on-surface">
          {TIMING_FIELDS.some(({ key }) => settings[key] !== saved[key])
            ? t('settings.timingsUnsaved')
            : timingStatus.state === 'using' && timingStatus.applied_at
              ? t('settings.timingsUsing', { time: new Date(timingStatus.applied_at).toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' }) })
              : t(timingStatus.state === 'pending' ? 'settings.timingsPending' : 'settings.timingsUnconfirmed')}
        </p>
        {saveArea}
      </form>
    );
  }

  /** A choice from a list that belongs to the switch above it. */
  const choice = (label: string, value: number, onChange: (value: number) => void, options: [number, string][]) => (
    <Field label={label}>
      {(control) => (
        <select {...control} value={value} className={INPUT} onChange={(e) => onChange(parseInt(e.target.value))}>
          {options.map(([count, words]) => <option key={count} value={count}>{words}</option>)}
        </select>
      )}
    </Field>
  );

  return (
    <div className="flex flex-col gap-gutter-md">
      <Card as="div">
        <Switches>
          <SwitchRow title={t('overdose.title')} help={t('overdose.help')} checked={settings.overdose_protection}
            disabled={protectionBusy || saving} onChange={(value) => void toggleProtection(value)} />
        </Switches>
        {!settings.overdose_protection && <Notice role="alert" icon="warning" tone="look">{t('overdose.offWarning')}</Notice>}
        {protectionError && <Notice role="alert" icon="error" tone="error">{protectionError}</Notice>}
      </Card>

      <form onSubmit={handleSave} className="flex flex-col gap-gutter-md">
        <Card as="div">
          <Switches>
            <SwitchRow title={t('settings.beforeIntakeTitle')} help={t('settings.beforeIntakeDesc')}
              checked={settings.remind_before_minutes !== REMIND_BEFORE_OFF}
              onChange={(value) => setSettings({ ...settings, remind_before_minutes: value ? 5 : REMIND_BEFORE_OFF })} />
          </Switches>
          {settings.remind_before_minutes !== REMIND_BEFORE_OFF && (
            <div>
              {choice(t('settings.remindMe'), settings.remind_before_minutes, (value) => setSettings({ ...settings, remind_before_minutes: value }),
                [[0, t('settings.atTheTime')], ...[5, 10, 15, 30].map((count): [number, string] => [count, t('settings.minutesBefore', { count })])])}
            </div>
          )}
        </Card>

        <Card as="div">
          <Switches>
            <SwitchRow title={t('settings.missedIntakeTitle')} help={t('settings.missedIntakeDesc')}
              checked={remindAfterEnabled} onChange={setRemindAfterEnabled} />
          </Switches>
          {remindAfterEnabled && (
            <div className="grid grid-cols-1 gap-gutter-md sm:grid-cols-2">
              {choice(t('settings.interval'), settings.remind_after_minutes, (value) => setSettings({ ...settings, remind_after_minutes: value }),
                [10, 15, 20, 30].map((count) => [count, t('settings.everyMinutes', { count })]))}
              {choice(t('settings.repeatCount'), settings.remind_after_retries, (value) => setSettings({ ...settings, remind_after_retries: value }),
                [1, 2, 3, 5].map((count) => [count, t('settings.time', { count })]))}
            </div>
          )}
        </Card>

        <Card aria-labelledby="family-alerts-title">
          <div className="flex flex-col gap-gutter-xs">
            <h2 id="family-alerts-title" className="font-title text-title-lg text-on-surface">{t('settings.familyAlertTitle')}</h2>
            <p className="font-body text-body-md text-on-surface-variant">{t('settings.familyAlertDesc')}</p>
          </div>
          <Switches>
            <SwitchRow title={t('settings.alertOnMissed')} help={t('settings.alertOnMissedDesc')} checked={settings.notify_family_on_missed}
              onChange={(value) => setSettings({ ...settings, notify_family_on_missed: value })} />
            <SwitchRow title={t('settings.alertOnBadMood')} help={t('settings.alertOnBadMoodDesc')} checked={settings.notify_family_on_bad_mood}
              onChange={(value) => setSettings({ ...settings, notify_family_on_bad_mood: value })} />
            <SwitchRow title={t('settings.alertOnTaken')} help={t('settings.alertOnTakenDesc')} checked={settings.notify_family_on_taken}
              onChange={(value) => setSettings({ ...settings, notify_family_on_taken: value })} />
          </Switches>
        </Card>
        <FormEnd page show={!!message}>{saveArea}</FormEnd>
      </form>
      {confirmWindow}
    </div>
  );
}
