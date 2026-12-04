# Reachy server connection across Wi-Fi networks

Reachy can keep its paired server address when it moves to a different network.
The robot and server both need internet access; the laptop must remain on, with
Docker and its Cloudflare connector running. A network interruption can end an
active voice session; task polling and heartbeats retry after connectivity returns.
Wi-Fi passwords and captive portal sign-in must still be supplied for each network.

The laptop connector defaults to HTTP/2 (TCP), controlled by
`CLOUDFLARE_TUNNEL_PROTOCOL`. Its network must allow outbound TCP port 7844 to
Cloudflare; selecting `auto` also allows QUIC over UDP port 7844. A network that
blocks both cannot carry the tunnel even when ordinary HTTPS browsing works.
See [Cloudflare's tunnel connection parameters](https://developers.cloudflare.com/tunnel/reference/run-parameters/).

## Current deployment

- Robot server address: `https://your-tunnel.example.com`.
- HTTPS `/api/device/*` goes through the existing tunnel to the family proxy,
  then to `app:8001` inside Docker. Live voice and family calls use WSS on the same path.
- The robot's saved pairing key authenticates HTTP and WebSocket requests. The
  backend continues checking signature, stored key hash, revocation and consent.
- Other browser APIs remain on `app:8000`; `DevicePortIsolation` still rejects
  device requests on that port. No additional public host port is opened.
- The host's device port binds to `127.0.0.1:8001`, so it does not depend on the laptop's Wi-Fi IP.

## Enable on another deployment

1. Publish an HTTPS hostname routed to the Compose service `line-webhook-proxy:8080`.
2. Copy `scripts/line-webhook/remote-device/device.conf.example` to `device.conf`
   in the same directory. The active file is ignored by Git; it is disabled by default.
3. In the ignored `.env`, set `REACHY_REMOTE_SERVER_URL=https://<that-hostname>`
   and `DEVICE_BIND=127.0.0.1`. Keep the origin device port off public host interfaces.
4. Recreate the proxy to apply its directory mount, and recreate the idle app to
   apply the bind change. Validate nginx configuration before enabling the route.
5. Save that HTTPS origin as Reachy's `app_url`, retaining its existing pairing key.

The boot script preserves this remote address and loopback bind. Its local robot
discovery is optional in remote mode: a robot on another Wi-Fi reconnects on its own.
The robot's existing startup timer starts its app about 25 seconds after boot and
checks it every two minutes. The laptop startup/reconcile tasks keep Docker and
the tunnel running while the Windows user session is signed in.

Do not put a browser login challenge on the device path: the robot sends its
pairing key, not a browser session. Browser-only robot administration hostnames
should have their own access policy.

## Roll back to LAN mode

Clear `REACHY_REMOTE_SERVER_URL`, archive the active `device.conf` outside the
mounted directory, and reload nginx. Set `DEVICE_BIND` and Reachy's `app_url` to
the reachable LAN addresses. Changes to the device bind require an idle app recreate.
