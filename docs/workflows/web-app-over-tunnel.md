# The web app over the tunnel

Built 15 Nov 2026 on branch `version-4-competition` (not committed when this was written; the last commit is
`9885044`). It builds on the stable LINE tunnel of 8 Nov ([line-tunnel.md](line-tunnel.md)) and is what the LINE
medicine-photo session of 14 Nov ([line-medicine-photo.md](line-medicine-photo.md)) uses for its 「打開 App」 button.
Line numbers below are from the working tree of 15 Nov.

## What it does

The web app runs on one laptop at home. Before 15 Nov it could only be opened on the same Wi-Fi, over plain `http`,
and a phone's browser refuses to open the camera on a plain `http` page, so face login and the Scan camera did not
work on a phone. Now the Cloudflare tunnel that already carries LINE's webhook has a second hostname,
`medcareplus.ferexpro.my.id`, that leads to the whole web app. It gives the app a fixed `https` address that works
from any network. Cloudflare Access (part of "Zero Trust") stands in front of it: a visitor first proves an allowed
email address with a one-time code, and only then sees the app's own login page. The LINE hostname is unchanged: it
still reaches only the webhook and the dose-video links. The robot's port (8001) is not part of this door. Since
15 Nov 2026 the proxy has a third door for the robot (port 8082), built as a trial and without a hostname so
far: [robot-over-tunnel.md](robot-over-tunnel.md).

## The flow

1. **The phone opens `https://medcareplus.ferexpro.my.id`**, typed by hand or through the 「打開 App Open the app」
   button that LINE sends after 「修改 Change items」 (`app/services/line_photo.py:224`).
2. **Cloudflare Access checks the visitor first.** With no Access session in that browser, Cloudflare answers 302
   to its own login page. The visitor types an email address and presses "Send login code". Cloudflare sends a code
   only when an Access policy allows that address; the code is valid for 10 minutes. After the code, Cloudflare
   sets its session cookie and sends the browser back to the address it wanted.
3. **Cloudflare sends the request into the tunnel.** The tunnel's route for this hostname is
   `http://line-webhook-proxy:8081`: plain `http`, the proxy's name inside Docker, port 8081.
4. **The tunnel program (`cloudflared`, the `line-tunnel` container) hands it to the proxy.** Both run in the same
   Docker network on the laptop, which is why the route uses the container's name and not `localhost` or the
   laptop's IP address.
5. **The proxy's second server (port 8081) forwards it to the app's public port** (`http://app:8000`,
   `scripts/line-webhook/nginx.conf:41-68`). It refuses `/api/device/*` (the robot's API) and `/docs`, `/redoc`,
   `/openapi.json` (the API's description pages) with 404, accepts uploads up to 25 MB and waits up to 120 s for an
   answer.
6. **The app answers as on the home network.** The app's own login (face or email and password), its consent
   check and every route work as before; the app does not know about Cloudflare Access.
7. **A link to a LINE list survives the logins.** 「打開 App」 opens `/scan?line=<list id>`. A browser that is not
   logged in to the app is sent to the app's login page and then to the dashboard, and the address is lost on the
   way. So the app keeps the wanted list id for that browser session when it loads
   (`frontend_source/src/App.tsx:30`, `rememberWantedLineDraft` in `frontend_source/src/lib/line-drafts.ts:40`),
   and the dashboard's pop-up then offers that list.

## Diagram

```mermaid
flowchart TD
    P["Phone or other computer"] -->|"https://medcareplus.ferexpro.my.id"| A{"Cloudflare Access:<br/>session for an allowed email?"}
    A -- no --> O["Access login page:<br/>email, then a one-time code"]
    O --> A
    A -- yes --> T["Cloudflare tunnel route:<br/>http://line-webhook-proxy:8081"]
    T --> C["cloudflared container (line-tunnel)<br/>on the laptop"]
    C --> N{"nginx, server on port 8081"}
    N -- "/api/device/*, /docs, /redoc, /openapi.json" --> X["404"]
    N -- everything else --> APP["app:8000, the web app<br/>(its own login and consent)"]
    L["LINE's servers"] -->|"https://line.ferexpro.my.id"| T2["route: http://line-webhook-proxy:8080"]
    T2 --> C
    C --> N2{"nginx, server on port 8080"}
    N2 -- "webhook, dose-video links" --> APP
    N2 -- everything else --> X
    R["Reachy Mini"] -->|"home network only, port 8001"| DEV["app:8001, the robot's API<br/>(never in the tunnel)"]
```

## The code that runs it

### The proxy's second server (`scripts/line-webhook/nginx.conf:35-73`)

```nginx
# The web app for phones (15 Nov 2026), on a port of its own. Nothing reaches it unless the Cloudflare tunnel has a
# second hostname whose route is http://line-webhook-proxy:8081; the LINE hostname above keeps its route to 8080 and
# still reaches only the webhook and the dose-video links. Phones need https for the camera (face login, Scan), and
# LINE's "Open the app" button needs an address that works on any network (APP_LINK_URL). It forwards to the app's
# public port only, never the robot's device port (8001). Put Cloudflare Access in front of that hostname: without
# it the login page, registration and the OCR are open to the whole internet.
server {
    listen 8081;
    server_tokens off;
    client_max_body_size 25m;   # five face-login frames, or one prescription photo
    resolver 127.0.0.11 valid=10s ipv6=off;

    # The robot's API is not for the internet (the app answers 404 for it on this port too).
    location ^~ /api/device/ {
        return 404;
    }

    # The API's own description pages.
    location ~ ^/(docs|redoc|openapi\.json)$ {
        return 404;
    }

    location / {
        set $app_upstream http://app:8000;
        proxy_pass $app_upstream;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_read_timeout 120s;   # the OCR can take 45 s
    }
}

map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      '';
}
```

The first server in the same file (port 8080, lines 2-33) is unchanged. The two are told apart by port, not by
hostname, so no hostname is written in the file. The app itself already answers 404 for `/api/device/*` on port
8000 (`app/main.py`, the port rule); the proxy's rule is a second guard. `set $app_upstream` with the `resolver`
line makes nginx look the app up again at each request, so a recreated app container is found without restarting
the proxy.

A change to this file reaches the running proxy with a reload, which does not drop connections:

```powershell
docker compose -p medcareai2 exec -T line-webhook-proxy nginx -t          # syntax check first
docker compose -p medcareai2 exec -T line-webhook-proxy nginx -s reload
```

### The compose file names both doors (`docker-compose.yml:56-63`)

```yaml
  # The tunnel's proxy. Opt-in: scripts/line-tunnel.ps1. The tunnel reaches only this proxy, which has two doors:
  # - port 8080, for the LINE hostname: only POST /api/notify/webhook/line (signed by LINE; the app verifies
  #   X-Line-Signature) and GET of dose-video links (/api/media/line/<43-character token>.mp4|.jpg);
  # - port 8081 (15 Nov 2026), for the web app on phones over https: the whole app except the robot's API and the
  #   API description pages. Nothing reaches it until the tunnel gets a second hostname routed to
  #   http://line-webhook-proxy:8081; put Cloudflare Access in front of that hostname.
  # Without that second hostname the rest of the app stays on the LAN.
  line-webhook-proxy:
```

The proxy publishes no port on the laptop. Only containers in the same Docker network can reach it, so port 8081
is unreachable from outside until the tunnel route exists.

### The app's link to itself (`app/config.py:118-119`, `app/services/line_photo.py:218-232`)

```python
_app_link = os.getenv("APP_LINK_URL", "").strip().rstrip("/")
APP_LINK_URL = _app_link if _app_link.startswith(("https://", "http://")) else ""
```

```python
def change_messages(draft_id: str) -> list[dict]:
    """The answer to Change items: go to the app. With APP_LINK_URL set, a button opens this list there."""
    messages = [_text(CHANGE_TEXT)]
    if APP_LINK_URL:
        messages.append({"type": "template", "altText": OPEN_APP_TEXT, "template": {
            "type": "buttons", "text": OPEN_APP_TEXT,
            "actions": [{"type": "uri", "label": OPEN_APP_LABEL, "uri": change_link(draft_id)}]}})
    return messages
```

`.env` has `APP_LINK_URL=https://medcareplus.ferexpro.my.id` since 15 Nov. The app reads it only at start. With it
set, the answer to 「修改 Change items」 has the 「打開 App Open the app」 button, and a Save all that leaves
medicines out ends with `<APP_LINK_URL>/scan`.

## Settings

| Setting | Where | Value on 15 Nov | What it does |
|---|---|---|---|
| Tunnel route for the app | Cloudflare dashboard, the tunnel's published application routes | `medcareplus.ferexpro.my.id` to `http://line-webhook-proxy:8081` | Sends the app hostname to the proxy's second server. Cloudflare creates the DNS record (a CNAME to the tunnel). |
| Tunnel route for LINE | same place | `line.ferexpro.my.id` to `http://line-webhook-proxy:8080` | Unchanged. See [line-tunnel.md](line-tunnel.md). |
| One-time PIN | Cloudflare dashboard, Zero Trust, Integrations, Identity providers | added | Lets Access send login codes by email. A new Zero Trust organization has only the "Cloudflare" login method, which lets in members of the Cloudflare account only. |
| Access application | Cloudflare dashboard, Zero Trust, Access, Applications | self-hosted, hostname `medcareplus.ferexpro.my.id`, login method One-time PIN | Puts the Access login in front of every path of the hostname. |
| Access policy | inside that application | Allow, Emails: the addresses that may open the app | Who gets a code. The addresses are kept in the dashboard only, not in this repository. |
| `APP_LINK_URL` | `.env` | `https://medcareplus.ferexpro.my.id` | The address in LINE's 「打開 App」 button. Empty: the answer has no button. |
| `CLOUDFLARE_TUNNEL_TOKEN` | `.env` | secret | Unchanged: one tunnel carries both hostnames. Never print or commit it. |

## Set it up again (a new domain, a new Cloudflare account, another laptop)

1. **The laptop side** is in the repository: `scripts/line-webhook/nginx.conf` and `docker-compose.yml`. Start the
   tunnel and its proxy as in [line-tunnel.md](line-tunnel.md) (`.\scripts\line-tunnel.ps1`).
2. **Add the route.** Cloudflare dashboard: Zero Trust, Networks, Tunnels, open the tunnel, published application
   routes, add. Subdomain and domain of your choice; service type **HTTP**; URL **`line-webhook-proxy:8081`**. Not
   `https` (Cloudflare adds the https outside; the proxy speaks plain http, so HTTPS here gives an error page), and
   not `localhost` or the laptop's address. Leave the LINE route as it is.
3. **Switch on email codes.** Zero Trust, Integrations, Identity providers, add new identity provider, One-time
   PIN. Without this step the Access login page shows only "Sign in with: Cloudflare" and the message "Cloudflare
   sign-in is restricted to members of the account", and every other address is refused (seen on 15 Nov).
4. **Add the Access application.** Zero Trust, Access, Applications, add, self-hosted. Hostname: the app
   hostname. Login methods: One-time PIN. Policy: Allow, Emails: each address that may open the app (or a rule
   for a whole email domain). A longer session length means a phone is asked for a code less often.
5. **Check from outside** (next section). Do not rely on the app being hidden: a new hostname shows up in public
   certificate logs within minutes.
6. **Tell the app its address.** Put `APP_LINK_URL=https://<app hostname>` in `.env` and recreate the app
   (`.\scripts\rebuild-app.ps1`, only while no dose session runs; see "Restarting the app" below).

Cloudflare's dashboard menu names change from time to time. Its own pages:
[One-time PIN login](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/),
[Access policies](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/).

## How to check it

**Automated** (in a throwaway app container, as the other backend tests): `tests/test_web_proxy_conf.py` reads
`nginx.conf` and checks that the LINE server still forwards only its two paths, that the web server is its own
port with no hostname and never the robot's port, that it refuses the robot's API and the description pages, and
that it takes photos and marks the request as https. nginx itself is not run by the tests.

**From inside the proxy** (no Cloudflare involved):

```powershell
docker compose -p medcareai2 exec -T line-webhook-proxy wget -q -S -O /dev/null http://127.0.0.1:8081/health
docker compose -p medcareai2 exec -T line-webhook-proxy wget -q -S -O /dev/null http://127.0.0.1:8081/api/device/heartbeat
docker compose -p medcareai2 exec -T line-webhook-proxy wget -q -S -O /dev/null http://127.0.0.1:8080/health
```

Expected on 15 Nov: 200, 404, 404. Also 200 for `/` and `/scan`, 401 for `/api/line-drafts` (no app login), and
404 for `/docs` and `/openapi.json` on 8081.

**From outside** (any computer; `-D -` prints the answer's headers):

```powershell
curl.exe -s -D - -o NUL https://medcareplus.ferexpro.my.id/health
curl.exe -s -o NUL -w "%{http_code}`n" -X POST -H "Content-Type: application/json" -d "{}" https://line.ferexpro.my.id/api/notify/webhook/line
curl.exe -s -o NUL -w "%{http_code}`n" https://line.ferexpro.my.id/health
```

- With Access on, the first answers **302** with a `Location` on `<team>.cloudflareaccess.com`, for every path
  (checked on 15 Nov for `/`, `/health`, `/scan`, `/api/line-drafts`, `/api/auth/email-login` and
  `/api/device/heartbeat`). **A 200 here means the app is open to the internet:** fix the Access application
  before anything else.
- The second answers 401 (the app refuses a webhook call without LINE's signature) and the third 404: the LINE
  hostname is as before.

**On a phone:** open the address, enter an allowed email, type the code, then log in to the app. The user did
this on 15 Nov and confirmed it works.

## What Cloudflare Access protects, and what it does not

Without Access, anyone who finds the address reaches the app's login and registration pages. On 15 Nov that would
have meant: anyone can register an account and use the scan (the server's Gemini key and quota), the app has no
limit on login attempts, and face login does not yet refuse a photo of a face (`FACE_LIVENESS_MODE` is `log`).
Access closes all three for strangers, because nothing reaches the app without an allowed email's code.

Access does not replace the app's own login or consent, and it does not cover the LINE hostname (LINE's servers
cannot log in; the webhook is protected by LINE's signature and the video links by their private tokens).

If Access is ever switched off for a demo, harden the public door first: block registration on port 8081 (it
stays possible on the home network), add a limit on login attempts, and measure the liveness threshold before
setting `FACE_LIVENESS_MODE=block`. None of that is built.

## Adding a person

Each tester, patient or family member needs their email address in the Access policy before they can open the
address (Zero Trust, Access, Applications, the application, its policy, add the address). Their first visit from a
new browser asks for a code. LINE's own in-app browser keeps its own session, separate from the phone's browser.

## Restarting the app

`APP_LINK_URL` is read at start, so changing it needs the app recreated. On 14 and 15 Nov that failed at first:
`.env` has `DEVICE_BIND` set to a LAN address the laptop no longer had (it had moved to another Wi-Fi), so Docker
could not publish the robot's port and the new container did not start. The app was down for about a minute on
14 Nov until it was started with a one-time override in the shell, which leaves `.env` as it is:

```bash
DEVICE_BIND=127.0.0.1 docker compose -p medcareai2 up -d --no-build app
```

With that override the robot's port listens on the laptop only, so the robot cannot reach the server. Before any
restart, compare `ipconfig` with `DEVICE_BIND` in `.env`. Changing `DEVICE_BIND` is the user's decision.

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| Access page: "Cloudflare sign-in is restricted to members of the account", only a "Cloudflare" button | The One-time PIN login method is not added, or not ticked on the application | Steps 3 and 4 of the setup |
| Access page says a code was sent, but none arrives | The address is not in the policy (Cloudflare shows the same message either way) | Add the address to the policy |
| The address answers 200 from outside without a login page | No Access application covers the hostname | Step 4 of the setup; check the hostname is exactly the app's |
| "Bad gateway" or an error page from Cloudflare | The route's service is HTTPS, or the name or port is wrong, or the proxy is down | Route must be HTTP `line-webhook-proxy:8081`; `docker compose -p medcareai2 ps` |
| The address does not open on the laptop itself right after the route was made | The laptop asked for the name before it existed and remembered "not found" | Wait a few minutes, or `ipconfig /flushdns`; phones are not affected |
| The app's camera does not open on a phone | The page was opened over plain `http` on the home network | Use the `https` address |
| The dashboard shows no pop-up after 「打開 App」 | The list was already saved, discarded or expired; the Scan page says so when its link is opened | Send the photo again |

## Not done

- The robot still needs the home network: its port (8001) is not in the tunnel, on purpose. How the robot should
  reach the laptop when their networks differ (a fixed LAN address, or a private network such as Tailscale) is
  open; the user has not chosen.
- No limit on login attempts and no block on registration at the public door; Access is the only guard there.
- semgrep was not run (it is not installed on this PC).
- Nothing of this is committed or pushed yet.
