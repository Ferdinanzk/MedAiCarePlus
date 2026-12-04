"""The tunnel's proxy (scripts/line-webhook/nginx.conf) has three doors: 8080 for LINE (the webhook, dose-video
links and the family call page with its WebSocket, plus the opt-in remote-device include), since 15 Nov 2026 8081
for the web app on phones, and since 15 Nov 2026 8082 for the robot (the device API only, to the app's device port).
These checks read the file; nginx itself is not run."""

import re
from pathlib import Path

CONF = (Path(__file__).resolve().parent.parent / "scripts" / "line-webhook" / "nginx.conf").read_text(encoding="utf-8")


def _servers():
    """Each `server { ... }` block of the file, keyed by its listen port."""
    blocks = {}
    for match in re.finditer(r"^server \{\n(.*?)^\}", CONF, re.S | re.M):
        body = match.group(1)
        blocks[re.search(r"listen (\d+);", body).group(1)] = body
    return blocks


def test_the_line_door_still_forwards_only_the_webhook_the_video_links_and_the_family_call():
    line = _servers()["8080"]
    locations = re.findall(r"^\s*location (.+) \{$", line, re.M)
    assert locations == ["= /api/notify/webhook/line",
                         '~ "^/api/media/line/[A-Za-z0-9_-]{43}\\.(mp4|jpg)$"',
                         '~ "^/call/[A-Za-z0-9_-]{43}$"',                # family call page (app/routers/family_call.py)
                         '~ "^/api/call/[A-Za-z0-9_-]{43}/ws$"', "/"]   # and its WebSocket
    assert re.search(r"location / \{\s*return 404;\s*\}", line)       # everything else stays closed
    assert "client_max_body_size 256k;" in line
    # The robot's path on this hostname is opt-in: empty unless remote-device/device.conf exists.
    assert "include /etc/nginx/remote-device/*.conf;" in line


def test_the_web_door_is_its_own_port_and_never_the_device_port():
    servers = _servers()
    assert sorted(servers) == ["8080", "8081", "8082"]
    web = servers["8081"]
    assert "server_name" not in web                                    # no hostname in a public repository
    # 8080: webhook, video links, call page, call WebSocket; 8081: the web app.
    assert re.findall(r"set \$app_upstream (\S+);", CONF) == ["http://app:8000;".rstrip(";")] * 5
    for port in ("8080", "8081"):                                      # only the robot's door may name the robot's port
        code = re.sub(r"#.*", "", servers[port])
        assert "8001" not in code and "$device_upstream" not in code


def test_the_web_door_refuses_the_robot_api_and_the_api_description_pages():
    web = _servers()["8081"]
    assert re.search(r"location \^~ /api/device/ \{\s*return 404;\s*\}", web)
    docs = re.search(r"location ~ (\S+) \{\s*return 404;\s*\}", web).group(1)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert re.match(docs, path)
    for path in ("/docs/x", "/dashboard", "/api/line-drafts", "/scan"):
        assert not re.match(docs, path)


def test_the_web_door_takes_photos_and_tells_the_app_it_is_https():
    web = _servers()["8081"]
    assert "client_max_body_size 25m;" in web                          # 5 face frames of 2 MB, or a prescription photo
    assert "proxy_set_header X-Forwarded-Proto https;" in web
    assert "proxy_set_header Host $host;" in web
    assert re.search(r"proxy_read_timeout 120s;", web)                 # the OCR's 45 s fits


# ── the robot's door (8082) ──
def _robot():
    return _servers()["8082"]


def test_the_robot_door_forwards_only_the_device_api_and_only_to_the_device_port():
    robot = _robot()
    code = re.sub(r"#.*", "", robot)
    assert "server_name" not in robot                                  # no hostname in a public repository
    locations = re.findall(r"^\s*location (.+) \{$", robot, re.M)
    assert locations == ["= /api/device/conversations/live", "^~ /api/device/", "/"]
    assert re.search(r"location / \{\s*return 404;\s*\}", robot)       # the web app, the docs, /health: all closed
    assert re.findall(r"set \$device_upstream (\S+);", robot) == ["http://app:8001"] * 2
    assert "app:8000" not in code and "$app_upstream" not in code      # never the web app's port


def test_the_robot_door_turns_away_a_call_without_a_robot_key_before_the_app_reads_it():
    robot = _robot()
    match = re.search(r'if \(\$http_authorization !~\* "(.+?)"\) \{\s*return 401;\s*\}', robot)
    assert match, "no key filter"
    assert match.start() < robot.index("location ")                    # for the whole server, WebSocket included
    shape = match.group(1)
    assert re.match(shape, "Bearer rdv1.abc", re.I) and re.match(shape, "bearer rdv1.abc", re.I)
    for header in ("", "Bearer abc", "Basic rdv1.abc", "rdv1.abc"):
        assert not re.match(shape, header, re.I)


def test_the_robot_door_takes_one_camera_frame_and_no_more():
    robot = _robot()
    assert "client_max_body_size 2m;" in robot                         # api_device.MAX_FRAME_BYTES is 1 MB, plus its fields
    assert "proxy_request_buffering off;" not in robot                 # the app only ever sees a whole request


def test_the_robot_door_keeps_the_long_poll_and_the_live_chat_open():
    robot = _robot()
    live, rest = robot.split("location ^~ /api/device/", 1)
    live = live[live.index("location = /api/device/conversations/live"):]
    rest = rest[:rest.index("location / {")]
    for block in (live, rest):
        assert "proxy_http_version 1.1;" in block and "proxy_set_header Host $host;" in block
    assert "proxy_set_header Upgrade $http_upgrade;" in live           # the live chat is a WebSocket
    assert "proxy_set_header Connection $connection_upgrade;" in live
    poll = int(re.search(r"proxy_read_timeout (\d+)s;", rest).group(1))
    assert poll >= 60                                                  # tasks/next waits 25 s, the robot 35 s
    assert int(re.search(r"proxy_read_timeout (\d+)s;", live).group(1)) >= 60   # WebSocket pings come every 20 s


def test_the_robot_door_limits_one_caller_without_slowing_the_camera_stream():
    zone = re.search(r"^limit_req_zone (\S+) zone=robot_door:\S+ rate=(\d+)r/s;", CONF, re.M)
    assert zone and zone.group(1) == "$http_cf_connecting_ip"          # the visitor's address, as Cloudflare gives it
    assert int(zone.group(2)) >= 40                                    # 20 frames a second and the other calls fit twice
    robot = _robot()
    assert re.search(r"limit_req zone=robot_door burst=\d+ nodelay;", robot)
    for port in ("8080", "8081"):
        assert "limit_req" not in _servers()[port]                     # the other doors are as they were
