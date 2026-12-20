import { useTranslation } from 'react-i18next';
import FaceAgainBanner from '../components/FaceAgainBanner';
import LineDraftPopup from '../components/LineDraftPopup';
import LinePausedBanner from '../components/LinePausedBanner';
import MainMenu from '../components/MainMenu';
import NextMedicine from '../components/NextMedicine';
import TalkCard from '../components/TalkCard';
import TodayStrip from '../components/TodayStrip';
import Badge from '../components/ui/Badge';
import { PageTitle } from '../components/ui/Heading';
import { getFaceSession } from '../lib/face-auth';
import { useNow } from '../hooks/useNow';
import { useOverdoseProtection } from '../hooks/useOverdoseProtection';
import { useRobot } from '../hooks/useRobot';
import { useTodayDoses } from '../hooks/useTodayDoses';

/** The first page, made for a person of 65 to 75 on their own phone: the next medicine, 小慈, the day, every other page.
 *  On a wide screen the medicine and the day stand on the left, 小慈 and the pages on the right. */
export default function Dashboard() {
  const { t } = useTranslation();
  const now = useNow();
  const protection = useOverdoseProtection();
  const today = useTodayDoses();
  const robot = useRobot();
  const hour = new Date(now).getHours();
  const greeting = t(hour < 12 ? 'dashboard.goodMorning' : hour < 18 ? 'dashboard.goodAfternoon' : 'dashboard.goodEvening');
  const name = getFaceSession()?.name;
  return (
    <div className="mx-auto max-w-xl lg:max-w-none">
      <LineDraftPopup />
      <div className="flex flex-col gap-gutter-sm pb-section">
        <PageTitle badge={robot?.paired && (robot.online
          ? <Badge tone="fine" dot>{t('home.robot.online')}</Badge>
          : <Badge tone="quiet" icon="cloud_off">{t('home.robot.offline')}</Badge>)}>
          {name ? t('home.greeting', { greeting, name }) : greeting}
        </PageTitle>
        <LinePausedBanner full />
      </div>
      <div className="grid grid-cols-1 items-start gap-section lg:grid-cols-12 lg:grid-rows-[auto_auto_1fr] lg:gap-x-gutter-lg">
        {/* The photos of the face come after the medicine: asked for in full, they would push its button off a phone */}
        <div className="flex min-w-0 flex-col gap-section lg:col-span-7 lg:row-span-2">
          <NextMedicine today={today} now={now} protection={protection} />
          <FaceAgainBanner full />
        </div>
        <div className="min-w-0 lg:col-span-5"><TalkCard robot={robot} greeting={greeting} /></div>
        <div className="min-w-0 empty:hidden lg:col-span-7 lg:col-start-1 lg:row-start-3"><TodayStrip today={today} now={now} protection={protection} /></div>
        <div className="min-w-0 lg:col-span-5 lg:col-start-8 lg:row-span-2 lg:row-start-2"><MainMenu /></div>
      </div>
    </div>
  );
}
