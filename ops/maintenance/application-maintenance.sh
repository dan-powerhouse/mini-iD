#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  status) sql='select enabled,changed_at from private.application_maintenance where singleton' ;;
  enable) sql='select private.set_application_maintenance(true) as enabled' ;;
  disable) sql='select private.set_application_maintenance(false) as enabled' ;;
  *) echo 'Usage: bash ops/maintenance/application-maintenance.sh status|enable|disable' >&2; exit 2 ;;
esac

: "${PGHOST:?Set PGHOST for the target PostgreSQL connection}"
: "${PGDATABASE:?Set PGDATABASE for the target PostgreSQL connection}"
: "${PGUSER:?Set PGUSER for the administrative PostgreSQL connection}"

exec psql -X -v ON_ERROR_STOP=1 -c "$sql"
