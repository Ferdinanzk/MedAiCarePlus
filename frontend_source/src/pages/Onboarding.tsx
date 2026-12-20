import { useState, useRef, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { aiApi } from '../lib/ai-api';
import { getFaceAuthHeaders, getFaceSession, faceLogout } from '../lib/face-auth';
import { LINE_BOT_QR } from '../lib/line-bot';
import { putOffFaceAgain } from '../lib/face-again';
import Button from '../components/ui/Button';
import Card, { Panel } from '../components/ui/Card';
import Disc from '../components/ui/Disc';
import { TextField } from '../components/ui/Field';
import { PageTitle } from '../components/ui/Heading';
import Icon from '../components/ui/Icon';
import Notice from '../components/ui/Notice';
import { Steps } from '../components/ui/Steps';
import { useConfirm } from '../components/ui/useConfirm';

type Step = 1 | 2 | 3;

/**
 * Crop the center...
 * Matches the reference photo_capture.py 3:2 logic but portrait-orientated
 * for web camera (taller than wide).
 */
function cropPortraitCenter(srcCanvas: HTMLCanvasElement): HTMLCanvasElement {
  const srcW = srcCanvas.width;
  const srcH = srcCanvas.height;
  // Portrait ratio: width : height = 2 : 3
  // So for given width, height = width * 3 / 2
  // We want the largest 2:3 rectangle centered in the frame
  let cropW: number;
  let cropH: number;
  if (srcW / srcH <= 2 / 3) {
    // Frame is taller/narrower than 2:3 → width limited
    cropW = srcW;
    cropH = (cropW * 3) / 2;
  } else {
    // Frame is wider/shorter than 2:3 → height limited
    cropH = srcH;
    cropW = (cropH * 2) / 3;
  }
  cropW = Math.round(cropW);
  cropH = Math.round(cropH);
  const x = Math.round((srcW - cropW) / 2);
  const y = Math.round((srcH - cropH) / 2);
  const dstCanvas = document.createElement('canvas');
  dstCanvas.width = cropW;
  dstCanvas.height = cropH;
  const dstCtx = dstCanvas.getContext('2d');
  if (!dstCtx) return srcCanvas; // fallback
  dstCtx.drawImage(srcCanvas, x, y, cropW, cropH, 0, 0, cropW, cropH);
  return dstCanvas;
}

function getSavedStep(): Step {
  if (localStorage.getItem('onboarding_complete')) return 3;
  if (localStorage.getItem('onboarding_face_done')) return 2;
  return 1;
}

function setStorage(key: string, value: string) {
  localStorage.setItem(key, value);
  window.dispatchEvent(new StorageEvent('storage', { key }));
}

const STAGE_ORDER = ['front', 'left', 'right'] as const;
type PoseDir = 'front' | 'left' | 'right';
/** The direction the server answers for each of the person's own turns: it names them as the camera sees them
 *  (get_face_direction: 'left' is a nose towards the picture's left), which is the person's other side. */
const CAMERA_SEES: Record<PoseDir, PoseDir> = { front: 'front', left: 'right', right: 'left' };
const POSE_TEXT = { front: 'register.lookStraightAhead', left: 'register.turnLeft', right: 'register.turnRight' } as const;

const HEADING = 'font-headline text-headline-md text-balance text-on-surface';
const LINE = 'font-body text-body-lg text-pretty text-on-surface-variant';

/** One of the three photos: taken (the photo itself, as a mirror shows it), the next one, or still to come. */
function PhotoSlot({ photo, next, children }: { photo?: string; next: boolean; children: string }) {
  return (
    <li className={`flex min-w-0 flex-col items-center gap-gutter-xs rounded-lg border-2 px-gutter-xs py-gutter-md text-center font-label text-label-md ${
      photo ? 'border-primary bg-surface-container-lowest text-on-surface'
        : next ? 'border-dashed border-tertiary bg-tertiary-container/40 text-tertiary'
          : 'border-dashed border-outline-variant bg-surface-container-lowest text-on-surface-variant'}`}>
      {photo ? <img src={photo} alt="" className="h-16 w-16 rounded-md object-cover [transform:scaleX(-1)]" />
        : <Icon name="photo_camera" className="text-headline-md" />}
      <span className="inline-flex max-w-full flex-wrap items-center justify-center gap-gutter-xs [overflow-wrap:anywhere]">
        {photo && <Icon name="check_circle_fill" className="text-title-md text-primary" />}{children}
      </span>
    </li>
  );
}

/** The end of a task, large: what is done, and the way on. */
function Finished({ title, body }: { title: string; body: string }) {
  const { t } = useTranslation();
  return (
    <Card raised role="status" className="mx-auto w-full max-w-xl items-center text-center">
      <Disc icon="verified_fill" tone="full" size="lg" />
      <h2 className="font-headline text-headline-lg text-balance text-on-surface">{title}</h2>
      <p className={LINE}>{body}</p>
      <Button look="filled" className="w-full" onClick={() => { window.location.href = '/dashboard'; }}>{t('setup.goHome')}</Button>
    </Card>
  );
}

export default function Onboarding() {
  const { t } = useTranslation();
  const { ask, confirmWindow } = useConfirm();
  /** The server's refusal (save_enrollment, in English, photos counted from 0) in the person's own language. */
  const enrollError = (text = ''): string => {
    const reason = /^No face/.test(text) ? 'noFace' : /^Two faces/.test(text) ? 'twoFaces'
      : /^Face too small/.test(text) ? 'tooSmall' : /unavailable/i.test(text) ? 'unavailable' : 'enrollFailed';
    return t(`setup.${reason}`, { photo: t(`register.${STAGE_ORDER[Number(text.match(/photo (\d)/)?.[1] ?? 0)] ?? 'front'}`) });
  };
  const videoRef = useRef<HTMLVideoElement>(null);
  const sampleCanvasRef = useRef<HTMLCanvasElement>(null);
  // Only the face, for an account that has finished setup before (FaceAgainBanner): registered again, or at last
  const [faceOnly] = useState(() => {
    const ask = new URLSearchParams(window.location.search).get('face');
    return ask === 'again' || ask === 'first' ? ask : null;
  });
  const [faceSaved, setFaceSaved] = useState(false);
  const [step, setStep] = useState<Step>(() => (faceOnly ? 1 : getSavedStep()));
  const [loading, setLoading] = useState(false);
  const [hasContacts, setHasContacts] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);

  // Step 1: Face enrollment with pose detection
  const [poseStageIdx, setPoseStageIdx] = useState(0);       // 0=front, 1=left, 2=right
  const [capturedPhotos, setCapturedPhotos] = useState<string[]>([]);
  const [cameraOn, setCameraOn] = useState(false);
  const [poseResult, setPoseResult] = useState<{ detected: boolean; direction: string; stub: boolean; face_size_ratio?: number } | null>(null);
  const [proximity, setProximity] = useState<'too_close' | 'too_far' | 'good' | null>(null);
  const [countdown, setCountdown] = useState<number | null>(null);  // 3,2,1 or null
  const [enrolling, setEnrolling] = useState(false);
  const [faceError, setFaceError] = useState('');
  const viewRef = useRef<HTMLDivElement>(null);
  // The server refused the photos (409, nothing saved): this face is already another account's
  // ('face_already_registered'), or it is in the face gallery with no account behind it
  // ('face_registered_without_account': face login cannot sign it in either).
  const [faceTaken, setFaceTaken] = useState<'' | 'face_already_registered' | 'face_registered_without_account'>('');
  const stagePhotosRef = useRef<string[]>([]);
  const captureInFlightRef = useRef(false);
  const holdStartRef = useRef<number | null>(null);
  const poseIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const prevFrameRef = useRef<ImageData | null>(null);
  const poseStageIdxRef = useRef(0);

  // Keep ref in sync with state to avoid stale closure in interval
  useEffect(() => {
    poseStageIdxRef.current = poseStageIdx;
  }, [poseStageIdx]);

  // The words, the picture and the refusal under the header, where the person looks.
  useEffect(() => {
    if (cameraOn || faceError) viewRef.current?.scrollIntoView({ block: 'start' });
  }, [cameraOn, faceError]);

  // Step 2: Family contact
  const [familyName, setFamilyName] = useState('');
  const [verificationCode, setVerificationCode] = useState('');
  const [familyError, setFamilyError] = useState('');

  // Mark onboarding complete when reaching the Done screen (step 3).
  // Persist to the backend too so the wizard never reappears after the
  // localStorage flags are lost (logout / new device / cleared cache).
  useEffect(() => {
    if (step === 3) {
      setStorage('onboarding_complete', '1');
      const headers = getAuthHeaders();
      if (headers.Authorization) {
        fetch('/api/auth/onboarding-complete', { method: 'POST', headers }).catch(() => {});
      }
    }
  }, [step]);

  function getAuthHeaders(): Record<string, string> {
    return getFaceAuthHeaders();
  }

  const handleLogoutAndLogin = () => {
    faceLogout();
    localStorage.removeItem('onboarding_complete');
    localStorage.removeItem('onboarding_face_done');
    localStorage.removeItem('onboarding_family_done');
    window.location.href = '/login';
  };

  // On mount: query backend to detect already-completed steps. The backend is
  // the source of truth — localStorage is only a cache. This stops the wizard
  // from forcing a re-enroll of a face that is already in the gallery after
  // logout / new device / cleared storage.
  useEffect(() => {
    const checkBackend = async () => {
      const headers = getAuthHeaders();
      if (!headers.Authorization) {
        setSessionExpired(true);
        return;
      }

      // Face already enrolled? Skip the 3-pose capture step.
      try {
        const faceRes = await fetch('/api/face/enrollment-status', { headers });
        if (faceRes.status === 401) {
          setSessionExpired(true);
          return;
        }
        if (faceRes.ok) {
          const face = await faceRes.json();
          if (face.enrolled) setStorage('onboarding_face_done', '1');
        }
      } catch { /* offline — fall back to localStorage */ }
      if (faceOnly) return;

      // Whole wizard already finished on a previous device/session?
      let serverComplete = false;
      try {
        const obRes = await fetch('/api/auth/onboarding-status', { headers });
        if (obRes.ok) {
          const ob = await obRes.json();
          if (ob.face_enrolled) setStorage('onboarding_face_done', '1');
          if (ob.onboarding_complete) {
            serverComplete = true;
            setStorage('onboarding_complete', '1');
          }
        }
      } catch { /* offline — fall back to localStorage */ }

      const contactsRes = await fetch('/api/family/contacts', { headers });

      if (contactsRes.status === 401) {
        setSessionExpired(true);
        return;
      }

      if (contactsRes.ok) {
        const contacts = await contactsRes.json();
        if (contacts.length > 0) {
          setHasContacts(true);
          // Legacy users predate the onboarding_complete column. Having a
          // linked contact means they finished setup before — migrate them.
          if (!serverComplete) {
            serverComplete = true;
            setStorage('onboarding_complete', '1');
            fetch('/api/auth/onboarding-complete', { method: 'POST', headers }).catch(() => {});
          }
        }
      }

      // If the backend says onboarding is already done, leave the wizard.
      if (serverComplete) {
        window.location.replace('/dashboard');
        return;
      }

      setStep(getSavedStep());
    };
    checkBackend();
  }, [faceOnly]);

  // Cleanup camera on unmount
  useEffect(() => {
    const videoEl = videoRef.current;
    return () => {
      // Inline cleanup to avoid stale closure / dependency issues
      if (poseIntervalRef.current) {
        clearInterval(poseIntervalRef.current);
        poseIntervalRef.current = null;
      }
      const stream = videoEl?.srcObject as MediaStream | null;
      stream?.getTracks().forEach((t) => t.stop());
      if (videoEl) videoEl.srcObject = null;
      setCameraOn(false);
      holdStartRef.current = null;
      prevFrameRef.current = null;
    };
  }, []);

  // ── Pose detection helpers ─────────────────────────────────────────────────

  const stopPoseLoop = () => {
    if (poseIntervalRef.current) {
      clearInterval(poseIntervalRef.current);
      poseIntervalRef.current = null;
    }
  };

  // Pixel-diff fallback for stub mode (same approach as Register.tsx)
  const checkStabilityStub = () => {
    const canvas = sampleCanvasRef.current;
    const video = videoRef.current;
    if (!canvas || !video) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(video, 0, 0, 80, 60);
    const frame = ctx.getImageData(0, 0, 80, 60);
    const prev = prevFrameRef.current;
    if (prev) {
      let diff = 0;
      for (let i = 0; i < frame.data.length; i += 4) {
        diff +=
          Math.abs(frame.data[i] - prev.data[i]) +
          Math.abs(frame.data[i + 1] - prev.data[i + 1]) +
          Math.abs(frame.data[i + 2] - prev.data[i + 2]);
      }
      const avgDiff = diff / (frame.data.length / 4) / 3;
      if (avgDiff < 12) {
        if (!holdStartRef.current) holdStartRef.current = Date.now();
        const elapsed = Date.now() - holdStartRef.current;
        setCountdown(Math.max(0, 3 - Math.floor(elapsed / 1000)));
        if (elapsed >= 3000) {
          holdStartRef.current = null;
          setCountdown(null);
          captureAndAdvance();
        }
      } else {
        holdStartRef.current = null;
        setCountdown(null);
      }
    }
    prevFrameRef.current = frame;
  };

  const captureAndAdvance = () => {
    // The pose loop runs on an interval and can finish two successful checks
    // before React has rendered the next stage. Serialize captures so the
    // gallery always receives exactly one photo per pose.
    if (captureInFlightRef.current) return;
    captureInFlightRef.current = true;
    const video = videoRef.current;
    if (!video) {
      captureInFlightRef.current = false;
      return;
    }
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth || 640;
    canvas.height = video.videoHeight || 480;
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      captureInFlightRef.current = false;
      return;
    }
    ctx.drawImage(video, 0, 0);
    const cropped = cropPortraitCenter(canvas);  // Auto-crop to portrait 2:3
    const dataUrl = cropped.toDataURL('image/jpeg');
    stagePhotosRef.current = [...stagePhotosRef.current, dataUrl];
    setCapturedPhotos([...stagePhotosRef.current]);

    const nextIdx = stagePhotosRef.current.length;
    if (nextIdx >= 3) {
      // All 3 captured
      stopPoseLoop();
      void handleEnroll(stagePhotosRef.current);
    } else {
      setPoseStageIdx(nextIdx);
      holdStartRef.current = null;
      prevFrameRef.current = null;
    }
    // Allow the next pose to capture after state/ref updates have settled.
    captureInFlightRef.current = false;
  };

  const startPoseLoop = () => {
    stopPoseLoop();
    poseIntervalRef.current = setInterval(async () => {
      const video = videoRef.current;
      if (!video || !video.srcObject || video.videoWidth === 0 || video.readyState < 2) return;

      // Take a frame snapshot
      const canvas = document.createElement('canvas');
      canvas.width = video.videoWidth || 320;
      canvas.height = video.videoHeight || 240;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.drawImage(video, 0, 0);

      try {
        const cropped = cropPortraitCenter(canvas);
        const blob = await new Promise<Blob>((r) => cropped.toBlob((b) => r(b!), 'image/jpeg', 0.7));
        const file = new File([blob], 'pose.jpg', { type: 'image/jpeg' });
        const form = new FormData();
        form.append('file', file);

        const res = await fetch('/api/face/check-pose', { method: 'POST', body: form });
        if (!res.ok) return;
        const result = await res.json();
        setPoseResult(result);

        // Proximity feedback (only when model is live, not stub)
        if (!result.stub && result.detected && typeof result.face_size_ratio === 'number') {
          if (result.face_size_ratio < 0.20) {
            setProximity('too_far');
          } else if (result.face_size_ratio > 0.65) {
            setProximity('too_close');
          } else {
            setProximity('good');
          }
        } else if (!result.detected) {
          setProximity(null);
        }

        const targetDir = CAMERA_SEES[STAGE_ORDER[poseStageIdxRef.current] as PoseDir];

        if (result.stub) {
          // Stub mode: use pixel-diff stability
          checkStabilityStub();
          return;
        }

        // Proximity check for live mode: must be good proximity (0.20 <= face_size_ratio <= 0.65)
        const isGoodProximity = result.stub || typeof result.face_size_ratio !== 'number'
          ? true
          : (result.face_size_ratio >= 0.20 && result.face_size_ratio <= 0.65);

        if (result.detected && result.direction === targetDir && isGoodProximity) {
          if (!holdStartRef.current) holdStartRef.current = Date.now();
          const elapsed = Date.now() - holdStartRef.current;
          const remaining = Math.max(0, 3 - Math.floor(elapsed / 1000));
          setCountdown(remaining);
          if (elapsed >= 3000) {
            // Auto-capture
            holdStartRef.current = null;
            setCountdown(null);
            captureAndAdvance();
          }
        } else {
          holdStartRef.current = null;
          setCountdown(null);
        }
      } catch {
        // Network error — try stub fallback
        checkStabilityStub();
      }
    }, 800);
  };

  const startCamera = async () => {
    try {
      setFaceError('');
      setFaceTaken('');
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' } });
      if (!videoRef.current) {   // left or skipped while the phone still asked whether the camera is allowed
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      videoRef.current.srcObject = stream;
      setCameraOn(true);
      stagePhotosRef.current = [];
      setCapturedPhotos([]);
      setPoseStageIdx(0);
      holdStartRef.current = null;
      prevFrameRef.current = null;
      // Start pose detection loop after camera stabilizes
      setTimeout(() => startPoseLoop(), 1500);
    } catch {
      setFaceError(t('setup.cameraDenied'));
    }
  };

  const stopCamera = () => {
    stopPoseLoop();
    const stream = videoRef.current?.srcObject as MediaStream | null;
    stream?.getTracks().forEach((t) => t.stop());
    if (videoRef.current) videoRef.current.srcObject = null;
    setCameraOn(false);
    holdStartRef.current = null;
    prevFrameRef.current = null;
    setProximity(null);
  };

  const dataUrlToFile = (dataUrl: string, filename: string): File => {
    const arr = dataUrl.split(',');
    const mime = arr[0].match(/:(.*?);/)?.[1] || 'image/jpeg';
    const bstr = atob(arr[1]);
    let n = bstr.length;
    const u8arr = new Uint8Array(n);
    while (n--) u8arr[n] = bstr.charCodeAt(n);
    return new File([u8arr], filename, { type: mime });
  };

  const handleEnroll = async (photos: string[]) => {
    setEnrolling(true);
    setFaceError('');
    const faceSession = getFaceSession();
    const faceLabel = faceSession?.name || 'user';
    const files = photos.map((p, i) => dataUrlToFile(p, `face-${i}.jpg`));
    try {
      const result = await aiApi.enrollFace(faceLabel, files);
      if (result.code === 'face_already_registered' || result.code === 'face_registered_without_account') {
        // Capturing again would be refused again: explain what to do instead.
        stopCamera();
        stagePhotosRef.current = [];
        setCapturedPhotos([]);
        setPoseStageIdx(0);
        setFaceTaken(result.code);
        return;
      }
      if (result.error || !result.saved || result.saved.length !== 3) {
        throw new Error(result.error);
      }
      setStorage('onboarding_face_done', '1');
      stopCamera();
      if (faceOnly) setFaceSaved(true);
      else setStep(2);
    } catch (cause) {
      setFaceError(enrollError(cause instanceof Error ? cause.message : undefined));
      // Keep the camera available for a retry, while clearing the old poses. The next photos wait for the press
      // (retake), so there is time to read why.
      stagePhotosRef.current = [];
      setCapturedPhotos([]);
      setPoseStageIdx(0);
      holdStartRef.current = null;
      prevFrameRef.current = null;
    } finally {
      setEnrolling(false);
    }
  };

  const retake = () => {
    setFaceError('');
    startPoseLoop();
  };

  // ── Family ─────────────────────────────────────────────────────────────────

  const handleFamily = async () => {
    if (!familyName) return;
    setLoading(true);
    setFamilyError('');

    try {
      const headers = getAuthHeaders();
      if (!headers.Authorization) {
        setFamilyError(t('setup.notLoggedIn'));
        setLoading(false);
        return;
      }

      const res = await fetch('/api/family/contacts', {
        method: 'POST',
        headers: { ...headers, 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: familyName, relationship: 'user' }),
      });

      const data = await res.json();

      if (res.status === 401) {
        setSessionExpired(true);
        setLoading(false);
        return;
      }

      if (!res.ok || !data.code) {
        setFamilyError(t('setup.codeFailed'));
        setLoading(false);
        return;
      }

      setVerificationCode(data.code);
      setStorage('onboarding_family_done', '1');
      setHasContacts(true);
    } catch {
      setFamilyError(t('settings.networkError'));
    }

    setLoading(false);
  };

  // "Skip": the first setup asks once, because 小慈 does not know the person without photos; "Not now" of a person who
  // was only asked for new photos goes back to the first page.
  const skipFace = async () => {
    if (!faceOnly && !await ask(t('setup.skipConfirm'), { yes: t('setup.skip'), no: t('setup.keepGoing') })) return;
    stopCamera();
    if (faceOnly) { putOffFaceAgain(); window.location.href = '/dashboard'; return; }
    setStorage('onboarding_face_done', '1');
    setStep(2);
  };

  // ── Render ─────────────────────────────────────────────────────────────────

  const pose = STAGE_ORDER[poseStageIdx] ?? 'right';
  const hint = countdown !== null ? 'holdStill' : proximity === 'too_close' ? 'moveBack' : proximity === 'too_far' ? 'comeCloser'
    : poseResult?.detected ? 'turnToPose' : 'faceInOval';

  // Nothing on this page works any more without a session: one sentence, one way on.
  if (sessionExpired) {
    return (
      <Card role="alert" raised className="mx-auto w-full max-w-xl items-center text-center">
        <Disc icon="lock" tone="look" size="lg" />
        <h1 className="font-headline text-headline-md text-balance text-on-surface">{t('setup.sessionExpired')}</h1>
        <Button look="filled" icon="login" className="w-full" onClick={handleLogoutAndLogin}>{t('setup.logInAgain')}</Button>
      </Card>
    );
  }
  if (faceSaved) return <Finished title={t('faceEnroll.savedTitle')} body={t('faceEnroll.savedBody')} />;

  return (
    <div className="flex flex-col gap-section">
      <div className="flex flex-col gap-gutter-md">
        <PageTitle>{t(faceOnly ? `faceEnroll.${faceOnly}Title` : 'setup.title')}</PageTitle>
        {!faceOnly && <Steps label={t('setup.title')} now={step - 1}
          steps={[{ label: t('setup.stepPhotos') }, { label: t('setup.stepLine') }, { label: t('register.step3Done') }]} />}
      </div>

      {step === 1 && (
        <Card soft raised className="mx-auto w-full max-w-2xl">
          {!cameraOn && !faceTaken && (
            <div className="flex flex-col gap-gutter-xs">
              <h2 className={HEADING}>{t('setup.photosTitle')}</h2>
              {faceOnly === 'again' && <p className={LINE}>{t('faceEnroll.againWhy')}</p>}
              <p className={LINE}>{t('setup.faceIntro')}</p>
            </div>
          )}

          {faceTaken === 'face_registered_without_account' && (
            <Notice role="alert" icon="error" tone="look" title={t('faceEnroll.noAccountTitle')}>{t('faceEnroll.noAccountBody')}</Notice>
          )}

          {faceTaken === 'face_already_registered' && (
            <>
              <Notice role="alert" icon="error" tone="look" title={t('faceEnroll.takenTitle')}>{t('faceEnroll.takenBody')}</Notice>
              <Button look="filled" icon="face" onClick={handleLogoutAndLogin}>{t('faceEnroll.goToFaceLogin')}</Button>
              <Notice icon="info" action={<Button look="link" to="/privacy-settings" end="chevron_right">{t('faceEnroll.privacy')}</Button>}>
                {t('faceEnroll.takenThisAccount')}
              </Notice>
            </>
          )}

          <div ref={viewRef} className={`flex-col gap-gutter-md ${cameraOn || faceError ? 'flex' : 'hidden'}`}>
            {faceError && <Notice role="alert" icon="error" tone="error" title={faceError} />}
            {faceError && cameraOn && <Button look="filled" icon="photo_camera" onClick={retake}>{t('setup.retake')}</Button>}

            {/* The words are above and below the picture, not on it: they stay readable on a bright camera picture. */}
            {cameraOn && !faceError && (
              <p aria-live="polite" className={`flex min-h-[48px] items-center justify-center gap-gutter-sm text-center ${HEADING} ${enrolling ? 'invisible' : ''}`}>
                {pose === 'left' && <Icon name="arrow_back" className="text-[2.75rem] text-primary" />}
                {t(POSE_TEXT[pose])}
                {pose === 'right' && <Icon name="arrow_forward" className="text-[2.75rem] text-primary" />}
              </p>
            )}

            {/* Like a mirror, so the arrow, the picture and the person's own left are the same side. */}
            <div className={`relative mx-auto aspect-square w-full max-w-[min(28rem,50vh)] overflow-hidden rounded-lg bg-on-surface ${cameraOn ? '' : 'hidden'}`}>
              {/* absolute: with a height in percent Chrome 88 leaves the lowest quarter of the square empty */}
              <video ref={videoRef} autoPlay playsInline muted className="absolute inset-0 h-full w-full object-cover [transform:scaleX(-1)]" />
              <canvas ref={sampleCanvasRef} width="80" height="60" className="hidden" />
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                {/* Oval guide — 2:3 portrait crop indicator: a whole line once the face is at the right distance */}
                <div className={`aspect-[2/3] h-[82%] rounded-full border-4 transition-colors duration-300 ${
                  countdown !== null || proximity === 'good' ? 'border-on-primary-container'
                    : proximity ? 'border-dashed border-secondary-container' : 'border-dashed border-on-primary/80'}`}
                  style={{ boxShadow: '0 0 0 9999px rgba(0,0,0,0.4)' }} />
                {countdown !== null && (
                  <div className="absolute font-display text-[6rem] font-bold leading-none text-on-primary drop-shadow-xl">
                    {countdown === 0 ? <Icon name="photo_camera" /> : countdown}
                  </div>
                )}
              </div>
            </div>

            {cameraOn && !enrolling && !faceError && (
              <p aria-live="polite" className={`flex min-h-[72px] items-center justify-center rounded-md px-gutter-md py-gutter-sm text-center font-title text-title-lg ${
                countdown !== null ? 'bg-primary text-on-primary' : 'bg-secondary-container text-on-secondary-container'}`}>
                {t(`setup.${hint}`)}
              </p>
            )}
            {enrolling && (
              <p role="status" className="flex min-h-[72px] items-center justify-center gap-gutter-sm font-title text-title-lg text-on-surface">
                <Icon name="progress_activity" className="animate-spin text-headline-md text-primary" />{t('setup.saving')}
              </p>
            )}
          </div>

          <ul className="grid grid-cols-3 gap-gutter-sm">
            {STAGE_ORDER.map((name, i) => (
              <PhotoSlot key={name} photo={capturedPhotos[i]} next={poseStageIdx === i}>{t(`register.${name}`)}</PhotoSlot>
            ))}
          </ul>

          <div className="flex flex-col gap-gutter-sm sm:flex-row">
            {!cameraOn && <Button look={faceTaken ? 'outlined' : 'filled'} icon="photo_camera" onClick={startCamera} className="sm:flex-1">{t('setup.startCamera')}</Button>}
            <Button onClick={() => void skipFace()} className={cameraOn ? 'w-full' : ''}>{t(faceOnly ? 'faceEnroll.notNow' : 'setup.skip')}</Button>
          </div>
        </Card>
      )}

      {step === 2 && (
        <Card soft raised className="mx-auto w-full max-w-2xl">
          <div className="flex flex-col gap-gutter-xs">
            <h2 className={HEADING}>{t('setup.lineTitle')}</h2>
            <p className={LINE}>{t('setup.lineIntro')}</p>
          </div>

          {verificationCode ? (
            <>
              <Panel white>
                <p className="font-title text-title-md text-on-surface">{t('setup.lineScan')}</p>
                <img src={LINE_BOT_QR} alt={t('setup.lineQr')} className="mx-auto h-auto w-56 max-w-full rounded-lg" />
              </Panel>
              <Panel white>
                <p className="font-title text-title-md text-on-surface">{t('setup.lineSend')}</p>
                <p className="py-gutter-sm text-center font-display text-[min(2rem,11vw)] font-bold leading-tight tracking-[0.2em] tabular-nums text-primary">{verificationCode}</p>
                <p className="font-body text-body-md text-on-surface-variant">{t('setup.lineAuto')}</p>
              </Panel>
              <Button look="filled" onClick={() => setStep(3)}>{t('register.next')}</Button>
            </>
          ) : hasContacts ? (
            <>
              <Notice icon="check_circle" tone="fine" title={t('setup.lineLinked')} />
              <Button look="filled" onClick={() => setStep(3)}>{t('register.next')}</Button>
            </>
          ) : (
            <>
              <TextField label={t('setup.yourName')} value={familyName} onChange={(e) => setFamilyName(e.target.value)} error={familyError} />
              <div className="flex flex-col gap-gutter-sm sm:flex-row">
                <Button look="filled" onClick={handleFamily} disabled={!familyName} busy={loading} className="sm:flex-1">{t('setup.getCode')}</Button>
                <Button onClick={() => { setStorage('onboarding_family_done', '1'); setStorage('onboarding_complete', '1'); setStep(3); }}>
                  {t('setup.skip')}
                </Button>
              </div>
            </>
          )}
        </Card>
      )}

      {step === 3 && <Finished title={t('setup.doneTitle')} body={t('setup.doneBody')} />}
      {confirmWindow}
    </div>
  );
}
