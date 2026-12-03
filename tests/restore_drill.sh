#!/usr/bin/env bash
# Synthetic encrypted logical backup drill. Not a WAL/PITR certification.
set -euo pipefail
db="$1"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
chmod 700 "$work"
openssl rand -hex 32 > "$work/passphrase"
chmod 600 "$work/passphrase"
pg() { docker exec -i "$db" psql -v ON_ERROR_STOP=1 -U ci_test -d "$1" "$@"; }
# The caller has already migrated lead_ci and populated only synthetic fixtures.
docker exec "$db" pg_dump -U ci_test -Fc lead_ci > "$work/backup.dump"
gpg --batch --yes --pinentry-mode loopback --passphrase-file "$work/passphrase" --symmetric --cipher-algo AES256 -o "$work/backup.gpg" "$work/backup.dump"
rm "$work/backup.dump"
docker exec "$db" createdb -U ci_test lead_restored
gpg --batch --yes --pinentry-mode loopback --passphrase-file "$work/passphrase" --decrypt "$work/backup.gpg" | docker exec -i "$db" pg_restore -U ci_test -d lead_restored --exit-on-error
# Restore is isolated; replay suppression recorded after backup before serving.
docker exec -i "$db" psql -v ON_ERROR_STOP=1 -U ci_test -d lead_restored <<'SQL'
INSERT INTO suppressions(entity_id,reason,at)
SELECT id,'synthetic post-backup suppression','2026-01-01T00:00:00+00:00'
FROM entities WHERE native_id='role:company' ON CONFLICT DO NOTHING;
DO $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM entities WHERE native_id='role:company') THEN RAISE EXCEPTION 'Missing restore fixture'; END IF;
 IF NOT EXISTS(SELECT 1 FROM suppressions s JOIN entities e ON s.entity_id=e.id WHERE e.native_id='role:company') THEN RAISE EXCEPTION 'Suppression replay failed'; END IF;
 IF EXISTS(SELECT 1 FROM company_search_documents d JOIN suppressions s ON d.entity_id=s.entity_id) THEN RAISE EXCEPTION 'Suppressed vector restored'; END IF;
END $$;
SET ROLE kw_api;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM entities WHERE kind='person') THEN RAISE EXCEPTION 'Role isolation lost'; END IF;
END $$;
RESET ROLE;
SQL
docker exec "$db" dropdb -U ci_test lead_restored
echo 'Encrypted logical backup/isolated restore and suppression replay passed (not PITR).'
