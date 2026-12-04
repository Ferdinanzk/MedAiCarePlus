import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2, ShieldCheck } from 'lucide-react';
import { getLiveHold, isLiveHold, setLiveHold } from '../lib/live-admin-api';

export default function LiveHoldAdminCard() {
  const { t } = useTranslation();
  const [hold, setHold] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    getLiveHold().then(value => { if (alive && isLiveHold(value)) setHold(value.hold); }, () => { /* non-admin */ });
    return () => { alive = false; };
  }, []);

  if (hold === null) return null;
  const change = async () => {
    setBusy(true);
    setFailed(false);
    try {
      const next = await setLiveHold(!hold);
      if (!isLiveHold(next)) throw new Error('bad_body');
      setHold(next.hold);
    } catch { setFailed(true); } finally { setBusy(false); }
  };

  return (
    <section className="bg-white rounded-2xl border border-gray-100 p-5 shadow-sm space-y-4" aria-labelledby="live-hold-title">
      <div className="flex items-start gap-3">
        <ShieldCheck aria-hidden="true" className="mt-0.5 w-5 h-5 shrink-0 text-[#0057B8]" />
        <div>
          <h2 id="live-hold-title" className="text-lg font-semibold text-gray-900">{t('liveHold.title')}</h2>
          <p id="live-hold-help" className="text-sm text-gray-600 mt-1">{t('liveHold.help')}</p>
        </div>
      </div>
      <label className="flex items-center justify-between gap-4 cursor-pointer">
        <span className="text-sm font-medium text-gray-900">{t('liveHold.label')}</span>
        <input type="checkbox" className="w-5 h-5 accent-[#0057B8]" checked={hold} disabled={busy}
          aria-describedby="live-hold-help" onChange={() => void change()} />
      </label>
      {busy && <Loader2 aria-hidden="true" className="w-4 h-4 animate-spin" />}
      {failed && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{t('liveHold.failed')}</p>}
    </section>
  );
}
