# The attention gate's models (services/attention.py, services/side_talk.py)

Three models, all run on the home server through `sherpa-onnx` (requirements-attention.txt). The model files are not
committed (`.gitignore`); this file says where each came from and pins its SHA-256 (also pinned in
`services/side_talk.py`, `MODEL_SHA256`). Without them the attention gate still works with the camera alone (looking
at 小慈, the follow-up window, the patient alone); names and side-talk reactions are then off.

All three are open-source models; two of them were developed in China (SenseVoice by Alibaba, the keyword spotter by
the k2-fsa / Next-gen Kaldi team). The user approved them for this feature on 2026-11-15 although the InnoServe
competition rule excludes China-developed open-source models: the Reachy card's attention switch turns them off.

## kws/ — the name spotter (小慈, 日希, Reachy)

- Source: k2-fsa/sherpa-onnx release `kws-models`, `sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2`
  (https://github.com/k2-fsa/sherpa-onnx/releases/tag/kws-models). A 3M-parameter streaming zipformer
  transducer for open-vocabulary keyword spotting in Chinese (pinyin initials and tonal finals) and English
  (ARPAbet phones). Keywords are given as tokens, so no training is needed.
- Files kept (renamed): `encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx` as `encoder.int8.onnx`,
  `decoder-epoch-13-avg-2-chunk-16-left-64.onnx` as `decoder.onnx`, `joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx`
  as `joiner.int8.onnx`, `tokens.txt`.
- Licence: the sherpa-onnx project is Apache-2.0; the release does not state a separate model licence (open item).
- Measured 2026-11-15 on 48 synthetic clips (Windows voices, `C:\medcareai\attention-models\testaudio`): threshold
  0.15 caught 16 of 16 name clips, fired 0.8-1.1 s into the phrase, used 3.5 % of one CPU core; it also fired on true
  sound-alikes (小詞典, 消磁, 日系, "Richie"), which SenseVoice's transcript then rejects (`attention.has_name`).

| File | SHA-256 |
|---|---|
| kws/encoder.int8.onnx | 408bbd740838c42d5bf6d1c5b80b3c88b616c7860b92d980328b5b068c76ae48 |
| kws/decoder.onnx | 63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21 |
| kws/joiner.int8.onnx | 190d4067b4cc20b72a42a1916e69d92052000fb7051a427ebb1bc72a69207dc1 |
| kws/tokens.txt | 2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0 |

## sensevoice/ — side-talk speech recognition (SenseVoice-Small)

- Source: k2-fsa/sherpa-onnx release `asr-models`,
  `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2`, converted from
  FunAudioLLM/SenseVoiceSmall (https://github.com/FunAudioLLM/SenseVoice), developed by Alibaba (Tongyi Lab).
  Not the 2025-09-09 build: that one is a Cantonese fine-tune (ASLP-lab/WSYue-ASR).
- Output: text (Simplified), language, emotion tag (HAPPY, SAD, ANGRY, NEUTRAL, ...) and audio event tag (Speech,
  Laughter, Cry, Applause, ...).
- Licence: FunASR Model Open Source License v1.1 (https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE):
  free use, copying, modification and sharing; **attribution required** ("attribute the source and author information
  and retain relevant model names"). Attribution: SenseVoice-Small, FunAudioLLM / Tongyi Lab, Alibaba Group.
- Measured 2026-11-15: about 200 ms per 2-3 s clip on the laptop CPU (2 threads), real-time factor 0.074; tagged the
  synthetic happy sentences HAPPY.

| File | SHA-256 |
|---|---|
| sensevoice/model.int8.onnx | c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51 |
| sensevoice/tokens.txt | f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc |

## vad/ — voice activity (silero VAD)

- Source: k2-fsa/sherpa-onnx release `asr-models`, `silero_vad.onnx` (the same file the robot app downloads,
  `reachy_app/tools/deploy_to_robot.py` VAD_URL), from snakers4/silero-vad (MIT).

| File | SHA-256 |
|---|---|
| vad/silero_vad.onnx | 9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6 |

## Getting the files

```sh
base=https://github.com/k2-fsa/sherpa-onnx/releases/download
curl -sSLO "$base/kws-models/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2"
curl -sSLO "$base/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
curl -sSL -o vad/silero_vad.onnx "$base/asr-models/silero_vad.onnx"
# unpack, copy and rename as in the tables above, then check every SHA-256
```
