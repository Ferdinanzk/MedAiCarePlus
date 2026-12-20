#!/usr/bin/env bash
set -euo pipefail
export MSYS_NO_PATHCONV=1
# Git Bash needs Windows paths for Docker; on Linux (GitHub) a path stays as it is.
command -v cygpath >/dev/null || cygpath() { echo "${@: -1}"; }

server_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
server_mount="$(cygpath -m "$server_dir")"
robot_mount="$(cygpath -m "${ROBOT_DIR:-C:/medcareai/medcare-reachy-current}")"
name="medtest-$$-$RANDOM"
db_name="medtest_$$"
network_id=""
postgres_id=""
run_dir="$(mktemp -d)"
cidfile="$run_dir/app.cid"

cleanup() {
    result=$?
    trap - EXIT INT TERM
    set +e
    # IDs come only from successful creates in this run; never remove by a guessed name.
    if [[ -s "$cidfile" ]]; then
        docker rm -fv "$(cat "$cidfile")" >/dev/null 2>&1
    fi
    if [[ -n "$postgres_id" ]]; then
        docker rm -fv "$postgres_id" >/dev/null 2>&1
    fi
    if [[ -n "$network_id" ]]; then
        docker network rm "$network_id" >/dev/null 2>&1
    fi
    rm -f -- "$cidfile"
    rmdir -- "$run_dir"
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

network_id="$(docker network create "$name")"
postgres_id="$(docker create --name "$name-pg" --network "$network_id" --memory 300m \
    -e POSTGRES_USER=medtest -e POSTGRES_PASSWORD=medtest -e "POSTGRES_DB=$db_name" \
    -e TZ=Asia/Taipei postgres:16-alpine postgres -c timezone=Asia/Taipei)"
docker start "$postgres_id" >/dev/null
ready=0
for ((attempt=0; attempt<60; attempt++)); do
    if docker exec -e PGPASSWORD=medtest "$postgres_id" \
        psql -h 127.0.0.1 -U medtest -d "$db_name" -tAc 'SELECT 1' >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done
if [[ "$ready" != 1 ]]; then
    docker logs "$postgres_id"
    echo "Throwaway PostgreSQL did not become ready" >&2
    exit 1
fi
docker exec -i -e PGPASSWORD=medtest "$postgres_id" \
    psql -q -h 127.0.0.1 -U medtest -d "$db_name" -v ON_ERROR_STOP=1 < "$server_dir/sql/init.sql"

docker run --rm --name "$name-app" --cidfile "$(cygpath -m "$cidfile")" \
    --network "$network_id" --memory 1500m \
    -v "$server_mount:/src:ro" -v "$robot_mount:/robot:ro" -w /src \
    -e PYTHONPATH=/src:/robot -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUTF8=1 \
    -e RUN_DEMO_DB_TESTS=1 -e TZ=Asia/Taipei \
    -e "DATABASE_URL=postgresql://medtest:medtest@$name-pg:5432/$db_name" \
    --entrypoint sh "${TEST_IMAGE:-medcareai2-app:latest}" -c \
    'pip install -q pytest~=9.2 httpx && python -m pytest tests/test_whole_flow.py -q -rfExX -p no:cacheprovider "$@"' \
    sh "$@"
