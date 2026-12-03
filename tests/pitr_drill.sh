#!/usr/bin/env bash
# Disposable CI database only. Verify a real base backup + archived-WAL recovery.
set -euo pipefail
db="$1"
pg() { docker exec -i "$db" psql -v ON_ERROR_STOP=1 -U ci_test -d lead_ci "$@"; }
docker exec -u postgres "$db" mkdir -m 700 /tmp/kw_wal_archive /tmp/kw_restore_socket
pg -c "ALTER SYSTEM SET archive_mode = 'on'"
pg -c "ALTER SYSTEM SET archive_command = 'cp %p /tmp/kw_wal_archive/%f'"
docker restart "$db" >/dev/null
for i in $(seq 1 60); do
  if pg -Atc "SELECT 1" >/dev/null 2>&1; then break; fi
  sleep 1
done
test "$(pg -Atc 'SHOW archive_mode')" = on
pg -c 'CREATE TABLE kw_pitr_probe(value text PRIMARY KEY)'
pg -c "INSERT INTO kw_pitr_probe VALUES ('before_backup')"
docker exec -u postgres -e PGPASSWORD=ci_test_only "$db" pg_basebackup -h 127.0.0.1 -U ci_test -D /tmp/kw_base -X stream --checkpoint=fast
pg -c "INSERT INTO kw_pitr_probe VALUES ('retain_at_target')"
pg -c "SELECT pg_create_restore_point('kw_ci_target')"
pg -c "INSERT INTO kw_pitr_probe VALUES ('discard_after_target')"
segment="$(pg -Atc 'SELECT pg_walfile_name(pg_current_wal_insert_lsn())')"
[[ "$segment" =~ ^[0-9A-F]{24}$ ]]
pg -c 'SELECT pg_switch_wal()'
for i in $(seq 1 90); do
  if docker exec "$db" test -s "/tmp/kw_wal_archive/$segment"; then break; fi
  sleep 1
done
docker exec "$db" test -s "/tmp/kw_wal_archive/$segment"
docker exec -i -u postgres "$db" bash -se <<'SCRIPT'
cat >> /tmp/kw_base/postgresql.auto.conf <<'CONF'
restore_command = 'cp /tmp/kw_wal_archive/%f %p'
recovery_target_name = 'kw_ci_target'
recovery_target_action = 'promote'
CONF
touch /tmp/kw_base/recovery.signal
pg_ctl -D /tmp/kw_base -l /tmp/kw_base/server.log -o "-p 55432 -c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp/kw_restore_socket -c archive_mode=off" -w -t 90 start || { tail -100 /tmp/kw_base/server.log; exit 1; }
SCRIPT
trap 'docker exec -u postgres "$db" pg_ctl -D /tmp/kw_base -m fast -w stop >/dev/null 2>&1 || true' EXIT
restore() { docker exec -i -u postgres "$db" psql -h /tmp/kw_restore_socket -p 55432 -U ci_test -d lead_ci -v ON_ERROR_STOP=1 "$@"; }
for i in $(seq 1 90); do
  if [[ "$(restore -Atc 'SELECT pg_is_in_recovery()' 2>/dev/null || true)" == f ]]; then break; fi
  sleep 1
done
test "$(restore -Atc 'SELECT pg_is_in_recovery()')" = f
test "$(restore -Atc 'SELECT string_agg(value, chr(44) ORDER BY value) FROM kw_pitr_probe')" = 'before_backup,retain_at_target'
test "$(pg -Atc 'SELECT COUNT(*) FROM kw_pitr_probe')" = 3
restore <<'SQL'
INSERT INTO suppressions(entity_id,reason,at)
SELECT id,'synthetic post-target suppression','2026-01-01T00:00:00+00:00'
FROM entities WHERE native_id='role:company' ON CONFLICT DO NOTHING;
DO $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM suppressions s JOIN entities e ON s.entity_id=e.id WHERE e.native_id='role:company') THEN RAISE EXCEPTION 'Suppression replay failed'; END IF;
 IF EXISTS(SELECT 1 FROM company_search_documents d JOIN suppressions s ON d.entity_id=s.entity_id) THEN RAISE EXCEPTION 'Suppressed vector restored'; END IF;
END $$;
SET ROLE kw_api;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM entities WHERE kind='person') THEN RAISE EXCEPTION 'Role isolation lost'; END IF;
END $$;
RESET ROLE;
SQL
echo 'PostgreSQL WAL/PITR drill passed: named recovery target, isolated clone, suppression replay and role isolation.'
