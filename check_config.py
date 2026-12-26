#!/usr/bin/env python3
"""Pre-flight checks for a RACE-ART / GuidedExploration run.

Usage:
    python check_config.py [--config config/config.yaml] [--dbms duckdb]

The script validates the unified configuration, the target build paths, the
LLM credentials and the Python dependencies before a long run is started.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

OK = "[ OK ]"
WARN = "[WARN]"
ERR = "[FAIL]"


def _info(msg: str) -> None:
    print(f"       {msg}")


def check_target(config: dict) -> bool:
    ok = True
    target = config.get("target") or {}
    dbms = target.get("dbms_type")
    print(f"{OK if dbms else ERR} target.dbms_type = {dbms}")
    if not dbms:
        return False

    binary_keys = {"duckdb": "duckdb_path", "sqlite": "sqlite_path", "postgresql": "psql_path"}
    db_path = target.get(binary_keys.get(dbms, ""), "")
    if db_path and os.path.isabs(db_path):
        if os.path.isfile(db_path):
            print(f"{OK} target binary: {db_path}")
        else:
            print(f"{WARN} target binary not found: {db_path}")
            ok = False
    elif db_path and shutil.which(db_path):
        print(f"{OK} target binary on PATH: {db_path}")
    else:
        print(f"{WARN} target binary not configured for {dbms}")
        ok = False

    doc_folder = target.get("documentation_folder")
    if doc_folder and os.path.isdir(doc_folder):
        n_docs = len(list(Path(doc_folder).glob("*.md")))
        print(f"{OK} documentation folder: {doc_folder} ({n_docs} markdown files)")
        if n_docs == 0:
            print(f"{WARN} no documentation files found")
            ok = False
    else:
        print(f"{ERR} documentation folder missing: {doc_folder}")
        ok = False

    build_dir = target.get("coverage_build_dir")
    if build_dir and os.path.isdir(build_dir):
        print(f"{OK} coverage build directory: {build_dir}")
    else:
        print(f"{WARN} coverage build directory missing: {build_dir}")
        _info("coverage collection will fail until an instrumented build is configured")
        ok = False

    gcov = target.get("gcov_path", "gcov")
    if shutil.which(gcov) or os.path.isfile(gcov):
        print(f"{OK} gcov: {gcov}")
    else:
        print(f"{WARN} gcov not found: {gcov}")
    if shutil.which(target.get("lcov_path", "lcov")):
        print(f"{OK} lcov on PATH")
    else:
        print(f"{WARN} lcov not found (sudo apt-get install lcov)")
    return ok


def check_postgresql_connection(config: dict) -> bool:
    target = config.get("target") or {}
    if target.get("dbms_type") != "postgresql":
        return True
    psql = target.get("psql_path", "psql")
    if not (os.path.isfile(psql) or shutil.which(psql)):
        print(f"{WARN} psql not available, skipping the connection test")
        return False

    env = os.environ.copy()
    if target.get("pg_password"):
        env["PGPASSWORD"] = str(target["pg_password"])
    cmd = [
        psql,
        "-h", str(target.get("pg_host", "localhost")),
        "-p", str(target.get("pg_port", 5432)),
        "-U", str(target.get("pg_user", "postgres")),
        "-d", str(target.get("pg_database", "postgres")),
        "-c", "SELECT 1;",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=env)
    except Exception as exc:  # noqa: BLE001
        print(f"{ERR} PostgreSQL connection error: {exc}")
        return False
    if result.returncode == 0:
        print(f"{OK} PostgreSQL connection established")
        return True
    first_line = (result.stderr or result.stdout or "").strip().splitlines()
    print(f"{ERR} PostgreSQL connection failed: {first_line[0] if first_line else 'unknown'}")
    _info("start the instrumented server first (see scripts/start_postgresql.sh)")
    return False


def check_llm(config: dict) -> bool:
    llm = config.get("llm") or {}
    key = llm.get("api_key") or ""
    if not key:
        print(f"{ERR} no API key (export RACE_API_KEY or OPENAI_API_KEY)")
        return False
    print(f"{OK} model: {llm.get('model_name')} at {llm.get('api_base_url')}")
    print(f"{OK} API key loaded ({len(key)} characters)")
    return True


def check_dependencies() -> bool:
    ok = True
    for module in ("openai", "yaml", "rich"):
        try:
            __import__(module)
            print(f"{OK} python package: {module}")
        except ImportError:
            print(f"{ERR} python package missing: {module}")
            ok = False
    try:
        from GuidedExploration.pipeline import GuidedExplorationPipeline  # noqa: F401

        print(f"{OK} GuidedExploration.pipeline importable")
    except Exception as exc:  # noqa: BLE001
        print(f"{ERR} cannot import the pipeline: {exc}")
        ok = False
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate a RACE-ART configuration")
    parser.add_argument("--config", default="config/config.yaml")
    parser.add_argument("--dbms", choices=("duckdb", "postgresql", "sqlite"))
    args = parser.parse_args()

    sys.path.insert(0, os.getcwd())
    print(f"Checking {args.config}")
    print("=" * 62)

    if not os.path.isfile(args.config):
        print(f"{ERR} configuration file not found: {args.config}")
        sys.exit(1)
    try:
        yaml.safe_load(open(args.config, encoding="utf-8"))
    except yaml.YAMLError as exc:
        print(f"{ERR} invalid YAML: {exc}")
        sys.exit(1)
    print(f"{OK} YAML syntax")

    from GuidedExploration.run import load_config

    try:
        config = load_config(args.config, args.dbms)
    except Exception as exc:  # noqa: BLE001
        print(f"{ERR} cannot load the configuration: {exc}")
        sys.exit(1)

    ok = True
    ok &= check_target(config)
    ok &= check_postgresql_connection(config)
    ok &= check_llm(config)
    ok &= check_dependencies()

    print("=" * 62)
    if ok:
        print(f"{OK} all checks passed -- run: python -m GuidedExploration.run "
              f"--config {args.config} --dbms {config['target']['dbms_type']}")
        sys.exit(0)
    print(f"{ERR} fix the reported problems before running")
    sys.exit(1)


if __name__ == "__main__":
    main()
