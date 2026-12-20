"""ArcFace: the server's one face recogniser (19 Dec 2026), for face login, registration, the robot and the Intake page.

InsightFace's w600k_r50 (buffalo_l), run by OpenVINO on this computer's processor: no picture and no number leaves it.
models/face_recognition/arcface/SOURCE.md has the file's source, its licence (non-commercial research only), its
SHA-256 and what was measured. It replaced Intel's face-reidentification-retail-0095, which took 7 of 68 pairs of
different people for the same person on real photos of 9 Dec 2026 (ArcFace: 0 of 177 pairs at the same limit).

- A face is cut out of the FULL frame, not out of its box: the 5 points of landmarks-regression-retail-0009 are moved
  onto ArcFace's own places for eyes, nose and mouth in a 112x112 picture (a turn, a scale and a shift, no stretch),
  RGB, (x - 127.5) / 127.5. Cutting it from the box would leave black corners the model was not trained on.
- The answer is VECTOR_SIZE numbers. FacesDatabase compares them: 0.5 * (1 - cosine), 0 for the same picture.
- The vectors of two models say nothing about each other. So another model file needs another table beside
  arcface_vector (services/face_vectors.py), and everybody registers again.
"""

from pathlib import Path

import cv2
import numpy as np

from app.services.arcface_file import MODEL_SHA256, check_file  # noqa: F401  (the file this module runs)

VECTOR_SIZE = 512
INPUT_SIZE = 112
# Where ArcFace expects the eyes, the nose tip and the mouth's corners (insightface's arcface_dst)
REFERENCE_POINTS = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                             [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)
# f32: OpenVINO would otherwise take bfloat16 on a processor that has it, and the numbers of a face would then depend
# on the computer. 8 threads: one face takes as long as with all 16 cores of the laptop for half their work, and the
# landmarks, the speech models and the live chat need the rest in the same second (SOURCE.md, "Speed").
INFERENCE_CONFIG = {"INFERENCE_PRECISION_HINT": "f32", "INFERENCE_NUM_THREADS": 8}
NO_MATCH = 1.0   # the distance of a face that was not compared


def face_input(frame_bgr: np.ndarray, points: np.ndarray) -> np.ndarray | None:
    """The model's input (1, 3, 112, 112) for the face with these 5 points (pixels of the full frame), or None when
    the points give no placement."""
    matrix, _ = cv2.estimateAffinePartial2D(points.astype(np.float32), REFERENCE_POINTS, method=cv2.LMEDS)
    if matrix is None or not np.isfinite(matrix).all():
        return None
    face = cv2.warpAffine(frame_bgr, matrix, (INPUT_SIZE, INPUT_SIZE), borderValue=0.0)
    return cv2.dnn.blobFromImage(face, 1.0 / 127.5, (INPUT_SIZE, INPUT_SIZE), (127.5, 127.5, 127.5), swapRB=True)


class ArcFace:
    """The recogniser as FaceRecognitionService and FacesDatabase call it (the previous wrapper's method names):
    start_async() takes a frame's faces, get_descriptors() or postprocess() computes them. Not thread-safe: the service's
    lock guards it."""

    UNKNOWN_ID = -1
    UNKNOWN_ID_LABEL = "Unknown"

    class Result:
        def __init__(self, id, distance, descriptor):
            self.id = id
            self.distance = distance
            self.descriptor = descriptor

    def __init__(self, core, model_path: Path, device: str, match_threshold: float, match_algo: str = "MIN_DIST"):
        check_file(model_path)
        model = core.read_model(str(model_path))
        # Any number of faces at once: measured 20 % faster for 3 to 5 faces than one after another, the same numbers.
        model.reshape([-1, 3, INPUT_SIZE, INPUT_SIZE])
        self._model = core.compile_model(model, device, INFERENCE_CONFIG)
        self._inputs: list[np.ndarray | None] = []
        self.faces_database = None
        self.match_threshold = match_threshold
        self.match_algo = match_algo

    def set_faces_database(self, database) -> None:
        self.faces_database = database

    def get_identity_label(self, id: int) -> str:
        return self.UNKNOWN_ID_LABEL if id == self.UNKNOWN_ID else self.faces_database[id].label

    def clear(self) -> None:
        self._inputs = []

    def start_async(self, frame_bgr: np.ndarray, rois, landmarks) -> None:
        """Take the faces at rois (the detector's results), each with its 5 points as fractions of its box."""
        self._inputs = [face_input(frame_bgr, np.asarray(points).reshape(-1, 2) * roi.size + roi.position)
                        for roi, points in zip(rois, landmarks, strict=True)]

    def get_descriptors(self) -> list[np.ndarray | None]:
        """One vector per face, in order; None for a face whose points gave no placement."""
        faces = [blob for blob in self._inputs if blob is not None]
        vectors = iter(self._model(np.concatenate(faces))[0] if faces else ())
        return [None if blob is None else next(vectors) for blob in self._inputs]

    def postprocess(self) -> tuple[list, list[int]]:
        """Each face's closest label by MIN_DIST, Unknown above match_threshold (also with an empty gallery), and the
        numbers of the unknown faces."""
        descriptors = self.get_descriptors()
        results = [self.Result(self.UNKNOWN_ID, NO_MATCH, descriptor) for descriptor in descriptors]
        compared = [result for result in results if result.descriptor is not None]
        if compared and self.faces_database:
            matches = self.faces_database.match_faces([result.descriptor for result in compared], self.match_algo)
            for result, (id, distance) in zip(compared, matches):
                result.distance = distance
                if not self.match_threshold < distance:
                    result.id = id
        return results, [number for number, result in enumerate(results) if result.id == self.UNKNOWN_ID]
