import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { startCheckin, type ReachyStatus } from '../lib/reachy-api';
import Button from './ui/Button';
import Icon from './ui/Icon';
import Notice from './ui/Notice';
import Xiaoci from './ui/Xiaoci';

/** 小慈: one large button that asks it to come and talk. On the first page its words are its state as the server knows it
 *  (`robot`, null: not known), never more; in the menu (`small`) there are none. */
export default function TalkCard({ robot = null, greeting = '', small = false }: { robot?: ReachyStatus | null; greeting?: string; small?: boolean }) {
  const { t } = useTranslation();
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; fine: boolean; settings?: boolean } | null>(null);

  const talk = async () => {
    setBusy(true);
    setNotice(null);
    try {
      await startCheckin();
      setNotice({ text: t('conversations.checkinQueued'), fine: true });
    } catch (cause) {
      const code = cause instanceof Error ? cause.message : '';
      setNotice(code === 'checkin_consent_required' ? { text: t('conversations.enableCheckins'), fine: false, settings: true }
        : code === 'robot_not_paired' ? { text: t('conversations.notPaired'), fine: false, settings: true }
          : { text: t('home.talkFailed'), fine: false });
    } finally {
      setBusy(false);
    }
  };

  const line = robot?.paired === false ? t('home.robot.none') : robot && !robot.online ? t('home.robot.offlineHelp')
    : robot?.chat_id ? t('home.robot.talking') : t('home.robot.invite', { greeting });

  return (
    <section aria-label={t('home.robot.title')} className="flex flex-col gap-gutter-sm">
      <button type="button" onClick={() => void talk()} disabled={busy} aria-describedby={small ? undefined : id}
        className={`flex w-full items-center border border-outline-variant/60 bg-surface-container-low text-left transition duration-100 hover:bg-surface-container active:scale-[0.99] ${
          small ? 'gap-gutter-sm rounded-lg p-gutter-sm' : 'flex-wrap gap-gutter-md rounded-xl p-gutter-md shadow-sm'}`}>
        <Xiaoci size={small ? 'sm' : 'md'} />
        {/* With very large text the words stand under the picture, at full width */}
        <span className={`flex min-w-0 flex-col gap-gutter-xs ${small ? 'flex-1' : 'flex-[1_1_9rem]'}`}>
          <span className={`text-on-surface ${small ? 'font-label text-label-md' : 'font-title text-title-md'}`}>{t('menu.talk')}</span>
          {!small && <span id={id} className="font-body text-body-md text-on-surface-variant" aria-hidden="true">{line}</span>}
        </span>
        <span className={`text-title-lg ${small ? 'text-tertiary' : 'flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-tertiary text-on-tertiary shadow-sm'}`}>
          <Icon name={busy ? 'progress_activity' : 'mic_fill'} className={busy ? 'animate-spin' : ''} />
        </span>
      </button>
      {notice && (
        <Notice role="status" icon={notice.fine ? 'check_circle' : 'info'} tone={notice.fine ? 'fine' : 'look'}
          action={notice.settings && <Button look="link" to="/settings/robot" end="chevron_right">{t('family.goToSettings')}</Button>}>
          {notice.text}
        </Notice>
      )}
    </section>
  );
}
