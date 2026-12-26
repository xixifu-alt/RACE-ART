#!/bin/bash
set -euo pipefail

PG_USER="${PG_USER:-${USER:-postgres}}"
PG_COVERAGE_HOME="${PG_COVERAGE_HOME:-/opt/coverage}"
PG_COVERAGE_BIN="${PG_COVERAGE_BIN:-$PG_COVERAGE_HOME/postgresql-coverage/bin}"
PG_DATA_DIR="${PG_DATA_DIR:-/home/$PG_USER/pgcov/data}"
PG_BUILD_DIR="${PG_BUILD_DIR:-$PG_COVERAGE_HOME/postgresql/build}"
PG_LD_LIBRARY_PATH="${PG_LD_LIBRARY_PATH:-$PG_BUILD_DIR/src/interfaces/libpq:$PG_BUILD_DIR/src/port:$PG_BUILD_DIR/src/common}"

export LD_LIBRARY_PATH="$PG_LD_LIBRARY_PATH${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

echo "Stopping PostgreSQL server..."
"$PG_COVERAGE_BIN/pg_ctl" \
  -D "$PG_DATA_DIR" \
  stop

echo "PostgreSQL server stopped"

