# Speech-emotion model (optional): the patient's voice in the mood note

`model.onnx` is **not committed** (`.gitignore` ignores `*.onnx`); `config.json` (its labels) and
`preprocessor_config.json` are. Without `model.onnx` the server runs as before: `services/voice_emotion.py` logs
"voice emotion off" once, the `[STARTUP] models` line says `voice_emotion off`, and the mood note reads the
patient's words and face only.

- **Model:** `Dpngtm/wav2vec2-emotion-recognition` (MIT), fine-tuned from Meta's `facebook/wav2vec2-base-960h` on
  English acted emotional speech (TESS, CREMA-D, SAVEE, RAVDESS; about 12,000 clips); 7 labels (angry, calm, which
  also holds neutral, disgust, fearful, happy, sad, surprised). The base model and the data are not from China (the
  InnoServe rule); the model card does not say where its author is.
- **File:** the ONNX conversion `onnx-community/wav2vec2-emotion-recognition-ONNX`, `onnx/model.onnx` (fp32,
  revision `8e0e6614`, 378,494,794 B), saved as `model.onnx`.
- **SHA-256**, checked at load (`voice_emotion.MODEL_SHA256`):
  `ba8f6a68b834bdf8a9d63fee09fd72a26ae54c652d9f4fbebb214607292ea312`
- **Download:**

  ```bash
  curl -L -o models/voice_emotion/model.onnx \
    https://huggingface.co/onnx-community/wav2vec2-emotion-recognition-ONNX/resolve/8e0e66145d3a67fb99291f7834d35f073581114b/onnx/model.onnx
  sha256sum models/voice_emotion/model.onnx
  ```

- The Dockerfile copies this folder to `/models/voice_emotion/`; `docker-compose.yml` sets
  `VOICE_EMOTION_MODEL_PATH`.

## How it did on Mandarin speech (8 Nov 2026)

It has no Mandarin training data, so it was measured before use on CASIA (the Hugging Face mirror
`BillyLin/CASIA_speech_emotion_recognition`, used for evaluation only): 4 speakers, 6 emotions, 50 sentences, 1,200
clips, the **same sentences in every emotion**, so only the voice can tell the emotion. Harness and per-clip results:
`C:\medcareai\voice_emotion_eval\` (`harness/eval_ser.py`, `results/*.json`). Its probabilities on the app image's
onnxruntime 1.19.2 are identical to the evaluation's 1.31 (40 clips, difference 0.00000, `harness/parity.py`).

| At P(sad) >= threshold | this model, fp32, 0.35 | prithivMLmods/Speech-Emotion-Classification, fp32, 0.35 |
|---|---|---|
| sad clips caught (of 200) | 59 (30 %) | 36 (18 %) |
| of the clips called sad, sad or afraid | 89 % | 87 % |
| neutral / happy clips called sad (of 200 each) | 8 / 1 | 2 / 4 |
| 6-class accuracy (chance 17 %) | 34 % | 30 % |

**What the server takes from it** (`voice_emotion.VOICE_MIN`): only sadness, at P(sad) >= 0.35. Its fear and its
happiness told nothing reliable on Mandarin (its "happy" fired on most clips), so worry and happiness come only from
the words and the face (`affect.fuse`).

**The int8 file of the other model is a different model.** `prithivMLmods/Speech-Emotion-Classification-ONNX`
`onnx/model_int8.onnx` caught 77 of 200 sad clips at 0.6 on the host, but it does not load on the app image's
onnxruntime 1.19.2 (`ConvInteger` is not implemented), and its fp32 file, which does, caught 28: the quantisation had
changed P(sad) by 0.11 on average, up to 0.97, so its good numbers did not belong to the model. Measure a model on the
runtime that will serve it.

**Limits.** CASIA is acted speech by young adults in a studio; an older adult's quiet everyday voice at a robot's
microphone is different, and nothing here was measured on it. 30 % of sad clips caught means the voice adds to the
words and the face; it does not replace them. A wrong "sad" makes GPT-Live answer more gently, and the note tells it
the patient's own words and voice come first (GPT-Live hears the voice itself). Review the `patient turn emotion` log
lines and `conversation_turn.metrics.emotion` after real chats before relying on it.
