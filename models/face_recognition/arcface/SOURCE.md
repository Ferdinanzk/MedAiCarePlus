# ArcFace: whose face it is (services/arcface.py)

`w600k_r50.onnx` is **not committed** (`.gitignore` ignores `*.onnx`). Without it, or with another file in its place,
nobody is recognised: no face login, no medicine visit, no Intake page. The server says so at start (an ERROR line, the
`faces` stage of `[STARTUP]`, `"face_recognition": false` in `/health`) and never falls back to another model.

| | |
|---|---|
| File | `w600k_r50.onnx` (174,383,860 bytes) |
| SHA-256 | `4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43`, checked at load (`arcface.MODEL_SHA256`) |
| Source | InsightFace's release v0.7, `buffalo_l.zip` (288,621,354 bytes): https://github.com/deepinsight/insightface/releases/tag/v0.7 |
| Model | ArcFace, ResNet-50, trained on WebFace600K; input [n, 3, 112, 112], output [n, 512] |
| Licence | InsightFace's code is MIT, but its pretrained models are **for non-commercial research purposes only** (https://github.com/deepinsight/insightface, "License"). Any other use needs InsightFace's permission. |
| Get it | `python scripts/fetch_face_model.py` |

It replaced Intel's `face-reidentification-retail-0095` on 19 December 2026. That model, its wrapper
`face_identifier.py` and its 256-number vectors are in the git history before that day.

## Why

On four real photos of 9 Dec 2026 (23 faces, people who look alike and dress alike), with the server's own detector and
5 points and the same limit of 0.30:

| | Intel | ArcFace |
|---|---|---|
| Different people taken for the same person, look-alikes only | 7 of 68 pairs | 0 of 68 |
| Closest pair of different people | 0.247 | 0.331 |
| The same person recognised in another photo | 12 of 13 pairs | 12 of 13 |

That is a small test. `FACE_MATCH_THRESHOLD` (0.30, `app/config.py`) is the one limit for login, registration, the robot
and the Intake page.

## How a face becomes 512 numbers

`face-detection-adas-0001` finds the face, `landmarks-regression-retail-0009` its 5 points, and `arcface.face_input`
cuts the face out of the **full frame** with a turn, a scale and a shift that bring the points to ArcFace's own places
(112x112, RGB, `(x - 127.5) / 127.5`). Distance = `0.5 * (1 - cosine)`, as before.

Checked against the script of the test above (ONNX Runtime, one face at a time), on 5 generated group pictures in two
sizes: 100 vectors, lowest cosine 0.9999999, and no distance between two faces differs by more than 0.0000002. Without
the file `tests/test_arcface.py` skips its own check of this.

## Speed

Measured on 19 Dec 2026 in the app image on the laptop (16 cores), median milliseconds for the faces of one frame, the
finder and the 5 points not included (about 10 to 17 ms more):

| | 1 face | 3 faces | 5 faces |
|---|---|---|---|
| Intel's model | 5 | 12 | 17 |
| ArcFace as it runs here: 8 threads, all faces in one batch | 36 | 92 | 152 |
| The same in a container limited to 8 processors | 40 | 106 | 154 |
| The same in a container limited to 4 processors | 86 | 189 | 302 |
| ArcFace with every core (OpenVINO's default) | 36 | 81 | 133 |

Every core takes 1.4 to 1.8 times the processor time of 8 threads, and is twice as slow under a limit of 8 processors.
The numbers of a face are the same with any number of threads and in any batch. `bfloat16`, OpenVINO's default on this
processor, would be about twice as fast but moves distances by up to 0.002 and depends on the computer, so it is off.
It takes about 470 MB of memory (Intel's model: 29 MB).

## A new base image with this file

`scripts/install.sh` builds on the image `medcareai2-app:base`, which must hold this file. In Git Bash, with Docker
running, once; it needs about 350 MB on the Docker disk:

```sh
cd /c/medcareai/MedAiCarePlus
printf 'FROM medcareai2-app:base-49ef86a\nCOPY w600k_r50.onnx /models/face_recognition/arcface/\n' |
    docker build -t medcareai2-app:base-arcface -f - D:/fer-validate/arcface-2026-12-19/model    # the folder with the file
docker tag medcareai2-app:base-arcface medcareai2-app:base
bash scripts/install.sh server --check      # tests everything, installs nothing
bash scripts/install.sh server
```

The new base is the old one plus this one file, so every version that ran on the old base also runs on it.

## Going back

```sh
docker tag medcareai2-app:previous medcareai2-app:latest      # the version before the last install
docker compose -p medcareai2 up -d --no-build --no-deps app   # not during a visit
```

The database needs nothing: the previous version reads its own table (`face_vector`), which this one never changes, so
it knows everybody it knew before. It does not know the faces registered since; coming forward again, they are still
there (`arcface_vector`).
