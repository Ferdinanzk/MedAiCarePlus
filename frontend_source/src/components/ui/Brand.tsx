import { useTranslation } from 'react-i18next';
import Icon from './Icon';

/** The app's name with its sign: at the top of the menu, or in the top bar of the pages one starts from. `small`: the sign
 *  alone, on top of the rail. */
export default function Brand({ small = false }: { small?: boolean }) {
  const { t } = useTranslation();
  return (
    <div className="flex min-w-0 items-center gap-gutter-sm">
      <span className={`flex shrink-0 items-center justify-center bg-primary text-on-primary ${small ? 'h-[40px] w-[40px] text-[20px]' : 'h-10 w-10 text-title-lg'}`}>
        <Icon name="health_and_safety_fill" />
      </span>
      {!small && (
        <span className="flex min-w-0 flex-col">
          <span className="font-title text-title-md leading-tight text-on-surface [overflow-wrap:anywhere]">MedAiCarePlus</span>
          <span className="font-label text-label-sm text-on-surface-variant">{t('nav.tagline')}</span>
        </span>
      )}
    </div>
  );
}
