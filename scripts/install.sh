#!/usr/bin/env bash
# The one safe way to put a change live (4 Dec 2026, so that a small change stops breaking something else).
#
#   bash C:/medcareai/MedAiCarePlus/scripts/install.sh server             test everything, then install the server
#   bash C:/medcareai/MedAiCarePlus/scripts/install.sh robot --watching   the same for the app on the robot
#   ... --check    run every test and check, install nothing
#
# It installs only committed code of branch `live`, refuses when any test fails or a visit is running, and puts the
# previous version back when the new one does not start. --watching says that a person is next to the robot: its app
# restarts and it may move.
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export ROBOT_DIR="${ROBOT_DIR:-C:/medcareai/medcare-reachy-current}"
rrun="${ROBOT_RUN:-C:/medcareai/notes/2026-12-01-fps-test/rrun.py}"   # runs a command on the robot (kept outside git)
base_commit=b977008   # the code whose packages and models are in image medcareai2-app:base (since 19 Dec 2026 with the ArcFace file: models/face_recognition/arcface/SOURCE.md)
what="${1:-}"
check=no watching=no
for option in "${@:2}"; do
    case "$option" in
        --check) check=yes ;;
        --watching) watching=yes ;;
        *) echo "unknown option $option"; exit 2 ;;
    esac
done

stop() { echo; echo "NOT INSTALLED: $*"; exit 1; }
step() { echo; echo "== $*"; }

committed() { # folder, paths...: only committed code of branch live is ever installed
    local folder="$1"; shift
    [[ "$(git -C "$folder" branch --show-current)" == live ]] || stop "$folder is not on branch live"
    local changed; changed="$(git -C "$folder" status --porcelain -- "$@" 2>/dev/null)"
    [[ -z "$changed" ]] || stop "commit these changes in $folder first:"$'\n'"$changed"
}

whole_flow() {
    step "The whole medicine flow, server and robot app together (1 min)"
    bash "$root/scripts/whole-flow-test.sh" 2>&1 | tail -n 12
}

server_tests() {
    step "All server tests (5 min)"
    local name="medtest-full-$$" mount; mount="$(cygpath -m "$root")"
    docker network create "$name" >/dev/null
    docker run -d --rm --name "$name-pg" --network "$name" --memory 300m -e POSTGRES_PASSWORD=x -e POSTGRES_DB=t \
        postgres:16-alpine >/dev/null
    for _ in $(seq 60); do
        docker exec "$name-pg" psql -U postgres -d t -h 127.0.0.1 -c 'select 1' >/dev/null 2>&1 && break
        sleep 1
    done
    docker exec -i "$name-pg" psql -U postgres -d t -q <"$root/sql/init.sql" >/dev/null 2>&1
    local result=0
    MSYS_NO_PATHCONV=1 docker run --rm --network "$name" --memory 1500m -e RUN_DEMO_DB_TESTS=1 \
        -e "DATABASE_URL=postgresql://postgres:x@$name-pg:5432/t" -e ARCFACE_MODEL_PATH=/models/face_recognition/arcface/w600k_r50.onnx \
        -v "$mount:/src" -w /src --entrypoint sh \
        medcareai2-app:base -c 'pip install -q pytest httpx 2>/dev/null; python -m pytest tests -q -p no:cacheprovider 2>&1 | grep -E "^(FAILED|ERROR) |passed|failed"; exit ${PIPESTATUS:-0}' \
        | tee /tmp/medcare-install-tests.txt || result=$?
    docker rm -f "$name-pg" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
    grep -qE '[0-9]+ passed' /tmp/medcare-install-tests.txt || return 1
    ! grep -qE '^(FAILED|ERROR) |[0-9]+ (failed|error)' /tmp/medcare-install-tests.txt
}

busy_server() { # what would be interrupted, or nothing
    docker exec medcareai2-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<'SQL'
SELECT 'a robot visit' FROM reachy_task WHERE status IN ('leased','searching','in_progress') AND expires_at > NOW()
UNION SELECT 'a chat' FROM conversation WHERE ended_at IS NULL AND started_at > NOW() - INTERVAL '2 hours'
UNION SELECT 'a dose waiting for family''s answer' FROM dose_confirmation WHERE resolution IS NULL;
SQL
}

only_old_face() { # how many active accounts could log in only with their face as the replaced face recognition knew it
    local sql
    sql="$(MSYS_NO_PATHCONV=1 docker run --rm -v "$(cygpath -m "$root")/app:/app/app:ro" --entrypoint python \
        medcareai2-app:base -c 'from app.services import face_vectors; print(face_vectors.LOCKED_OUT_SQL)')" || return 1
    # Before ArcFace's first start the database has no arcface_vector: an empty temporary one, searched last, stands in.
    docker exec -i medcareai2-postgres-1 sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1' \
        <<<"SET search_path = public, pg_temp; CREATE TEMP TABLE arcface_vector (u_id integer); $sql;"
}

restart_server() {
    (cd "$root" && docker compose -p medcareai2 up -d --no-build --no-deps app >/dev/null 2>&1)
    for _ in $(seq 60); do
        [[ "$(docker inspect medcareai2-app-1 --format '{{.State.Health.Status}}' 2>/dev/null)" == healthy ]] && return 0
        sleep 2
    done
    return 1
}

install_server() {
    committed "$root" app sql frontend_source tests scripts Dockerfile 'requirements*.txt' docker-compose.yml
    git -C "$root" diff --quiet "$base_commit" HEAD -- Dockerfile 'requirements*.txt' models \
        || stop "packages or models changed: that needs a full rebuild (scripts/rebuild-app.ps1), then a new base image"
    docker image inspect medcareai2-app:base >/dev/null 2>&1 || stop "image medcareai2-app:base is missing"
    MSYS_NO_PATHCONV=1 docker run --rm -e FACE_REC_BASE=/models/face_recognition -v "$(cygpath -m "$root")/app:/app/app:ro" \
        --entrypoint python medcareai2-app:base -c \
        'from app import config; from app.services import arcface; arcface.check_file(config.ARCFACE_MODEL_PATH)' \
        || stop "image medcareai2-app:base has not the right ArcFace model: make the new base image first (models/face_recognition/arcface/SOURCE.md)"
    local locked; locked="$(only_old_face)" || stop "the database did not answer"
    [[ "$locked" == 0 ]] || stop "$locked active account(s) can log in only with a face the new face recognition does not know: give each an email and a password first"
    # on the image this is built on: latest is the version being replaced
    TEST_IMAGE=medcareai2-app:base whole_flow || stop "the whole-flow test failed (see above)"
    server_tests || stop "server tests failed (see above)"
    step "Web page"
    local new="medcareai2-app:live-$(git -C "$root" rev-parse --short HEAD)" context; context="$(mktemp -d)"
    (cd "$root/frontend_source" && npx tsc -b --noEmit && npx vite build --outDir "$(cygpath -m "$context/web")" --emptyOutDir >/dev/null 2>&1) \
        || stop "the web page does not build"
    # raw blobs: with core.autocrlf git archive would write Windows line endings
    git -C "$root" -c core.autocrlf=false -c core.eol=lf archive HEAD app sql | tar -x -C "$context"
    printf 'FROM medcareai2-app:base\nRUN rm -rf /app/app /app/sql /app/static/web\nCOPY app /app/app\nCOPY sql /app/sql\nCOPY web /app/static/web\nRUN python -m compileall -q /app/app\n' >"$context/Dockerfile"
    docker build -q -t "$new" "$(cygpath -m "$context")" >/dev/null || stop "the image does not build"
    rm -rf "$context"
    [[ "$check" == no ]] || { echo; echo "All checks passed for the server. Nothing installed (--check)."; return; }
    local busy; busy="$(busy_server)" || stop "the database did not answer"
    [[ -z "$busy" ]] || stop "wait until this is over: $busy"
    locked="$(only_old_face)" || stop "the database did not answer"   # again: the tests took minutes
    [[ "$locked" == 0 ]] || stop "$locked active account(s) registered meanwhile with only a face: give each an email and a password first"
    step "Installing $new (about 15 seconds without the server)"
    docker tag medcareai2-app:latest medcareai2-app:previous
    docker tag "$new" medcareai2-app:latest
    # into a variable: under pipefail `curl | grep -q` fails when grep stops reading early
    # face_recognition: a server that recognises nobody records no dose and finds no patient
    if restart_server && health="$(curl -s -m 10 localhost:8080/health)" && [[ "$health" == *'"status":"ok"'* ]] \
        && [[ "$health" == *'"face_recognition":true'* ]]; then
        echo; echo "INSTALLED: the server runs $(git -C "$root" log -1 --format='%h %s')"
        return
    fi
    docker tag medcareai2-app:previous medcareai2-app:latest
    restart_server || true
    stop "the new server did not start; the previous version is back"
}

on_robot() { python -X utf8 "$rrun" reachy-mini.local "$@"; }
robot_status() { on_robot -- "curl -s -m 5 localhost:8042/api/status" | python -X utf8 -c "
import json, sys
try: d = json.load(sys.stdin)
except Exception: print('no answer'); raise SystemExit
print('busy' if d.get('task_id') or d.get('slot_state') else 'idle' if d.get('robot_reachable') else 'no motor connection')"; }

install_robot() {
    [[ "$check" == yes || "$watching" == yes ]]         || stop "somebody must be next to the robot: it may move. Then run this again with --watching"
    committed "$ROBOT_DIR" medcare_reachy tests pyproject.toml
    whole_flow || stop "the whole-flow test failed (see above)"
    step "All robot app tests (2 min)"
    (cd "$ROBOT_DIR" && python -m pytest -q -p no:cacheprovider 2>&1 | tail -n 5; exit "${PIPESTATUS[0]}") \
        || stop "robot app tests failed (see above)"
    local version; version="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROBOT_DIR/medcare_reachy/bridge/__init__.py")"
    [[ "$check" == no ]] || { echo; echo "All checks passed for robot app $version. Nothing installed (--check)."; return; }
    [[ "$(tasklist 2>/dev/null)" != *reachy-mini-control* ]] || stop "close the Reachy Mini desktop app first: it breaks the app's motor connection"
    local state; state="$(robot_status)"
    [[ "$state" == idle ]] || stop "the robot is not ready: $state"
    step "Installing robot app $version (about 20 seconds; the robot may move)"
    local package; package="$(mktemp -d)"
    # models are Git LFS files and stay as they are on the robot
    git -C "$ROBOT_DIR" -c core.autocrlf=false -c core.eol=lf archive --format=tar.gz -o "$(cygpath -m "$package/medcare-new.tgz")" HEAD \
        medcare_reachy ':!medcare_reachy/vision_models' ':!medcare_reachy/bridge/tests'
    on_robot "$(cygpath -m "$package/medcare-new.tgz")" -- '
set -e
site=/venvs/apps_venv/lib/python3.12/site-packages; new=$(mktemp -d); backup=~/.medcare_reachy/backup-$(date +%Y%m%d-%H%M%S).tgz
tar -xzf /tmp/medcare-new.tgz -C $new; rm /tmp/medcare-new.tgz
/venvs/apps_venv/bin/python -m compileall -q $new/medcare_reachy; find $new -name __pycache__ -prune -exec rm -rf {} +
tar -czf $backup -C $site --exclude=__pycache__ medcare_reachy; echo $backup > ~/.medcare_reachy/last-backup
cp -r --remove-destination $new/medcare_reachy $site/; rm -rf $new; echo copied, backup $backup
curl -s -m 40 -X POST localhost:8000/api/apps/restart-current-app >/dev/null'
    rm -rf "$package"
    for _ in $(seq 30); do
        sleep 3
        if [[ "$(robot_status)" == idle ]]; then
            local running; running="$(on_robot -- "sed -n 's/^__version__ = //p' /venvs/apps_venv/lib/python3.12/site-packages/medcare_reachy/bridge/__init__.py" | tr -d '"\r\n')"
            [[ "$running" == "$version" ]] && { echo; echo "INSTALLED: the robot runs app $version"; return; }
        fi
    done
    on_robot -- 'tar -xzf $(cat ~/.medcare_reachy/last-backup) -C /venvs/apps_venv/lib/python3.12/site-packages && curl -s -m 40 -X POST localhost:8000/api/apps/restart-current-app >/dev/null; echo restored'
    stop "the new robot app did not start; the previous version is back"
}

case "$what" in
    server) install_server ;;
    robot) install_robot ;;
    *) sed -n '2,11p' "${BASH_SOURCE[0]}"; exit 2 ;;
esac
