import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import Badge from '../ui/Badge';
import Card from '../ui/Card';
import Icon from '../ui/Icon';

/** The camera's picture (`children`, the page's <video>) with what is known said on it: that it is on, the time, where to
 *  look while the face is not recognised, and what is seen. It recognises a face and a hand near the mouth, never a
 *  medicine: no words here may say more. */
export default function CameraFrame({ ready, clock, place, seen, className = '', children }: {
  /** The camera's picture has come. */
  ready: boolean;
  clock: string;
  /** The face is not recognised yet: the frame that shows where to be. */
  place: boolean;
  seen: string;
  className?: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <Card raised className={`p-gutter-md ${className}`}>
      <div className="relative aspect-[4/3] w-full overflow-hidden rounded-lg bg-on-surface">
        {children}
        <div className="absolute inset-0 flex flex-col items-center justify-between gap-gutter-sm p-[min(1rem,4vw)]">
          <div className="flex w-full flex-wrap items-center justify-between gap-gutter-xs">
            <Badge tone="info" icon="videocam_fill">{t(ready ? 'intakePage.watching' : 'intakePage.startingCamera')}</Badge>
            <Badge tone="quiet"><span className="tabular-nums">{clock}</span></Badge>
          </div>
          {ready && place && (
            <div className="flex min-h-0 w-[min(14rem,75%)] flex-1 flex-col items-center justify-center gap-gutter-xs overflow-hidden rounded-lg border-2 border-dashed border-on-primary/90 bg-on-surface/60 px-gutter-sm text-center text-on-primary">
              <Icon name="face" className="text-headline-lg" />
              <span className="font-body text-[min(1rem,4.5vw)] leading-normal text-balance">{t('intakePage.place')}</span>
            </div>
          )}
          {!ready && <Icon name="progress_activity" className="animate-spin text-headline-lg text-on-primary" />}
          <div aria-live="polite" className="max-w-full">{ready && <Badge tone="fine">{seen}</Badge>}</div>
        </div>
      </div>
    </Card>
  );
}
