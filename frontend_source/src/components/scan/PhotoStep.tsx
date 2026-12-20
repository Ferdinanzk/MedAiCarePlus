import { useEffect, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { useSettled } from '../../hooks/useSettled';
import { canChooseFile, hasSecondCamera } from '../../lib/kebbi';
import Button from '../ui/Button';
import Card from '../ui/Card';
import Icon from '../ui/Icon';
import Notice from '../ui/Notice';

const TITLE = 'font-headline text-headline-md text-balance text-on-surface';
const HELP = 'font-body text-body-md text-pretty text-on-surface-variant';

/** The photo of the bag, whole, on its own white ground. */
export function BagPhoto({ src, className = '' }: { src: string; className?: string }) {
  const { t } = useTranslation();
  return <img src={src} alt={t('scan.capturedPhoto')} className={`w-full rounded-lg bg-surface-container-lowest object-contain ${className}`} />;
}

/** Step 1: a photo of the bag (camera or a picture already taken), looked at once more, then read. */
export default function PhotoStep({
  videoRef, stream, photo, parsing, error, retakeFirst, cameraError,
  onStart, onSwitch, onCapture, onCancel, onChoose, onRetake, onRead,
}: {
  videoRef: RefObject<HTMLVideoElement | null>; stream: MediaStream | null; photo: string | null; parsing: boolean;
  error: string;
  /** The photo itself was the problem: a new one comes first, not another reading of this one. */
  retakeFirst: boolean;
  cameraError: boolean;
  onStart: () => void; onSwitch: () => void; onCapture: () => void; onCancel: () => void;
  onChoose: (file: File) => void; onRetake: () => void; onRead: () => void;
}) {
  const { t } = useTranslation();
  const fileRef = useRef<HTMLInputElement>(null);
  // The stream whose first picture is there: before it, a capture would be empty.
  const [showing, setShowing] = useState<MediaStream | null>(null);
  const [light, setLight] = useState<MediaStream | null>(null);
  // "Yes, read it" comes up where "take the picture" was pressed, and "cancel" where "take it again" was: a second tap of the
  // same finger must not read a photo nobody has looked at, nor close the camera.
  const settled = useSettled(photo ? 'photo' : stream ? 'camera' : 'start');
  const track = stream?.getVideoTracks()[0];
  // TypeScript's list of what a camera can do has no light.
  const hasLight = (track?.getCapabilities?.() as { torch?: boolean } | undefined)?.torch === true;

  useEffect(() => {
    if (videoRef.current) videoRef.current.srcObject = stream;
  }, [stream, videoRef]);

  const switchLight = () => {
    const on = light !== stream;
    track?.applyConstraints({ advanced: [{ torch: on } as MediaTrackConstraintSet] })
      .then(() => setLight(on ? stream : null), () => undefined);
  };

  if (photo) {
    const retake = (main: boolean) => (
      <Button look={main ? 'filled' : 'outlined'} icon="photo_camera" asleep={!settled} onClick={onRetake} className="min-h-[56px] w-full">{t('scan.retake')}</Button>
    );
    const read = (main: boolean) => (
      <Button look={main ? 'filled' : 'outlined'} icon="refresh" onClick={onRead} className="min-h-[56px] w-full">{t('scan.readAgain')}</Button>
    );
    return (
      <Card soft raised edge={error ? 'error' : 'none'} className="text-center low:grid low:grid-cols-2 low:items-start low:gap-gutter-lg">
        <BagPhoto src={photo} className="max-h-[42vh] low:max-h-[58vh]" />
        <div className="flex min-w-0 flex-col gap-gutter-md">
          {parsing ? (
            <div role="status" className="flex flex-col items-center gap-gutter-sm py-gutter-sm">
              <Icon name="progress_activity" className="animate-spin text-headline-lg text-primary" />
              <p className={TITLE}>{t('scan.parsing')}</p>
              <p className={HELP}>{t('scan.parsingHelp')}</p>
            </div>
          ) : error ? (
            <>
              <div role="alert" className="flex flex-col items-center gap-gutter-sm py-gutter-sm">
                <Icon name="error" className="text-headline-lg text-error" />
                <p className={TITLE}>{t('scan.notReadTitle')}</p>
                <p className={HELP}>{error}</p>
              </div>
              {retakeFirst ? <>{retake(true)}{read(false)}</> : <>{read(true)}{retake(false)}</>}
              <Button look="link" to="/medications" end="chevron_right" className="self-center">{t('scan.typeInstead')}</Button>
            </>
          ) : (
            <>
              <p className={TITLE}>{t('scan.photoClear')}</p>
              <Button look="filled" icon="document_scanner" asleep={!settled} onClick={onRead} className="w-full">{t('scan.confirm')}</Button>
              {retake(false)}
            </>
          )}
        </div>
      </Card>
    );
  }

  if (stream) {
    return (
      // On Kebbi's low screen the picture stands left, in the shape of its camera: the corners show what is photographed
      <Card soft raised className="text-center low:grid low:grid-cols-[auto_minmax(0,1fr)] low:grid-rows-[auto_1fr] low:items-start low:gap-x-gutter-lg">
        <p className={`${TITLE} low:col-start-2`}>{t('scan.alignFrame')}</p>
        <div className="relative h-[46vh] min-h-64 overflow-hidden rounded-lg bg-on-surface low:col-start-1 low:row-span-2 low:row-start-1 low:aspect-[4/3] low:h-[58vh] low:min-h-0">
          <video ref={videoRef} autoPlay playsInline muted onLoadedData={() => setShowing(stream)} className="h-full w-full object-cover" />
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true" fill="none" stroke="#fff" strokeWidth="4"
            className="pointer-events-none absolute inset-5 h-[calc(100%-2.5rem)] w-[calc(100%-2.5rem)]">
            <path vectorEffect="non-scaling-stroke" d="M0 12V0h14M86 0h14v12M100 88v12H86M14 100H0V88" />
          </svg>
        </div>
        <div className="flex min-w-0 flex-col gap-gutter-md low:col-start-2">
          <Button look="filled" icon="photo_camera" onClick={onCapture} disabled={showing !== stream} className="w-full">{t('scan.capture')}</Button>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(5.5rem,1fr))] gap-gutter-sm">
            {hasLight && (
              <Button look="small" icon={light === stream ? 'flashlight_off' : 'flashlight_on'} onClick={switchLight} aria-pressed={light === stream}>
                {t(light === stream ? 'scan.lightOff' : 'scan.light')}
              </Button>
            )}
            {hasSecondCamera() && <Button look="small" icon="cameraswitch" onClick={onSwitch}>{t('scan.switchCamera')}</Button>}
            <Button look="small" icon="close" asleep={!settled} onClick={onCancel}>{t('scan.cancelCamera')}</Button>
          </div>
        </div>
      </Card>
    );
  }

  return (
    <Card soft raised className="text-center">
      <div className="flex min-h-56 flex-col items-center justify-center gap-gutter-sm rounded-lg border-2 border-dashed border-primary/60 bg-surface-container-lowest p-gutter-md low:min-h-0">
        <Icon name="document_scanner" className="text-display-lg-mobile text-primary" />
        <p className="font-body text-body-lg text-balance text-on-surface">{t('scan.goodPhoto')}</p>
      </div>
      {cameraError && <Notice role="alert" icon="error" tone="error" className="text-left">{t(canChooseFile() ? 'scan.cameraUnavailable' : 'scan.cameraUnavailableKebbi')}</Notice>}
      {error && <Notice role="alert" icon="error" tone="error" className="text-left">{error}</Notice>}
      <Button look="filled" icon="photo_camera" onClick={onStart} className="w-full">{t('scan.openCamera')}</Button>
      {canChooseFile() && (
        <>
          <input ref={fileRef} type="file" accept="image/*" className="hidden" aria-label={t('scan.choosePhoto')}
            onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ''; if (file) onChoose(file); }} />
          <Button icon="image" onClick={() => fileRef.current?.click()} className="min-h-[56px] w-full">{t('scan.choosePhoto')}</Button>
        </>
      )}
    </Card>
  );
}
