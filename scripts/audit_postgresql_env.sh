#!/usr/bin/env bash
set -euo pipefail

PSQL_BIN="${1:-/home/Amina/lx/coverage/postgresql-coverage/bin/psql}"

echo "== PostgreSQL Environment Audit =="
echo "psql: $PSQL_BIN"
echo

echo "-- Current dynamic library env --"
echo "LD_LIBRARY_PATH=${LD_LIBRARY_PATH-}"
echo "LD_PRELOAD=${LD_PRELOAD-}"
echo

echo "-- psql with current environment --"
if "$PSQL_BIN" -p 5432 -U Amina -d postgres -c "SELECT version();" >/tmp/pg_env_audit_current.out 2>/tmp/pg_env_audit_current.err; then
  cat /tmp/pg_env_audit_current.out
else
  cat /tmp/pg_env_audit_current.err
fi
echo

echo "-- psql with clean environment --"
env -u LD_LIBRARY_PATH -u LD_PRELOAD \
  PATH=/usr/bin:/bin:$PATH \
  "$PSQL_BIN" -p 5432 -U Amina -d postgres -c "SELECT version();" \
  >/tmp/pg_env_audit_clean.out 2>/tmp/pg_env_audit_clean.err || true
cat /tmp/pg_env_audit_clean.out /tmp/pg_env_audit_clean.err 2>/dev/null || true
echo

echo "-- Library resolution (current env) --"
ldd "$PSQL_BIN" | grep -E 'readline|ncurses|libedit' || true
echo

echo "-- Library resolution (clean env) --"
env -u LD_LIBRARY_PATH -u LD_PRELOAD ldd "$PSQL_BIN" | grep -E 'readline|ncurses|libedit' || true
echo

echo "-- Shell/profile files referencing LD_LIBRARY_PATH or /home/Amina/local/lib --"
for file in \
  "$HOME/.bashrc" \
  "$HOME/.profile" \
  "$HOME/.bash_profile" \
  "$HOME/.bash_login" \
  "$HOME/.zshrc" \
  "$HOME/.zprofile" \
  "$HOME/.pam_environment" \
  "$HOME/miniconda3/etc/profile.d/conda.sh" \
  "$HOME/anaconda3/etc/profile.d/conda.sh"
do
  if [[ -f "$file" ]]; then
    matches="$(grep -nE 'LD_LIBRARY_PATH|LD_PRELOAD|/home/Amina/local/lib|local/lib' "$file" || true)"
    if [[ -n "$matches" ]]; then
      echo "[$file]"
      echo "$matches"
      echo
    fi
  fi
done

echo "-- Done --"

