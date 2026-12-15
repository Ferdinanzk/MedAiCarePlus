# Speech-emotion model (optional): the patient's voice in a live chat and around a dose

`ser_ecapa_v3.onnx` is **not committed** (`.gitignore` ignores `*.onnx`). Without it the server runs as before:
`services/voice_emotion.py` logs "voice emotion off" once, the `[STARTUP] models` line says `voice_emotion off`, and
the mood reads the patient's words and face only.

Since 10 Dec 2026 this is the team's own voice model, the one the robot app already runs at the pill watch
(robot app `bridge/multimodal/speech.py`). Until then it was `Dpngtm/wav2vec2-emotion-recognition` (378 MB, English
acted speech only); that file and its README are kept outside the repo in `C:\medcareai\held-out-models\voice_emotion_wav2vec2\`.

- **Model:** a compact ECAPA-TDNN student (1.9 M parameters, SER v3), distilled from `MERaLiON/MERaLiON-SER-v1` on
  ESD (Mandarin and English), CREMA-D and MELD. 7 labels, in its output order: neutral, happy, sad, angry,
  surprise, fear, disgust (`voice_emotion.LABELS`). A second output, valence-arousal-dominance, is not used here.
- **File:** `pearlyjam21/multimodal-emotion-zh` on Hugging Face, `speech/ser_ecapa_v3.onnx` (revision `dfe50117`,
  7,617,711 B), saved as `ser_ecapa_v3.onnx`. The repo's README has the model card and its own evaluation.
- **SHA-256**, checked at load (`voice_emotion.MODEL_SHA256`):
  `b09035153943a68c8bcd30fb4193f6a6cae628a5a66ca019fadf4db6d3f8037d`
- **Licence:** the repo's `LICENSE.md`, "mixed research use": MERaLiON's public licence (the teacher), ESD for
  non-commercial research, CREMA-D ODbL, MELD GPL-3.0. Use it for research and education only.
- **Download:**

  ```bash
  curl -L -o models/voice_emotion/ser_ecapa_v3.onnx \
    https://huggingface.co/pearlyjam21/multimodal-emotion-zh/resolve/dfe501171a3f64f548e5942cd16eeb00385d2973/speech/ser_ecapa_v3.onnx
  sha256sum models/voice_emotion/ser_ecapa_v3.onnx
  ```

- **Input**, computed by `voice_emotion.LogMel` exactly as the robot app does: 16 kHz mono, power spectrum (n_fft
  512, a 400-sample Hann window, hop 160), 80 HTK mel bands 20-8000 Hz, log clamped at 1e-5, each band normalised
  over the piece; ONNX input `log_mel` [1, 80, frames]. An utterance up to 4 s is read whole; a longer one as 3 s
  windows every 1.5 s, their probabilities averaged (at most its last 8 s, `READ_MAX_SECONDS`). A reading takes
  about 10 ms on the laptop (the wav2vec2 model: about 400 ms).
- The Dockerfile copies this folder to `/models/voice_emotion/`; `docker-compose.yml` sets
  `VOICE_EMOTION_MODEL_PATH`.

## How it did on Mandarin speech (10 Dec 2026)

Measured on CASIA (the Hugging Face mirror `BillyLin/CASIA_speech_emotion_recognition`, evaluation only): 4 speakers,
6 emotions, 50 sentences, 1,200 clips, the **same sentences in every emotion**, so only the voice can tell the
emotion. Neither model was trained on it. Harness and per-clip results: `C:\medcareai\voice_emotion_eval\`.

| All 1,200 clips | this model | wav2vec2 (before) |
|---|---|---|
| 6-class accuracy (chance 17 %) | 43 % | 34 % |
| sad or neutral, told apart | 82 % | 71 % |
| sad clips caught, at the threshold in use | 64 of 200 (P(sad) >= 0.5) | 59 of 200 (>= 0.35) |
| other clips called sad then | 36 of 1,000 | 36 of 1,000 |
| neutral clips called sad then | 1 of 200 | 8 of 200 |
| of the clips called sad, sad or afraid | 97 % | 89 % |

It never called a clip afraid (0 of 200 fear clips), and its happiness is not reliable either, so the server takes
only sadness from it (`voice_emotion.VOICE_MIN`, 0.5): worry and happiness come from the words and the face
(`affect.fuse`, `dose_emotion.fuse_modalities`).

`emotion2vec_plus_base` (Alibaba, 1.1 GB with PyTorch) was measured too: 89 % on all clips, but it scored 96-100 % on
three speakers and 59 % on the fourth (wangzhe), the speaker EmoBox's first split keeps out for testing; EmoBox, which its
training used, contains CASIA. On wangzhe alone (300 clips, none of the three models trained on them): 6-class
accuracy emotion2vec 59 %, this model 49 %, wav2vec2 37 %; sad clips called sad 26 %, 44 %, 24 %.

**Limits.** CASIA is acted speech by young adults in a studio; an older adult's quiet everyday voice at a robot's
microphone is different, and nothing here was measured on it. The model card warns that calm, quiet real voices are
often read as sad, hence the stricter threshold. The voice adds to the words and the face; it does not replace them.
Review the `patient turn emotion` log lines and `conversation_turn.metrics.emotion` after real chats before relying
on it.
