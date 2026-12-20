# The server: how changes get there

The server is a shared Linux computer, so MedCare runs in **our own rootless Docker**, under our own account. The shared
Docker, its containers and its ports are not ours: never install, restart or update anything there.
The server's address, user and keys are never written in this repository (it is public).

## How a change arrives

1. Push (or merge) to the branch `deploy`. Nothing else starts an update, so keep that branch protected.
2. GitHub (`.github/workflows/deploy.yml`) builds the image, runs every server test inside it and stores it as
   `ghcr.io/ferdinanzk/medcareplus:<commit>`. A second job, which cannot publish, runs the whole medicine flow with the
   robot app's code (one exact commit, named in that file: change it when the robots get a newer app). Only when both
   pass does a third job name that image `latest`.
3. At 04:10 Watchtower on the server takes a new `latest` and restarts the app. It updates the app only, never the
   database. It does not check whether a visit with the robot is running: that is why it runs at night.

Watchtower does not put the previous version back when a new one does not start; the alarm (below) tells the owner: then
go back (below), do not wait for the next night. Sooner than 04:10, with a check, when no visit is running: `docker compose pull app && docker compose up -d --wait app`. Do it
this way when a change needs a new value in `.env`.

**Not automatic:** `docker-compose*.yml`, `scripts/line-webhook/`, `scripts/backup/` and `.env`. After a change to one of
them: `git pull` in the server's folder, then
`docker compose up -d --build && docker compose restart line-webhook-proxy` (a plain `up -d` keeps the old files).

**To go back:** on GitHub's Actions page open an earlier run of "Build the server image" that is green in all three jobs,
set `MEDCARE_TAG=<that run's full commit id>` in `.env`, then `docker compose up -d --wait app`. Other commits have no
image, or one that failed its tests. To follow `latest` again: remove the line, then
`docker compose pull app && docker compose up -d --wait app`.
The versions before ArcFace (until 19 Dec 2026) know only the faces that were registered with them, and those after it only
the ones registered since: each has its own table, and neither touches the other's.

## The face model is not in the image

The image is public and the licence of ArcFace's file does not let us pass it on (non-commercial research only,
`models/face_recognition/arcface/SOURCE.md`). So the app gets it itself, from InsightFace's own release: after its start
it downloads 289 MB, checks the one file it needs (174 MB) and recognises people from then on, without a restart. It keeps
the file in the volume `medclips` (`/var/medcare/clips/arcface/`), so later updates do not download it again.

Until the file is there the app runs but **recognises nobody**: no face login, no medicine visit with the robot, no Intake
page. The log says so (`docker compose logs app | grep "faces:"`), and so does `/health` (`"face_recognition": false`).
When a download fails it tries again after 1, 2, 4 and so on up to 60 minutes. By hand, from a computer that has the file:
`docker compose exec app mkdir -p /var/medcare/clips/arcface`,
`docker compose cp w600k_r50.onnx app:/var/medcare/clips/arcface/`, then `docker compose restart app`, not during a visit.

## When something breaks

| What | What happens |
|---|---|
| the app stops | Docker starts it again, in seconds |
| the app hangs | `restart-helper` restarts it after about two minutes |
| the server, its network or the tunnel is down, or a new version does not start | the alarm, on another computer, asks the LINE address every minute and tells the owner on Telegram after three failures in a row |

The alarm only knows that the app answers, not that every reminder went out. Never run two copies of the app at once: the
pill watch, live chats and robot connections live in one copy's memory, and every copy runs all the timed jobs.

## The server's `.env`

The app's own settings, plus:

```
COMPOSE_FILE=docker-compose.yml:docker-compose.server.yml
COMPOSE_PROFILES=line
DOCKER_SOCK=/run/user/<our user id>/docker.sock
```

**The same as on the old server:** `SECRET_KEY`. With another one the saved AI keys cannot be read and every robot must be
paired again.

**Never the old server's values:**

| Name | Value here |
|---|---|
| `LINE_CHANNEL_ACCESS_TOKEN`, `LINE_CHANNEL_SECRET` | this server's bot |
| `CLOUDFLARE_TUNNEL_TOKEN` | this server's tunnel |
| `PUBLIC_BASE_URL` | `https://<LINE hostname>`, the same one as in the bot's webhook |
| `APP_LINK_URL`, `MEDCARE_FRONTEND_URL` | `https://<web hostname>` |
| `DEVICE_BIND`, `REACHY_ROBOT_HOST`, `REACHY_ROBOT_MAC` | leave out: no robot is on this server's network |
| `BACKUP_PASSPHRASE` | set one and keep a copy elsewhere, or the weekly backup fails |

`chmod 600 .env`: other people use this computer.

## The tunnel's routes

The server has its own Cloudflare tunnel. Its three routes, `http` and not `https`:

| For | Service URL | Cloudflare Access |
|---|---|---|
| LINE's webhook, dose videos, family's camera page | `http://door-proxy:8080` | no |
| the web app | `http://door-proxy:8081` | yes; without it registration, login and the paper reader are open to the internet |
| the robots | `http://door-proxy:8082` | no (the robot's key is the lock); keep this hostname out of the repository |

From another computer, after the start:

- `curl -s -o /dev/null -w "%{http_code}" -X POST https://<LINE hostname>/api/notify/webhook/line` must say 401: the
  request reached the app. 404: no such route. 502: the proxy or the app is down. 530: the tunnel is not connected.
- `https://<web hostname>/health` must say 302 (to Cloudflare's login). 200 means that the app is open to everybody.

## Looking at it

Portainer answers only on the server itself: `ssh -L 9000:127.0.0.1:9000 <server>`, then http://localhost:9000.
The first time: `docker compose restart portainer`, open the page within 5 minutes; the setup token it asks for is in
`docker compose logs portainer | grep setup_token | tail -1` (each start makes a new one).
Do not let Portainer deploy this project from git: on a change it removes and downloads the project's folder again, and
`ledger/` and `backups/` live in that folder.

## The LINE bot

- A bot has **one** webhook. Every other program that holds this bot's token goes on sending from it, but gets no codes,
  button presses or photos: take the token out there first. Never put it into another copy of this app:
  `scripts/line-tunnel.ps1` and `scripts/medcare-boot.ps1` there would move the webhook away from this server.
- A free LINE plan sends about 200 messages a month, counted per person. When they are used up, **every alert fails
  without a notice**, safety alerts too. Look at the LINE card in Settings every week.
- The web app shows the QR code of the bot named by `LINE_BOT` in `.github/workflows/deploy.yml`. A new bot: that one name,
  and its picture as `frontend_source/public/line-bot-qr-<name>.png`.
- "Sent" only means that LINE accepted a message. Somebody who has not added the bot never gets it, and LINE still says yes.

## The move from the old server

1. **Once, as our user** (done on 15 Dec 2026): `dockerd-rootless-setuptool.sh install`, and `loginctl enable-linger`, so it
   keeps running after logout and starts after a reboot. No admin rights needed.
2. No sign-in to GitHub is needed: the image is public (the owner's decision, 15 Dec 2026), and GitHub cannot make it
   private again. So nothing private may ever go into it: no key, no photo, no patient data.
3. Clone the branch `deploy` into our home folder, `chmod 700` the project folder, and write `.env`. Faces move with the
   database: do not copy the face photos here. `ss -ltn | grep ':9000 '` must show nothing, or set `PORTAINER_PORT` in
   `.env`. `docker compose pull --ignore-buildable` now saves time later.
4. **On the old server,** not near a dose time. `SELECT count(*) FROM dose_confirmation WHERE resolution IS NULL;` must
   give 0: buttons in the old bot's chat stop working. Then `scripts\install-autostart.ps1 -Uninstall` where that was
   installed (it starts everything again within 5 minutes), and
   `docker compose --profile line stop app line-tunnel line-webhook-proxy`. Two running servers send every reminder twice.
   From now on no `docker compose up`, `rebuild-app.ps1` or `line-tunnel.ps1` there.
5. **The final copy.** On the old server (never with `>` in PowerShell, which breaks the file):
   ```
   docker compose exec -T postgres pg_dump -U medai -d medcareai2 -Fc -f /tmp/final.dump
   docker compose cp postgres:/tmp/final.dump backups/final.dump
   ```
   (`backups/` is ignored by git; the project folder itself belongs to a public repository.) Copy that file and `ledger/`
   to the same places on the server. There, **before the app's first start**:
   ```
   mkdir -p backups ledger
   docker compose up -d --wait postgres
   docker compose cp backups/final.dump postgres:/tmp/final.dump
   docker compose exec -T postgres pg_restore -U medai -d medcareai2 --exit-on-error --single-transaction /tmp/final.dump
   docker compose exec -T postgres psql -U medai -d medcareai2 -c 'SELECT count(*) FROM "user"'
   ```
   The last number must be the same as on the old server.
   If the app had already started once, empty the database first (see "Restore a backup").
6. **Still before the app's first start,** `docker compose exec postgres psql -U medai -d medcareai2`:
   ```sql
   -- Only for data from before 15 Dec 2026: 0 meant "off" and now means "at the dose's time". Not in sql/init.sql on
   -- purpose: where the new version already ran, somebody may have chosen 0.
   UPDATE notification_settings SET remind_before_minutes = -1 WHERE remind_before_minutes = 0;
   -- Only when the LINE bot changes: nothing old goes out late, and nobody looks linked who is not.
   UPDATE notification_outbox SET status = 'cancelled', last_error = 'line_bot_changed'
     WHERE status IN ('queued', 'sending', 'failed');
   UPDATE family_contacts SET line_id = NULL, verified = FALSE WHERE line_id IS NOT NULL;
   UPDATE "user" SET line_id = NULL WHERE line_id IS NOT NULL;
   ```
   With the same bot, instead of the last three: cancel only outbox rows older than an hour
   (`AND created_at < NOW() - INTERVAL '1 hour'`).
7. `docker compose up -d`, read the `[STARTUP]` lines of `docker compose logs app`, and make the two checks under "The
   tunnel's routes". `[STARTUP] line: OK` only means that a token is set.
8. **LINE.** In the LINE Developers Console, the bot's channel, Messaging API: webhook URL
   `https://<LINE hostname>/api/notify/webhook/line`, Verify must say Success (401: the secret is another bot's), and
   "Use webhook" on.
9. **Link everybody again when the bot changed,** the patient too (a contact with the role of the patient). Each person adds
   the bot with the QR code, the patient's Family page gives a code, the person sends it to the bot, and then "Send test":
   ask whether it arrived on that phone. **Until then no reminder and no alert reaches that person.**
10. **Each robot:** first the app version named in `deploy.yml`, then on its settings page (port 8042) the server address
    `https://<robot hostname>`, the key field left empty. The Reachy card must say Online.
11. LINE medicine reminders that an admin paused on the old server stay paused (an amber strip in the web app). To switch
    them on: the admin's account number in `ADMIN_USER_IDS`, `docker compose up -d app`, then the LINE card in Settings.

12. When this server has made its own first backup (`backups/nightly/`): delete `backups/final.dump` on both computers and `/tmp/final.dump` in both postgres containers
    (`docker compose exec postgres rm -f /tmp/final.dump`).

## Restore a backup

`scripts/restore.ps1` is for Windows only. On the server:

```
docker compose stop app backup
docker compose exec -T postgres dropdb -U medai --force medcareai2
docker compose exec -T postgres createdb -U medai medcareai2
docker compose cp backups/nightly/<date>/database.dump postgres:/tmp/r.dump
docker compose exec -T postgres pg_restore -U medai -d medcareai2 --exit-on-error --single-transaction /tmp/r.dump
docker compose run --rm --no-deps app python -m app.ops.replay_ledger /ledger/deletion_ledger.jsonl
docker compose up -d
```

Never start the app before `replay_ledger`: it deletes again what people had deleted after that backup.

The backups are on the same computer as the data: copy `backups/weekly/*.gpg` and `ledger/` somewhere else every week.

**Back to the old server** after real use began: it needs a fresh dump and the ledger from here, and this version's image
there. The version of 30 Nov may not start on the newer data.
