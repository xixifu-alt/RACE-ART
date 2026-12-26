#!/bin/bash
# RACE-ART launcher.
# Usage: ./start_guided_exploration.sh [duckdb|sqlite|postgresql]
#
# All targets share one configuration file (config/config.yaml); the DBMS is
# selected with --dbms, so this script only performs pre-flight checks and then
# starts the two-phase pipeline.

set -e

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
info()  { echo -e "${BLUE}[INFO]${NC} $1"; }
ok()    { echo -e "${GREEN}[ OK ]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
fail()  { echo -e "${RED}[FAIL]${NC} $1"; }

if [ $# -eq 0 ]; then
    fail "missing target DBMS"
    echo "usage: $0 [duckdb|sqlite|postgresql]"
    exit 1
fi

DBMS=$1
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CONFIG_FILE="$SCRIPT_DIR/config/config.yaml"

case "$DBMS" in
    duckdb|sqlite|postgresql) ;;
    *) fail "unsupported DBMS: $DBMS"; exit 1 ;;
esac

[ -f "$CONFIG_FILE" ] || { fail "configuration not found: $CONFIG_FILE"; exit 1; }

info "=========================================="
info "RACE-ART (GuidedExploration)"
info "=========================================="
info "target DBMS : $DBMS"
info "configuration: $CONFIG_FILE"

if ! python3 -c "import yaml" 2>/dev/null; then
    warn "installing PyYAML"; pip install PyYAML
fi
if ! python3 -c "import openai" 2>/dev/null; then
    warn "installing openai"; pip install openai
fi
ok "python dependencies present"

if [ -z "${RACE_API_KEY:-}${OPENAI_API_KEY:-}" ]; then
    fail "no LLM API key: export RACE_API_KEY (or OPENAI_API_KEY)"
    exit 1
fi
ok "LLM API key exported"

PG_STOP="$SCRIPT_DIR/scripts/stop_postgresql.sh"
PG_START="$SCRIPT_DIR/scripts/start_postgresql.sh"
if [ "$DBMS" = "postgresql" ]; then
    [ -f "$PG_START" ] && bash "$PG_START" && ok "instrumented PostgreSQL started" \
        || warn "could not start PostgreSQL automatically ($PG_START)"
else
    # DuckDB and SQLite runs must not compete with the coverage PostgreSQL server.
    [ -f "$PG_STOP" ] && bash "$PG_STOP" || warn "no PostgreSQL stop script ($PG_STOP)"
fi

export PYTHONPATH="${PYTHONPATH}:$SCRIPT_DIR"
info "running: python3 -m GuidedExploration.run --config $CONFIG_FILE --dbms $DBMS"
python3 -m GuidedExploration.run --config "$CONFIG_FILE" --dbms "$DBMS"
EXIT_CODE=$?

OUTPUT_FOLDER=$(python3 - "$CONFIG_FILE" "$DBMS" <<'PY'
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
print((cfg.get("fuzzing") or {}).get("output_folder", "outputs/" + sys.argv[2]).replace("${dbms}", sys.argv[2]))
PY
)

if [ $EXIT_CODE -eq 0 ]; then
    ok "run finished"
    LATEST_RUN=$(ls -td "$OUTPUT_FOLDER"/*/ 2>/dev/null | head -n 1 || true)
    [ -n "$LATEST_RUN" ] && info "latest run directory: $LATEST_RUN"
else
    fail "run failed (exit code $EXIT_CODE)"
fi

exit $EXIT_CODE
