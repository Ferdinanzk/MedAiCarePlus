"""Install the approved diabetes/BP conversation examples for one local demo user.

Run on the Docker host with --user-id and --backup-dir. Archives the old list,
preserves past intakes, and writes a snapshot before making the change. No dose
times are invented for these conversation examples.
"""
import argparse
import datetime
import json
from pathlib import Path
import subprocess


REMOTE = r'''
import asyncio, json, os, sys
import asyncpg
from app.routers.api_medications import MedicationPayload, insert_medication, _clear_future_doses

def serial(rows):
    return json.loads(json.dumps([dict(row) for row in rows], default=str))

async def main():
    request = json.load(sys.stdin)
    uid = request['user_id']
    conn = await asyncpg.connect(os.environ['DATABASE_URL'])
    try:
        async with conn.transaction():
            if not await conn.fetchval('SELECT u_id FROM "user" WHERE u_id=$1 AND user_active=TRUE FOR UPDATE', uid):
                raise RuntimeError('No active local user with that id')
            busy = await conn.fetchval("SELECT count(*) FROM reachy_task WHERE u_id=$1 AND status IN ('leased','searching','in_progress') AND expires_at>NOW()", uid)
            confirmations = await conn.fetchval('SELECT count(*) FROM dose_confirmation WHERE u_id=$1 AND resolution IS NULL', uid)
            if busy or confirmations:
                raise RuntimeError('Finish the robot session and pending dose confirmations first')
            medicines = serial(await conn.fetch('SELECT * FROM medication WHERE u_id=$1 ORDER BY med_id FOR UPDATE', uid))
            active_ids = [m['med_id'] for m in medicines if m['is_active']]
            future = serial(await conn.fetch("SELECT * FROM intake WHERE u_id=$1 AND med_id=ANY($2::int[]) AND intake_stats IN ('pending','missed') AND intake_time_stamp>NOW() ORDER BY intk_id", uid, active_ids))
            if request['mode'] == 'snapshot':
                print(json.dumps({'user_id':uid, 'medication':medicines, 'future_unresolved_intakes':future}, ensure_ascii=False))
                return
            if medicines != request['snapshot']['medication']:
                raise RuntimeError('Medicine list changed since snapshot; take a fresh backup')
            marker = 'diabetes-bp-20261122'
            # Reruns are refused instead of accidentally adding a duplicate demo list.
            for medicine in medicines:
                meta = medicine.get('prescription_meta') or '{}'
                meta = json.loads(meta) if isinstance(meta, str) else meta
                if isinstance(meta, dict) and meta.get('demo') == marker:
                    raise RuntimeError('These demo medicines are already installed')
            for med_id in active_ids:
                await conn.execute('UPDATE medication SET is_active=FALSE, archived_at=COALESCE(archived_at,NOW()) WHERE u_id=$1 AND med_id=$2', uid, med_id)
                await _clear_future_doses(conn, med_id, uid)
            installed = []
            for entry in request['medicines']:
                installed.append(await insert_medication(conn, uid, MedicationPayload(**entry)))
            print(json.dumps({'archived_ids':active_ids,'installed':installed}, ensure_ascii=False))
    finally:
        await conn.close()

asyncio.run(main())
'''


def call(payload):
    result = subprocess.run(
        ['docker', 'exec', '-i', 'medcareai2-app-1', 'python', '-c', REMOTE],
        input=json.dumps(payload, ensure_ascii=False), text=True, encoding='utf-8',
        capture_output=True, check=True,
    )
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-id', type=int, required=True)
    parser.add_argument('--backup-dir', type=Path, required=True)
    args = parser.parse_args()
    examples = json.loads(Path(__file__).with_name('demo-medicines-diabetes-bp.json').read_text(encoding='utf-8'))
    snapshot = call({'mode':'snapshot', 'user_id':args.user_id})
    args.backup_dir.mkdir(parents=True, exist_ok=True)
    backup = args.backup_dir / ('medicine-before-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '.json')
    backup.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Backup:', backup, flush=True)
    result = call({'mode':'apply', 'user_id':args.user_id, 'snapshot':snapshot, 'medicines':examples})
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
