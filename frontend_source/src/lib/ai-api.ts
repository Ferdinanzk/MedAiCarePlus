import { getFaceAuthHeaders } from './face-auth';
import type { ScanResult } from './scan';

interface Landmark {
  x: number;
  y: number;
  z: number;
}

// When served by FastAPI (same origin), use relative paths.
// When on Vercel, set VITE_AI_API_URL to the backend URL.
const AI_BASE_URL = import.meta.env.VITE_AI_API_URL || '';

function getAuthHeaders(): Record<string, string> {
  return getFaceAuthHeaders();
}

export function aiFetch(path: string, options?: RequestInit): Promise<Response> {
  const headers = getAuthHeaders();
  return fetch(`${AI_BASE_URL}${path}`, {
    ...options,
    headers: {
      ...headers,
      ...(options?.headers || {}),
    },
  });
}

export type FaceReason = 'match' | 'unknown' | 'no_face' | 'come_closer' | 'two_faces' | 'not_live';

export interface FaceAnswer {
  identified: boolean;
  name?: string;
  distance?: number;
  face_count?: number;
  error?: string;
  reason?: FaceReason;
  frames?: unknown;
}

/** Whether 小慈 and face login know this account's face (GET /api/face/enrollment-status). */
export interface FaceStatus {
  enrolled: boolean;
  /** It was registered with an earlier face recognition only, so it must be registered again. */
  again: boolean;
  /** The person should be asked to register it. */
  ask: boolean;
}

export const aiApi = {
  async faceStatus(): Promise<FaceStatus> {
    const resp = await aiFetch('/api/face/enrollment-status');
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  },

  async faceLogin(frames: File[]): Promise<FaceAnswer & { token?: string; u_id?: number }> {
    const form = new FormData();
    frames.forEach((f) => form.append('files', f));
    const resp = await fetch('/api/face/login', { method: 'POST', body: form });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      return { identified: false, error: err.detail || `HTTP ${resp.status}` };
    }
    return resp.json();
  },

  async identifyFace(frames: File[]): Promise<FaceAnswer> {
    const form = new FormData();
    frames.forEach((f) => form.append('files', f));
    const resp = await aiFetch('/api/face/identify', {
      method: 'POST',
      body: form,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      return { identified: false, error: err.detail || `HTTP ${resp.status}` };
    }
    return resp.json();
  },

  async enrollFace(faceLabel: string, photos: File[]): Promise<{
    saved?: string[];
    face_label?: string;
    error?: string;
    /** The server's `error` field, e.g. 409 'face_already_registered' (this face belongs to another account)
     *  or 'face_registered_without_account' (it is in the gallery with no account behind it). */
    code?: string;
  }> {
    const form = new FormData();
    form.append('face_label', faceLabel);
    photos.forEach((p) => form.append('photos', p));
    const resp = await aiFetch('/api/face/enroll', {
      method: 'POST',
      body: form,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      const detail = typeof err.detail === 'string' ? err.detail : undefined;
      const code = typeof err.error === 'string' ? err.error : undefined;
      return { error: detail || code || `HTTP ${resp.status}`, code };
    }
    return resp.json();
  },

  /** Every medicine on the paper in `medications`; the top-level fields are the first one (see lib/scan.ts). */
  async parsePrescription(imageFile: File): Promise<Partial<ScanResult> & {
    error?: string;
    /** The server's machine-readable reason (e.g. 'ocr_provider_busy'), for a message in the page's language. */
    code?: string;
  }> {
    const form = new FormData();
    form.append('file', imageFile);
    const controller = new AbortController();
    // Longer than the server's own limit (45 s with Gemini; OLLAMA_TIMEOUT, 180 s by default, without it),
    // so the server's answer, which says why, normally arrives first.
    const timeout = setTimeout(() => controller.abort(), 200_000);
    try {
      const resp = await aiFetch('/api/ocr/parse', {
        method: 'POST',
        body: form,
        signal: controller.signal,
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        const message = typeof err.error === 'string' ? err.error
          : typeof err.detail === 'string' ? err.detail : `HTTP ${resp.status}`;
        // OCR failures carry `code`; consent and auth refusals carry a code-like `detail` ('consent_required').
        const code = typeof err.code === 'string' ? err.code
          : typeof err.detail === 'string' && /^[a-z_]+$/.test(err.detail) ? err.detail : undefined;
        return { error: message, code };
      }
      return await resp.json();
    } finally {
      clearTimeout(timeout);
    }
  },

  async analyzeEmotion(imageFile: File): Promise<{
    detected: boolean;
    emotion_type?: string;
    emotion_score?: number;
    probabilities?: Record<string, number>;
    error?: string;
  }> {
    const form = new FormData();
    form.append('file', imageFile);
    const resp = await aiFetch('/api/emotion/analyze', {
      method: 'POST',
      body: form,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      return { detected: false, error: err.detail || `HTTP ${resp.status}` };
    }
    return resp.json();
  },

  async analyzeEmotionBatch(frames: Blob[], context = ''): Promise<{
    detected: boolean;
    emotion_type?: string;
    emotion_score?: number;
    frame_count: number;
    aggregated?: Record<string, { count: number; avg: number; max: number }>;
    error?: string;
  }> {
    const form = new FormData();
    form.append('context', context);
    frames.forEach((blob, idx) => form.append('frames', blob, `frame_${idx}.jpg`));
    const resp = await aiFetch('/api/emotion/analyze-batch', {
      method: 'POST',
      body: form,
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      return { detected: false, frame_count: frames.length, error: err.detail || `HTTP ${resp.status}` };
    }
    return resp.json();
  },

  async detectIntake(payload: {
    session_id: string;
    width: number;
    height: number;
    face_landmarks: Landmark[];
    hand_landmarks: Landmark[][];
    timestamp: number;
  }): Promise<{
    confidence?: number;
    mouth_open?: boolean;
    hand_near_mouth?: boolean;
    status?: string;
    event_detected?: boolean;
    error?: string;
  }> {
    const resp = await aiFetch('/api/intake/detect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      return { error: err.detail || `HTTP ${resp.status}` };
    }
    return resp.json();
  },

  async recordIntake(payload: {
    intk_id: number;
    detection_confidence?: number;
    detection_method?: string;
  }): Promise<{
    success?: boolean;
    error?: string;
  }> {
    const resp = await aiFetch('/api/intake/record', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      return { error: err.detail || `HTTP ${resp.status}` };
    }
    return resp.json();
  },

  async endIntakeSession(sessionId: string): Promise<{
    success?: boolean;
    error?: string;
  }> {
    const resp = await aiFetch('/api/intake/end', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      return { error: err.detail || `HTTP ${resp.status}` };
    }
    return resp.json();
  },
};
