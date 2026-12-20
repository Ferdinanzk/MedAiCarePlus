/** "Not now" to the request to register the face (again), for this browser session: FaceAgainBanner is one line then. */
const PUT_OFF_KEY = 'medcare.faceAgainLater';

export function putOffFaceAgain(): void {
  try {
    sessionStorage.setItem(PUT_OFF_KEY, '1');
  } catch {
    // Private mode: the first page asks in full again, which is fine.
  }
}

export function faceAgainPutOff(): boolean {
  try {
    return sessionStorage.getItem(PUT_OFF_KEY) === '1';
  } catch {
    return false;
  }
}
