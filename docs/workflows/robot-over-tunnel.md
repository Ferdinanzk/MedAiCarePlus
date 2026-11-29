# The robot over the Cloudflare tunnel (a trial, 15 Nov 2026)

**State: open since 16 Nov 2026, 00:00 Taipei.** The owner added the robot's hostname (`<robot hostname>` below; the real name is not written in this public repo: it
is in the Cloudflare dashboard under the tunnel's public hostnames, and on the robot's settings page as its server
address; a new installation picks its own) to the tunnel
(route `http://line-webhook-proxy:8082`, no Cloudflare Access). The robot (app 0.17.3, on a phone hotspot) has it as
its server address and is linked: heartbeats answer 200 and the 25 s task poll completes. No dose session and no live
chat has run through it yet. The open points of the review below are **not** solved: supervised tests only.

## What it is for

Until now a Reachy Mini reached this server only on the same network: the robot's settings hold
`http://<laptop's LAN address>:8001`, and Docker publishes port 8001 on the address in `DEVICE_BIND`. A robot on a
phone hotspot, on school Wi-Fi or in another building could not reach the laptop, and every change of network meant a
new address on both sides (the stale `DEVICE_BIND` of 14 Nov kept the app from starting).

With this door the robot's server address is one fixed `https://` hostname that works from any network. Other devices
do **not** connect to the robot: phones and computers use the web app's hostname, the robot uses its own, and both
meet in the server.

```
Phone / computer --https--> Cloudflare --tunnel--> proxy :8081 --> app :8000   (web app, behind Cloudflare Access)
LINE             --https--> Cloudflare --tunnel--> proxy :8080 --> app :8000   (webhook, dose-video links)
Reachy Mini      --https--> Cloudflare --tunnel--> proxy :8082 --> app :8001   (device API only)   <-- new
```

## The flow, step by step

1. The robot app calls `https://<robot hostname>/api/device/...` with `Authorization: Bearer rdv1.<key>`. It needs no
   change for this: its settings accept `https://` (`medcare_reachy/settings_store.py:96`) and the live chat switches
   to `wss://` by itself (`medcare_reachy/bridge/app_client.py:357-361`).
2. Cloudflare ends the https and sends the request through the tunnel (the `line-tunnel` container) to
   `http://line-webhook-proxy:8082`.
3. The proxy's third server (`scripts/line-webhook/nginx.conf`, `listen 8082`):
   - answers 401 by itself when the `Authorization` header is not of the shape `Bearer rdv1.`;
   - answers 413 for a body over 2 MB (one camera frame is at most 1 MB);
   - limits one visitor address (Cloudflare's `CF-Connecting-IP`) to 60 calls a second, burst 120;
   - forwards `/api/device/conversations/live` as a WebSocket and the rest of `/api/device/*` as plain requests to
     `http://app:8001`; anything else is 404.
4. The app serves the device API only on port 8001 (`app/main.py`, `DevicePortIsolation`: it looks at the port the
   request arrived on, which no header can change) and checks the key on every route (`app/services/device_auth.py`).

```nginx
limit_req_zone $http_cf_connecting_ip zone=robot_door:1m rate=60r/s;

server {
    listen 8082;
    client_max_body_size 2m;
    if ($http_authorization !~* "^Bearer rdv1\.") { return 401; }

    location = /api/device/conversations/live { ... Upgrade headers, proxy_read_timeout 300s ... }
    location ^~ /api/device/ { limit_req zone=robot_door burst=120 nodelay; ... proxy_read_timeout 75s; }
    location / { return 404; }
}
```

## What was checked (15 Nov 2026, inside the proxy container)

| Call to port 8082 | Answer | Who answered |
|---|---|---|
| `POST /api/device/heartbeat`, no key | 401, an HTML page | the proxy |
| the same with a made-up `Bearer rdv1.` key | 401 `{"detail":"Invalid or revoked device token"}` | the app, on port 8001 |
| `/`, `/docs`, `/health`, `/api/line-drafts` with a key of the right shape | 404 | the proxy |
| a 2.2 MB body, made-up key | 413 | the proxy |
| a 1.0 MB multipart frame, made-up key | 401 JSON | the app |
| WebSocket `/api/device/conversations/live`, no key | 401 | the proxy |
| the same with a made-up key | 101, then closed with `invalid_token` | the app |

The other doors are as before: 8080 webhook unsigned 401 and `/health` 404; 8081 `/health` 200 and the device API 404.
`nginx -t` passed before the reload. Tests: `tests/test_web_proxy_conf.py` (the three doors) and the new
`tests/test_device_routes_need_the_key.py` (every `/api/device/` route and the WebSocket check the key).

### From outside and from the robot (16 Nov 2026, 00:00-00:10 Taipei)

| Check | Result |
|---|---|
| Outside, `POST /api/device/heartbeat`, no key | 401, the proxy's page |
| Outside, the same with a made-up key | 401 `{"detail":"Invalid or revoked device token"}`, header `Server: cloudflare` |
| Outside, `/`, `/docs`, `/health` with a key of the right shape | 404 |
| Outside, plain `http://` | answered 401, **not** redirected: "Always Use HTTPS" is off for the zone |
| Web app hostname, any path | 302 to Cloudflare Access, as before |
| LINE hostname | webhook unsigned 401, device API 404, as before |
| Robot's status page after the app start | server `reachable`, "Waiting for a medication reminder from the server." |
| Proxy log | `POST /api/device/heartbeat 200` every 10 s; `GET /api/device/tasks/next?wait=25 204` after 25 s; clips 304 |
| Server database | the active device seen 1 s ago, app 0.17.3 |
| Microphone switch | the patient's switch is off on the Reachy card; the robot's microphone volume read 0 with 100 kept to restore, so the switch is applied through the door |

**Upload speed, robot on a phone hotspot (mobile data) -> Cloudflare -> laptop.** Frame-sized uploads with a made-up
key (the app reads the body, then answers 401; no landmark work), connections already open:

| Frames in flight | 8 KB frames | 16 KB frames |
|---|---|---|
| 1 (one at a time) | 176 ms each | 202 ms each (45 KB: 332 ms) |
| 3 (the robot app's limit, `MAX_FRAMES_IN_FLIGHT`) | 13.5 a second | 13.0 a second |
| 6 | 19.4 a second | 20.4 a second |
| 10 | 25.5 a second | not run |

So on this hotspot the stream would sit near 13 frames a second, just over the server's 12, with no room for the
landmark time or a slow moment. 15 or 20 frames a second through the door need more frames in flight (a robot app
change; the server ignores a frame that arrives after a newer one, so this needs its own check). A new connection
costs about 0.2 s more (TLS). On a home Wi-Fi the numbers will differ; not measured.

### A real reminder through the door (16 Nov 2026, 00:12-00:13 Taipei)

A demo dose was started for the paired test patient the way the Reachy card's "Demo dose" button does it
(`api_reachy._demo_dose`), and cleared again after 10 s the way the next press does (`_clear_demo_doses`).

| Step | What was seen |
|---|---|
| Task | queued, leased by the robot within 3 s through the door |
| Robot | WAKE, ANNOUNCE (it spoke the reminder), SEARCHING ("Looking for the patient") |
| Camera stream | `monitor/start` 200, then 640 frames answered 200 in about 75 s: **about 8.5 frames a second** |
| Robot's log | "server stream: 0.26 s between frames" and up to 0.35 s, again and again |
| After the task was aborted on the server | **the robot kept searching**: while it searches it sends no task status, so it does not learn that the task is gone (its search runs up to 10 minutes) |
| How it was stopped | the robot app's `POST /api/restart` on port 8042 ended the reminder; the daemon's `POST /api/move/play/goto_sleep` put the robot to rest (motors off). The app stayed running and linked |
| Left behind | nothing: no open task, no demo dose, no family request, no LINE message |

So the real stream is slower than the bare uploads above (8.5 against 13 a second): each frame also waits for the
landmark and identity work on the laptop. On this phone hotspot the stream through the door is **under the server's
12 frames a second**, with gaps over 0.25 s, so such a session is `degraded` and every dose goes to family. (The
active pairing has `auto_record` off, so doses go to family anyway.) The rate on a home Wi-Fi through the door, and on
the same network without the door, was not measured that night.

### A ten-minute search through the door, laptop off the hotspot (16 Nov 2026, 00:40-00:50 Taipei)

The laptop's Wi-Fi had left the phone hotspot, so robot and laptop shared no network and the robot could only be
watched from the server side (database, the proxy's log, the app's log). A demo dose was started as before.

| What | Seen |
|---|---|
| Task | leased and `searching` within 10 s |
| Camera stream | 7,689 frames answered 200 in about 593 s: **about 13 a second** on average; the heartbeat reported 10 to 14 (mostly 11 to 12) |
| Identity check on the server | ran all the time, `ov_faces=0 mp_faces=0`: no face in the picture, so nobody was found |
| Dose cleared on the server after 5 min 50 s | the robot kept searching, as on the first test |
| At the robot's 10-minute search limit | its status report got 409 (task already aborted), the stream stopped, and it went back to heartbeats and the task poll by itself |
| Family | no request and no LINE message |

So the link carries a whole 10-minute session without a break, at about 13 frames a second on this hotspot: around
the server's 12, not safely above it.

### Live chats with GPT-Live through the door (16 Nov 2026, 01:10-01:25 Taipei)

"Talk to Reachy now" was started from the server three times (`enqueue_reachy_task`, reason `checkin`), with the
user in front of the robot and the microphone switch on (the switch reached the robot through the door: volume 100).

| Chat | What happened |
|---|---|
| 1 | Patient verified in 10 s, WebSocket accepted, chat "ready". **GPT-Live never started**: three times the patient's voice came "not seen by the camera lately" (server: "GPT-Live stays paused"). A picture from the robot's camera showed why: the user sat too close and too high, only nose, mouth and chin were in the frame, and the picture was dark (mean brightness 31 of 255). Identity: 92 `mismatch` (`ov_faces=1 mp_faces=0`), 10 verified |
| 2 | After the user moved back: verified (face 130 to 177 px), GPT-Live started in 1,962 ms, 24 s billed, ended with a goodbye. Robot: 726 microphone frames sent, 0 underruns, buffer 0.3 s, 0 late fills. No tool |
| 3 | GPT-Live started in 1,667 ms, 63 s billed, goodbye. **Tools through the door:** `search_web` (run by the relay as a backstop) ok; `get_weather` ok in 4,070 ms; `describe_view` (the robot sends a camera picture over the WebSocket) ok in 3,485 ms. After-chat: `reason=ok` |

So the live chat's WebSocket, the microphone audio, GPT-Live's voice back to the robot and the agent tools all work
through Cloudflare from a phone hotspot. The camera-first rule depends on the patient's whole face being in the
robot's picture; a face cut off at the top is seen but never matched.

Between chats 1 and 2 the robot app's bridge started again (`[STARTUP]` at 01:21:06 Taipei); the same task was
picked up again. What restarted it is not known.

**Not run, and why:** a whole dose and the dose video to family (nobody stood in front of the robot during that test). The robot-side checks of speech-to-text and the WebSocket with the real key were not run either: without
a shared network there is no SSH to the robot.

## How it was opened (the owner, 16 Nov), and how to do it again

1. Cloudflare dashboard, the tunnel that serves the LINE hostname: add a public hostname (for example `robot.`) with
   service type **HTTP** and URL `line-webhook-proxy:8082`. **No** Cloudflare Access application on it, and no bot or
   challenge rule: a 403 made by Cloudflare looks to the robot like a withdrawn pairing and stops a running dose.
2. Turn on "Always Use HTTPS" for the zone.
3. From outside, with a made-up key, the answer must be the app's JSON 401:
   `curl -s -X POST -H "Authorization: Bearer rdv1.x" -H "Content-Type: application/json" -d "{}" https://<robot hostname>/api/device/heartbeat`
4. On the robot's settings page (`http://<robot>:8042`), set the server address to `https://<robot hostname>` (no
   port, no path). The saved pairing key stays.
5. Measure before relying on it: one `tasks/next?wait=25` (a 204 after about 25 s), one live chat, and one dose
   session, reading the Reachy card's landmark rate and the `degraded` flag.

To close it again: delete the hostname in the dashboard. The door then has no way in.

## What the review of 15 Nov found (8 agents: 4 readers, each checked by a second)

The key is strong and every route checks it:

- The key is a signed value around a random device id (122 random bits, HMAC signature); the server stores only its
  SHA-256 and checks the signature before any database read. Guessing it is not realistic.
- All 21 HTTP routes and the one WebSocket under `/api/device/` check it; port 8001 answers 404 for everything else.
- One patient's key never reaches another patient's data.

But these are open, and they matter once the door is public:

| Open point | Why it matters | State |
|---|---|---|
| The key never expires and is the only lock | A key copied once (the robot's settings file, a screenshot) works from anywhere until the robot is paired again. It can read the patient's name and medicines, send frames and speech as that patient, message family on LINE and spend OpenAI money | Not solved. A second lock a robot can use (a Cloudflare Access service token, two extra headers) needs a robot app change |
| The robot's own settings page (port 8042) has no login | Anyone on the robot's Wi-Fi can point the robot at another server; the robot then sends its key and its camera frames there. On a home network this was accepted; on a school network or a shared hotspot it is not | Not solved (robot app) |
| The robot accepts `http://` for any host | The key would cross the internet unencrypted if the hostname were typed with `http://` | Not solved (robot app); "Always Use HTTPS" is only a backstop |
| No log line for a refused key, and the app never sees the visitor's address | A second user of a key, or a flood, would not show in the app's log | Not built |
| The app reads a request's body before it checks the key | A stranger could make the single app process read large uploads | Covered at the door: key-shape filter, 2 MB limit, rate limit |
| A chat or a family message needs only a task id ever leased, not a running task | With a stolen key: lasting cost and LINE messages to family | Not built |
| The privacy notice | The robot notice says camera analysis and speech stay in "Your home, Taiwan". Through this door, frames and audio travel through Cloudflare, also when the robot is at home | **Release gate:** the owner decides the wording; both languages; a new notice version |
| No way without the internet | Today robot and laptop work on one Wi-Fi without internet. With the hostname as the robot's only address, an internet or Cloudflare outage stops the robot's reminders | Known limit of the design |
| The camera rate through Cloudflare | The robot keeps 3 frames in flight; above about 0.2 s per frame the rate falls under 15 fps, above 0.25 s under the server's 12 fps, and every dose goes to family | Not measured |
| `scripts/medcare-boot.ps1` | It rewrites `DEVICE_BIND` to the LAN address and points the robot back at `http://<LAN>:8001`. Not installed on this laptop today | Needs a tunnel mode before it is used again |
| A tunnel restart | It now also cuts the robot's stream and live chat for some seconds | Known |

**Recommendation recorded for the owner:** use the door for supervised tests with the test account. Before a real
patient's robot uses it: the second lock, the settings-page lock, the notice.

## Still stated elsewhere

These files still describe the robot as home-network only and have to follow if the door stays: `README.md`,
`docs/ARCHITECTURE.md`, `docs/DATA_FLOW.md`, `NEW_LAPTOP_SETUP.md`, `.env.example` (the `DEVICE_BIND` lines),
`scripts/medcare-boot.ps1`, `scripts/install-autostart.ps1`, `scripts/line-tunnel.ps1` (its header), and the robot
app's README and settings page (the example address).
