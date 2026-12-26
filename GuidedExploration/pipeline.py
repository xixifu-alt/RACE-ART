"""Two-phase guided exploration: (1) generate initial SQL set, (2) rule-guided mutation."""
from __future__ import annotations

import json
import heapq
import hashlib
import os
import random
import re
import shutil
import socket
import subprocess
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from TestDBMS.knowledge.knowledge_manager import KnowledgeManager
from TestDBMS.model import make_llm_model
from TestDBMS.util.logger import Logger, LogLevel

from .coverage_tracker import CoverageTracker
from .error_memory import ErrorMemoryFormatter, is_infrastructure_error
from .final_report import format_final_report, print_final_report
from .feature_selector import GuidedFeatureSelector, GuidedSelection
from .mutation import MutationRulePool, MutationSeed, RuleStats
from .prompts import (
    GUIDED_GENERATION_PROMPT,
    MUTATION_PROMPT,
    SIMPLE_GENERATION_PROMPT,
    SIMPLE_MUTATION_PROMPT,
    model_tier_for,
    llm_model_guidance_for,
    dbms_mutation_guidance_for,
    dbms_region_guidance_for,
    dbms_style_guidance_for,
    dbms_generation_seed_template_for,
    dbms_mutation_seed_template_for,
    execution_requirements_for,
)


def _port_listening(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _prepare_embedded_dbms_environment(
    dbms: str, target_config: Dict[str, Any], logger: Logger
) -> None:
    """Stop coverage PostgreSQL before DuckDB/SQLite — they contend for RAM/CPU."""
    if dbms not in ("duckdb", "sqlite"):
        return
    if not target_config.get("stop_postgresql_before_run", True):
        return

    host = str(target_config.get("pg_conflict_host", "localhost"))
    port = int(target_config.get("pg_conflict_port", 5432))
    if not _port_listening(host, port):
        return

    stop_script = os.path.expanduser(
        str(target_config.get("postgresql_stop_script", "~/coverage/stop_postgresql.sh"))
    )
    logger.info(
        f"PostgreSQL is listening on {host}:{port}. "
        "Running it alongside coverage DuckDB/SQLite can cause hangs or timeouts — stopping PG."
    )
    if not os.path.isfile(stop_script):
        msg = (
            f"Stop PostgreSQL on {host}:{port} before fuzzing {dbms}, "
            f"or set target.postgresql_stop_script (expected: {stop_script})."
        )
        logger.info(msg)
        raise SystemExit(msg)

    result = subprocess.run(
        ["bash", stop_script],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.stdout.strip():
        logger.info(result.stdout.strip())
    if result.returncode != 0 and result.stderr.strip():
        logger.info(result.stderr.strip())

    if _port_listening(host, port):
        msg = (
            f"PostgreSQL still listening on {host}:{port} after {stop_script}. "
            "Stop it manually, then re-run."
        )
        logger.info(msg)
        raise SystemExit(msg)

    logger.info("PostgreSQL stopped — continuing with embedded DBMS fuzzing.")


def _strip_markdown_sql_fence(text: str) -> str:
    t = (text or "").strip()
    if not t.startswith("```"):
        return t
    lines = t.split("\n")
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _postgresql_output_is_degenerate(sql: str) -> bool:
    """Detect the repetitive/malformed provider output seen in failed runs."""
    text = (sql or "").strip()
    if not text:
        return True
    lowered = text.lower()
    if "```" in text or re.search(r"(?m)^\s*#{1,6}\s", text):
        return True
    if re.search(r"(?m)^\s*\\(?:set|connect|c|d|dt|echo)\b", text, re.IGNORECASE):
        return True
    if any(
        marker in lowered
        for marker in (
            "public_path",
            "drop session parameter",
            "tableifexists",
            "insert into into",
            "group by by",
            "order by by",
            "json jsonb",
        )
    ):
        return True
    if re.search(r"\b([a-z_][a-z0-9_]*)\b(?:\s+\1\b){3,}", lowered):
        return True
    return False


def _postgresql_generation_selection_blocked(selection: Optional[GuidedSelection]) -> bool:
    """Skip PostgreSQL regions that are known to be low-value or unsupported here."""
    if selection is None:
        return False
    text = " ".join(
        [
            getattr(selection, "functional_name", "") or "",
            getattr(selection, "syntactic_subregion", "") or "",
            getattr(selection, "syntax_path_example", "") or "",
            getattr(selection, "document_chapter", "") or "",
        ]
    ).lower()
    blocked_terms = (
        "xmltable",
        "xpath",
        "xml ",
        "permission management",
        "revoke permission",
        "revoke privileges",
        "create database",
        "drop database",
        "specify owner and encoding",
        "drop using psql",
    )
    return any(term in text for term in blocked_terms)


def _postgresql_rule_text(rule_pool: Any, rule_id: str) -> str:
    if rule_id == "simple_prompt":
        return ""
    rule = rule_pool.get_rule(rule_id)
    return " ".join(
        str(rule.get(k, "")) for k in ("id", "name", "description", "category")
    ).lower()


def _postgresql_rule_blocked(rule_pool: Any, rule_id: str) -> bool:
    text = _postgresql_rule_text(rule_pool, rule_id)
    blocked_terms = (
        "xmltable",
        "xpath",
        " xml ",
        "permission",
        "revoke",
        "grant",
        "create database",
        "drop database",
    )
    return any(term in text for term in blocked_terms)


def _postgresql_rule_combo_allowed(rule_pool: Any, rule_ids: Sequence[str]) -> bool:
    if len(rule_ids) <= 1:
        return True
    texts = [_postgresql_rule_text(rule_pool, rid) for rid in rule_ids]
    joined = " || ".join(texts)
    has_window = any(
        term in joined for term in ("window", "lag", "lead", "rank", "ntile", "over")
    )
    has_having = "having" in joined
    has_recursive = any(term in joined for term in ("recursive", "cycle", "search"))
    has_grouping = any(
        term in joined for term in ("grouping sets", "ordered-set", "ordered set", "aggregate")
    )
    has_copy = any(term in joined for term in ("copy ", "copy query output"))
    has_partition = any(term in joined for term in ("partition", "merge partitions", "split partition"))
    has_json = any(term in joined for term in ("json", "jsonb", "recordset", "path"))
    if has_window and has_having:
        return False
    if has_recursive and has_grouping:
        return False
    if has_copy and (has_partition or has_recursive):
        return False
    if has_partition and has_json and has_recursive:
        return False
    return True


def _postgresql_forced_seed_supported(seed: Tuple[str, str, List[str], str]) -> bool:
    sql = (seed[3] or "").lower()
    blocked_terms = ("xmlparse", "xmltable", "xpath", "xpath_exists")
    return not any(term in sql for term in blocked_terms)


def _duckdb_generation_selection_blocked(selection: Optional[GuidedSelection]) -> bool:
    """Skip DuckDB regions that are unstable in the local coverage build."""
    if selection is None:
        return False
    text = " ".join(
        [
            getattr(selection, "functional_name", "") or "",
            getattr(selection, "syntactic_subregion", "") or "",
            getattr(selection, "syntax_path_example", "") or "",
            getattr(selection, "document_chapter", "") or "",
            getattr(selection, "reference_sql", "") or "",
        ]
    ).lower()
    blocked_terms = (
        "json support",
        " json",
        "json_",
        "install ",
        "load ",
        "asof",
    )
    return any(term in text for term in blocked_terms)


def _duckdb_sql_needs_recovery(sql: str) -> str:
    """Return a short reason when a DuckDB candidate is likely to fail."""
    text = (sql or "").strip()
    lowered = text.lower()
    if not text:
        return "empty_output"
    if re.search(r"(?im)^\s*(install|load)\s+", text):
        return "extension_load_disabled"
    if any(term in lowered for term in ("json_extract", "json_object", "json_array", "json_each", "json_tree", "json_type", "json_valid", " json ")):
        return "json_extension_disabled"
    if re.search(r"(?is)\bwith\s+([a-z_][a-z0-9_]*)\s+as\b.*\bjoin\s+\1\b", text) and not re.search(
        r"(?is)\bwith\s+recursive\b", text
    ):
        return "cte_self_reference_without_recursive"
    if re.search(r"(?im)^\s*unpivot\s+[a-z_][a-z0-9_]*\b", text):
        return "legacy_unpivot_statement"
    if any(term in lowered for term in (" pivot(", " pivot ", " unpivot(", " unpivot ")):
        return "pivot_unpivot_disabled_for_local_build"
    if re.search(r"(?im)^\s*merge\s+into\b", text):
        return "merge_disabled_for_local_build"
    if re.search(r"(?im)^\s*create\s+index\b", text):
        return "index_disabled_for_local_build"
    if any(term in lowered for term in ("grouping sets", "rollup", "cube", "tablesample", "explain analyze")):
        return "unstable_duckdb_operator_for_local_build"
    if "left asof join" in lowered:
        return "legacy_left_asof_order"
    if "asof join" in lowered or "asof left join" in lowered:
        return "asof_disabled_for_local_build"
    return ""


def _duckdb_recovery_seed(selection: Optional[GuidedSelection], index: int) -> Tuple[str, str, List[str], str]:
    """Stable DuckDB replacement seeds for common LLM failure modes."""
    seeds = _forced_generation_seeds("duckdb")
    if not seeds:
        raise ValueError("DuckDB recovery seed pool is empty")
    text = ""
    if selection is not None:
        text = " ".join(
            [
                getattr(selection, "functional_name", "") or "",
                getattr(selection, "syntactic_subregion", "") or "",
                getattr(selection, "document_chapter", "") or "",
            ]
        ).lower()
    if any(term in text for term in ("unpivot", "pivot", "grouping", "cube", "rollup")):
        return seeds[1]
    if any(term in text for term in ("macro", "recursive", "cte", "enum", "lambda")):
        return seeds[2]
    if any(term in text for term in ("join", "asof", "merge", "index", "explain", "semi", "anti")):
        return seeds[3]
    return seeds[index % len(seeds)]


def _duckdb_force_exploration_sql(index: int, rule_ids: Optional[List[str]] = None) -> Tuple[str, str, str]:
    """Deterministic DuckDB mutation probes that target broad executor subsystems."""
    suffix = f"{index:04d}"
    cases: List[Tuple[str, str, str]] = [
        (
            "aggregate_window_hash",
            "aggregate_window_hash",
            f"""DROP TABLE IF EXISTS ge_force_sales_{suffix};
CREATE TABLE ge_force_sales_{suffix}(id INTEGER, grp VARCHAR, product VARCHAR, amount DOUBLE, qty INTEGER);
INSERT INTO ge_force_sales_{suffix} VALUES
  (1,'a','p1',10.0,2),
  (2,'a','p2',30.0,5),
  (3,'a','p1',15.0,3),
  (4,'b','p2',7.5,1),
  (5,'b','p3',40.0,8),
  (6,'c','p1',12.0,4);
WITH agg AS (
  SELECT grp, product,
         count(*) AS n,
         sum(amount) AS total_amount,
         avg(qty) AS avg_qty,
         arg_max(product, amount) AS top_product,
         histogram(qty) AS qty_hist
  FROM ge_force_sales_{suffix}
  GROUP BY grp, product
)
SELECT *,
       dense_rank() OVER (PARTITION BY grp ORDER BY total_amount DESC) AS amount_rank,
       sum(total_amount) OVER (ORDER BY grp, product ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total
FROM agg
QUALIFY amount_rank <= 2
ORDER BY grp, amount_rank, product;""",
        ),
        (
            "copy_csv_scan_filter",
            "copy_csv_scan_filter",
            f"""DROP TABLE IF EXISTS ge_force_copy_{suffix};
DROP TABLE IF EXISTS ge_force_copy_back_{suffix};
CREATE TABLE ge_force_copy_{suffix}(id INTEGER, category VARCHAR, amount DOUBLE, day DATE);
INSERT INTO ge_force_copy_{suffix} VALUES
  (1,'alpha',10.5,DATE '2024-01-01'),
  (2,'alpha',12.5,DATE '2024-01-02'),
  (3,'beta',8.0,DATE '2024-02-01'),
  (4,'gamma',50.0,DATE '2024-03-01');
COPY ge_force_copy_{suffix} TO '/tmp/ge_force_duckdb_{suffix}.csv' (HEADER, DELIMITER ',');
CREATE TABLE ge_force_copy_back_{suffix} AS
SELECT * FROM read_csv_auto('/tmp/ge_force_duckdb_{suffix}.csv', HEADER=true);
SELECT category,
       count(*) AS n,
       min(day) AS first_day,
       max(day) AS last_day,
       sum(amount) AS total_amount
FROM ge_force_copy_back_{suffix}
GROUP BY category
HAVING total_amount > 8
ORDER BY total_amount DESC;""",
        ),
        (
            "transaction_prepare_constraints",
            "transaction_prepare_constraints",
            f"""DROP TABLE IF EXISTS ge_force_accounts_{suffix};
CREATE TABLE ge_force_accounts_{suffix}(
  id INTEGER NOT NULL,
  owner VARCHAR,
  balance DOUBLE DEFAULT 0,
  active BOOLEAN DEFAULT true,
  CHECK (balance >= 0)
);
BEGIN TRANSACTION;
INSERT INTO ge_force_accounts_{suffix}(id, owner, balance) VALUES
  (1,'amy',10.0),
  (2,'bob',25.0),
  (3,'cyd',5.0);
UPDATE ge_force_accounts_{suffix} SET balance = balance + 2 WHERE active;
COMMIT;
PREPARE ge_force_stmt_{suffix} AS
  SELECT id, owner, balance,
         CASE WHEN balance >= 20 THEN 'large' ELSE 'small' END AS bucket
  FROM ge_force_accounts_{suffix}
  WHERE balance >= $1
  ORDER BY balance DESC, id;
EXECUTE ge_force_stmt_{suffix}(7);
DEALLOCATE ge_force_stmt_{suffix};""",
        ),
        (
            "nested_lambda_unnest",
            "nested_lambda_unnest",
            f"""DROP TABLE IF EXISTS ge_force_nested_{suffix};
CREATE TABLE ge_force_nested_{suffix}(
  id INTEGER,
  grp VARCHAR,
  vals INTEGER[],
  meta STRUCT(kind VARCHAR, score INTEGER)
);
INSERT INTO ge_force_nested_{suffix} VALUES
  (1,'a',[1,2,3],{{'kind':'x','score':10}}),
  (2,'a',[4,5],{{'kind':'y','score':20}}),
  (3,'b',[6,7,8],{{'kind':'x','score':30}});
WITH exploded AS (
  SELECT id, grp, meta.kind AS kind, meta.score AS score, value
  FROM ge_force_nested_{suffix}
  CROSS JOIN UNNEST(vals) AS u(value)
)
SELECT grp, kind,
       list(value ORDER BY value) AS ordered_values,
       list_transform(list(value ORDER BY value), lambda x: x + max(score)) AS shifted_values,
       avg(score) AS avg_score
FROM exploded
GROUP BY grp, kind
ORDER BY grp, kind;
SELECT id,
       list_filter(vals, lambda x: x % 2 = 0) AS even_vals,
       MAP(['kind','grp'], [meta.kind, grp]) AS labels
FROM ge_force_nested_{suffix}
ORDER BY id;""",
        ),
        (
            "recursive_lateral_range",
            "recursive_lateral_range",
            f"""DROP TABLE IF EXISTS ge_force_graph_{suffix};
CREATE TABLE ge_force_graph_{suffix}(id INTEGER, parent_id INTEGER, label VARCHAR, weight INTEGER);
INSERT INTO ge_force_graph_{suffix} VALUES
  (1,NULL,'root',10),
  (2,1,'left',20),
  (3,1,'right',30),
  (4,2,'leaf',40);
WITH RECURSIVE walk(node_id, depth, path) AS (
  SELECT id, 0, [id] FROM ge_force_graph_{suffix} WHERE parent_id IS NULL
  UNION ALL
  SELECT child.id, walk.depth + 1, walk.path || [child.id]
  FROM ge_force_graph_{suffix} AS child
  JOIN walk ON child.parent_id = walk.node_id
  WHERE walk.depth < 4
)
SELECT walk.node_id, walk.depth, walk.path, sq.square_value
FROM walk
JOIN LATERAL (SELECT walk.node_id * walk.node_id AS square_value) AS sq ON true
ORDER BY walk.depth, walk.node_id;
FROM range(1, 12) AS r(i)
SELECT i, i * i AS sq, i % 3 AS bucket
WHERE i BETWEEN 2 AND 10
ORDER BY bucket, i;""",
        ),
        (
            "setops_correlated_subquery",
            "setops_correlated_subquery",
            f"""DROP TABLE IF EXISTS ge_force_left_{suffix};
DROP TABLE IF EXISTS ge_force_right_{suffix};
CREATE TABLE ge_force_left_{suffix}(id INTEGER, grp VARCHAR, amount INTEGER);
CREATE TABLE ge_force_right_{suffix}(id INTEGER, grp VARCHAR, amount INTEGER);
INSERT INTO ge_force_left_{suffix} VALUES (1,'a',10), (2,'a',20), (3,'b',30), (4,'c',40);
INSERT INTO ge_force_right_{suffix} VALUES (2,'a',20), (3,'b',35), (5,'d',50);
SELECT id, grp FROM ge_force_left_{suffix}
INTERSECT
SELECT id, grp FROM ge_force_right_{suffix}
ORDER BY id;
SELECT id, grp FROM ge_force_left_{suffix}
EXCEPT
SELECT id, grp FROM ge_force_right_{suffix}
ORDER BY id;
SELECT l.id, l.grp, l.amount,
       EXISTS (SELECT 1 FROM ge_force_right_{suffix} AS r WHERE r.grp = l.grp AND r.amount >= l.amount) AS has_peer
FROM ge_force_left_{suffix} AS l
WHERE l.amount >= ANY (SELECT amount FROM ge_force_right_{suffix} WHERE grp IN ('a','b'))
ORDER BY l.id;""",
        ),
        (
            "view_catalog_star_columns",
            "view_catalog_star_columns",
            f"""DROP VIEW IF EXISTS ge_force_view_{suffix};
DROP TABLE IF EXISTS ge_force_orders_{suffix};
CREATE TABLE ge_force_orders_{suffix}(order_id INTEGER, customer VARCHAR, amount DOUBLE, status VARCHAR);
INSERT INTO ge_force_orders_{suffix} VALUES
  (1,'amy',12.0,'new'),
  (2,'amy',18.0,'paid'),
  (3,'bob',7.0,'new'),
  (4,'cyd',30.0,'paid');
CREATE VIEW ge_force_view_{suffix} AS
SELECT customer, status, count(*) AS order_count, sum(amount) AS total_amount
FROM ge_force_orders_{suffix}
GROUP BY customer, status;
SELECT * EXCLUDE(status)
FROM ge_force_view_{suffix}
WHERE total_amount >= 10
ORDER BY total_amount DESC;
SELECT table_name
FROM information_schema.tables
WHERE table_name LIKE 'ge_force_%{suffix}'
ORDER BY table_name;
DESCRIBE ge_force_view_{suffix};""",
        ),
        (
            "text_temporal_regex",
            "text_temporal_regex",
            f"""DROP TABLE IF EXISTS ge_force_events_{suffix};
CREATE TABLE ge_force_events_{suffix}(id INTEGER, name VARCHAR, event_ts TIMESTAMP, note VARCHAR);
INSERT INTO ge_force_events_{suffix} VALUES
  (1,'alpha-01',TIMESTAMP '2024-01-01 10:00:00','first event'),
  (2,'beta-02',TIMESTAMP '2024-01-02 11:30:00','second event'),
  (3,'gamma-03',TIMESTAMP '2024-02-03 09:15:00','third event'),
  (4,'delta-04',TIMESTAMP '2024-02-04 20:45:00','fourth event');
WITH prepared AS (
  SELECT id,
         upper(name) AS upper_name,
         regexp_extract(name, '([a-z]+)-([0-9]+)', 1) AS prefix,
         date_trunc('month', event_ts) AS event_month,
         CASE WHEN note LIKE '%first%' THEN 'early'
              WHEN note LIKE '%third%' THEN 'middle'
              ELSE 'other' END AS bucket
  FROM ge_force_events_{suffix}
)
SELECT event_month, bucket, count(*) AS n, string_agg(prefix, ',' ORDER BY prefix) AS prefixes
FROM prepared
GROUP BY event_month, bucket
ORDER BY event_month, bucket;
SELECT id, upper_name FROM prepared WHERE regexp_matches(upper_name, 'A|E') ORDER BY id;""",
        ),
        (
            "join_semijoin_antijoin",
            "join_semijoin_antijoin",
            f"""DROP TABLE IF EXISTS ge_force_inventory_{suffix};
DROP TABLE IF EXISTS ge_force_incoming_{suffix};
CREATE TABLE ge_force_inventory_{suffix}(sku VARCHAR, qty INTEGER, price DOUBLE);
CREATE TABLE ge_force_incoming_{suffix}(sku VARCHAR, qty_delta INTEGER, price DOUBLE);
INSERT INTO ge_force_inventory_{suffix} VALUES ('a',10,1.5), ('b',5,2.0), ('d',1,4.5);
INSERT INTO ge_force_incoming_{suffix} VALUES ('a',3,1.7), ('c',8,3.5);
UPDATE ge_force_inventory_{suffix} SET qty = qty + 1 WHERE sku = 'a';
INSERT INTO ge_force_inventory_{suffix}
SELECT sku, qty_delta, price FROM ge_force_incoming_{suffix} AS src
WHERE NOT EXISTS (SELECT 1 FROM ge_force_inventory_{suffix} AS dst WHERE dst.sku = src.sku);
SELECT i.sku, i.qty, i.price, src.qty_delta
FROM ge_force_inventory_{suffix} AS i
LEFT JOIN ge_force_incoming_{suffix} AS src ON i.sku = src.sku
ORDER BY i.sku;
SELECT sku, qty, price FROM ge_force_inventory_{suffix} SEMI JOIN ge_force_incoming_{suffix} USING (sku) ORDER BY sku;
SELECT sku, qty, price FROM ge_force_inventory_{suffix} ANTI JOIN ge_force_incoming_{suffix} USING (sku) ORDER BY sku;""",
        ),
        (
            "math_sort_limit_explain",
            "math_sort_limit_explain",
            f"""DROP TABLE IF EXISTS ge_force_numbers_{suffix};
CREATE TABLE ge_force_numbers_{suffix}(id INTEGER, x DOUBLE, y DOUBLE);
INSERT INTO ge_force_numbers_{suffix} VALUES
  (1,1.5,2.0),
  (2,3.0,4.5),
  (3,5.5,6.0),
  (4,8.0,9.5);
EXPLAIN
SELECT id,
       round(sqrt(x * x + y * y), 3) AS norm,
       sin(x) + cos(y) AS trig_score
FROM ge_force_numbers_{suffix}
WHERE x BETWEEN 1 AND 8
ORDER BY norm DESC
LIMIT 3;
SELECT CAST(floor(x / 2) AS INTEGER) AS bucket, count(*) AS n, avg(y) AS avg_y
FROM ge_force_numbers_{suffix}
GROUP BY bucket
ORDER BY bucket;""",
        ),
    ]
    name, bucket, sql = cases[index % len(cases)]
    return name, bucket, sql


def _snapshot_coverage(target: Any, dbms_type: str) -> Optional[Dict[str, Any]]:
    build_dir = getattr(target, "coverage_build_dir", None)
    if not build_dir or not os.path.isdir(build_dir):
        return None
    try:
        if dbms_type == "duckdb":
            from TestDBMS.coverage.duckdb_coverage_collector import get_all_coverage
        elif dbms_type == "postgresql":
            from TestDBMS.coverage.postgresql_coverage_collector import get_all_coverage
        elif dbms_type == "sqlite":
            from TestDBMS.coverage.sqlite_coverage_collector import get_all_coverage
        else:
            return None
        data = get_all_coverage(
            build_dir=build_dir,
            lcov_path=getattr(target, "lcov_path", None),
            gcov_path=getattr(target, "gcov_path", None),
        )
        overall = data.get("overall", {})
        modules = data.get("modules", {})
        mod_summary = {
            name: {"lines_percent": m.get("percent")}
            for name, m in sorted(modules.items())
        }
        return {
            "lines_percent": overall.get("lines_percent"),
            "functions_percent": overall.get("functions_percent"),
            "branches_percent": overall.get("branches_percent"),
            "branches_hit": overall.get("branches_hit"),
            "modules": mod_summary,
        }
    except Exception:
        return None


def _read_branch_hits(target: Any, dbms_type: str) -> int:
    build_dir = getattr(target, "coverage_build_dir", None)
    if not build_dir or not os.path.isdir(build_dir):
        return -1
    try:
        if dbms_type == "duckdb":
            from TestDBMS.coverage.duckdb_coverage_collector import get_all_coverage
        elif dbms_type == "postgresql":
            from TestDBMS.coverage.postgresql_coverage_collector import get_all_coverage
        elif dbms_type == "sqlite":
            from TestDBMS.coverage.sqlite_coverage_collector import get_all_coverage
        else:
            return -1
        data = get_all_coverage(
            build_dir=build_dir,
            lcov_path=getattr(target, "lcov_path", None),
            gcov_path=getattr(target, "gcov_path", None),
        )
        return int(data.get("overall", {}).get("branches_hit", 0))
    except Exception:
        return -1


def _make_target(config: Dict[str, Any], run_output_dir: str) -> Any:
    target_config = config["target"]
    dbms_type = target_config.get("dbms_type", "duckdb")
    log_level = config.get("fuzzing", {}).get("log_level", LogLevel.INFO.value)
    timeout = target_config.get("timeout", 30)

    if dbms_type == "duckdb":
        from TestDBMS.target.DuckDB.duckdb_target import DuckDBTarget

        target = DuckDBTarget(
            output_folder=run_output_dir,
            duckdb_path=target_config.get("duckdb_path"),
            coverage_duckdb_path=target_config.get("coverage_duckdb_path"),
            coverage_build_dir=target_config.get("coverage_build_dir"),
            timeout=timeout,
            log_level=log_level,
        )
        target.lcov_path = target_config.get("lcov_path")
        target.gcov_path = target_config.get("gcov_path")
        target.coverage_collect_timeout = target_config.get("coverage_collect_timeout")
        return target
    if dbms_type == "postgresql":
        from TestDBMS.target.PostgreSQL.postgresql_target import PostgreSQLTarget

        target = PostgreSQLTarget(
            output_folder=run_output_dir,
            psql_path=target_config.get("psql_path", "psql"),
            pg_host=target_config.get("pg_host", "localhost"),
            pg_port=target_config.get("pg_port", 5432),
            pg_user=target_config.get("pg_user", "postgres"),
            pg_password=target_config.get("pg_password", ""),
            pg_database=target_config.get("pg_database", "postgres"),
            coverage_build_dir=target_config.get("coverage_build_dir"),
            coverage_collect_script=target_config.get("coverage_collect_script"),
            timeout=timeout,
            log_level=log_level,
        )
        target.lcov_path = target_config.get("lcov_path")
        target.gcov_path = target_config.get("gcov_path")
        target.coverage_collect_timeout = target_config.get("coverage_collect_timeout")
        return target
    if dbms_type == "sqlite":
        from TestDBMS.target.SQLite.sqlite_target import SQLiteTarget

        target = SQLiteTarget(
            output_folder=run_output_dir,
            sqlite_path=target_config.get("sqlite_path", "sqlite3"),
            coverage_sqlite_path=target_config.get("coverage_sqlite_path"),
            coverage_build_dir=target_config.get("coverage_build_dir"),
            coverage_collect_script=target_config.get("coverage_collect_script"),
            timeout=timeout,
            log_level=log_level,
        )
        target.lcov_path = target_config.get("lcov_path")
        target.gcov_path = target_config.get("gcov_path")
        target.coverage_collect_timeout = target_config.get("coverage_collect_timeout")
        return target
    raise ValueError(f"Unsupported dbms_type: {dbms_type}")


def _apply_model_profile(value: float, *, tier: str, kind: str) -> float:
    if kind == "temperature":
        if tier == "strong":
            return max(0.05, value - 0.03)
        if tier == "compact":
            return max(0.05, value - 0.06)
        return value
    if kind == "composite":
        if tier == "strong":
            return min(0.92, value + 0.08)
        if tier == "compact":
            return max(0.35, value - 0.10)
        return value
    if kind == "specific":
        if tier == "strong":
            return min(0.75, value + 0.15)
        if tier == "compact":
            return max(0.20, value - 0.05)
        return value
    if kind == "combo":
        if tier == "strong":
            return min(0.8, value + 0.08)
        if tier == "compact":
            return max(0.1, value - 0.05)
        return value
    if kind == "exploration":
        if tier == "strong":
            return min(0.3, value + 0.03)
        if tier == "compact":
            return max(0.05, value - 0.03)
        return value
    return value


def _coverage_percent_key(overall: Dict[str, Any]) -> tuple:
    """Rounded (lines%, branches%) for stagnation detection."""
    return (
        round(float(overall.get("lines_percent", 0)), 1),
        round(float(overall.get("branches_percent", 0)), 1),
    )


def _result_label(result: Any) -> str:
    return result.name if hasattr(result, "name") else str(result)


def _sql_fingerprint(sql: str) -> str:
    normalized = " ".join((sql or "").split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _append_jsonl(path: str, payload: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def _write_json(path: str, payload: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def _write_seed_files(
    folder: str,
    sql_cases: List[str],
    *,
    prefix: str = "seed",
) -> List[str]:
    """Write deterministic seed files for skip-generation and smoke paths."""
    os.makedirs(folder, exist_ok=True)
    paths: List[str] = []
    for index, sql in enumerate(sql_cases):
        path = os.path.join(folder, f"{prefix}_{index:04d}.fuzz")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write((sql or "").rstrip() + "\n")
        paths.append(path)
    return paths


def _coverage_diag_snapshot(coverage_tracker: CoverageTracker) -> Dict[str, Any]:
    overall = coverage_tracker.last_overall or {}
    return {
        "lines_hit": int(overall.get("lines_hit", 0)),
        "lines_total": int(overall.get("lines_total", 0)),
        "lines_percent": float(overall.get("lines_percent", 0.0)),
        "functions_hit": int(overall.get("functions_hit", 0)),
        "functions_total": int(overall.get("functions_total", 0)),
        "branches_hit": int(overall.get("branches_hit", 0)),
        "branches_total": int(overall.get("branches_total", 0)),
        "branches_percent": float(overall.get("branches_percent", 0.0)),
        "gcda": coverage_tracker.gcda_snapshot(),
    }


def _diagnostic_paths(run_dir: str, dbms: str) -> Dict[str, str]:
    diag_dir = os.path.join(run_dir, f"04_{dbms}_diagnostics")
    return {
        "dir": diag_dir,
        "timeline": os.path.join(diag_dir, f"{dbms}_timeline.jsonl"),
        "generation": os.path.join(diag_dir, f"{dbms}_generation_steps.jsonl"),
        "mutation": os.path.join(diag_dir, f"{dbms}_mutation_steps.jsonl"),
        "final": os.path.join(diag_dir, f"{dbms}_final_summary.json"),
    }


def _sql_preview(sql: str, limit: int = 220) -> str:
    return (sql or "")[:limit].replace(chr(10), " ")


def _curated_generation_seeds(dbms_type: str) -> List[str]:
    dbms = (dbms_type or "").lower()
    if dbms == "sqlite":
        return [
            """-- partition: sqlite_planner_index_aggregate
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS order_items;
CREATE TABLE orders(
  id INTEGER PRIMARY KEY,
  customer TEXT NOT NULL,
  region TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  total REAL NOT NULL
) WITHOUT ROWID;
CREATE TABLE order_items(
  order_id INTEGER NOT NULL,
  sku TEXT NOT NULL,
  qty INTEGER NOT NULL,
  price REAL NOT NULL,
  PRIMARY KEY(order_id, sku)
) WITHOUT ROWID;
INSERT INTO orders VALUES
  (1, 'alice', 'east', 'open', '2024-01-01 10:00:00', 120.5),
  (2, 'bob', 'west', 'open', '2024-01-02 11:00:00', 80.0),
  (3, 'carol', 'east', 'closed', '2024-01-03 12:00:00', 42.0),
  (4, 'dave', 'north', 'open', '2024-01-04 13:00:00', 150.0);
INSERT INTO order_items VALUES
  (1, 'sku-a', 2, 10.0),
  (1, 'sku-b', 1, 20.0),
  (2, 'sku-a', 3, 10.0),
  (4, 'sku-c', 5, 8.0);
CREATE INDEX idx_orders_open_region ON orders(region, total) WHERE status = 'open';
CREATE INDEX idx_orders_customer_expr ON orders(substr(customer, 1, 1), total DESC);
ANALYZE;
EXPLAIN QUERY PLAN
SELECT region,
       string_agg(customer, ',' ORDER BY total DESC),
       group_concat(substr(customer, 1, 1) || ':' || strftime('%F', created_at), '|' ORDER BY created_at)
FROM orders
WHERE status = 'open' AND total >= 80
GROUP BY region
HAVING COUNT(*) >= 1
ORDER BY region;
SELECT count(*) FROM orders INDEXED BY idx_orders_open_region WHERE region = 'east' AND status = 'open';
""",
            """-- partition: sqlite_json_recursive_window
DROP TABLE IF EXISTS docs;
DROP TABLE IF EXISTS doc_tags;
CREATE TABLE docs(
  id INTEGER PRIMARY KEY,
  parent_id INTEGER,
  doc TEXT NOT NULL
);
CREATE TABLE doc_tags(
  doc_id INTEGER NOT NULL,
  tag TEXT NOT NULL
);
INSERT INTO docs VALUES
  (1, NULL, '{"name":"root","items":[{"k":"x","v":1},{"k":"y","v":2}]}'),
  (2, 1, '{"name":"branch","items":[{"k":"z","v":3}]}'),
  (3, 1, '{"name":"leaf","items":[]}'),
  (4, 2, '{"name":"child","items":[{"k":"w","v":4}]}');
INSERT INTO doc_tags VALUES
  (1, 'alpha'),
  (1, 'json'),
  (2, 'branch'),
  (4, 'leaf');
WITH RECURSIVE tree(id, parent_id, depth, path) AS (
  SELECT id, parent_id, 0, printf('/%d', id) FROM docs WHERE parent_id IS NULL
  UNION ALL
  SELECT docs.id, docs.parent_id, tree.depth + 1, tree.path || '/' || docs.id
  FROM docs JOIN tree ON docs.parent_id = tree.id
  WHERE tree.depth < 8
),
items AS (
  SELECT docs.id, json_extract(json_each.value, '$.k') AS k,
         json_extract(json_each.value, '$.v') AS v
  FROM docs, json_each(docs.doc, '$.items')
)
SELECT tree.id, tree.depth, items.k, items.v,
       row_number() OVER (PARTITION BY tree.depth ORDER BY items.v DESC) AS rn,
       json_group_array(items.k) OVER (
         PARTITION BY tree.depth ORDER BY items.k
         ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
       ) AS ordered_json
FROM tree LEFT JOIN items ON items.id = tree.id
UNION ALL
SELECT doc_id, 0, tag, length(tag),
       row_number() OVER (ORDER BY tag),
       json_group_array(tag) OVER (
         ORDER BY tag ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
       )
FROM doc_tags
ORDER BY 1, 2;
""",
            """-- partition: sqlite_storage_constraints_txn
PRAGMA foreign_keys = ON;
PRAGMA defer_foreign_keys = ON;
DROP TABLE IF EXISTS child_wr;
DROP TABLE IF EXISTS parent_wr;
CREATE TABLE parent_wr(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  score INTEGER CHECK(score BETWEEN 0 AND 100)
) STRICT;
CREATE TABLE child_wr(
  parent_id INTEGER NOT NULL REFERENCES parent_wr(id) ON UPDATE CASCADE,
  seq INTEGER NOT NULL,
  note TEXT DEFAULT 'new',
  total INTEGER GENERATED ALWAYS AS (parent_id + seq) STORED,
  PRIMARY KEY(parent_id, seq)
) WITHOUT ROWID;
CREATE TRIGGER parent_wr_ai AFTER INSERT ON parent_wr
BEGIN
  UPDATE parent_wr SET score = min(100, score + 1) WHERE id = new.id;
END;
CREATE TRIGGER child_wr_ai AFTER INSERT ON child_wr
BEGIN
  UPDATE parent_wr SET score = min(100, score + new.seq) WHERE id = new.parent_id;
END;
BEGIN IMMEDIATE;
INSERT INTO parent_wr(id, name, score) VALUES (1, 'root', 90), (2, 'leaf', 70);
INSERT INTO child_wr(parent_id, seq, note) VALUES (1, 1, 'alpha');
INSERT INTO child_wr(parent_id, seq) VALUES (1, 2);
INSERT INTO parent_wr(id, name, score) VALUES (1, 'root2', 95)
  ON CONFLICT(id) DO UPDATE SET score = excluded.score
  RETURNING id, score;
SAVEPOINT sp_storage;
UPDATE parent_wr SET id = id + 10 WHERE id = 2;
ROLLBACK TO sp_storage;
RELEASE sp_storage;
COMMIT;
PRAGMA foreign_key_check;
SELECT parent_wr.id, child_wr.seq, child_wr.total
FROM parent_wr LEFT JOIN child_wr ON child_wr.parent_id = parent_wr.id
ORDER BY parent_wr.id, child_wr.seq;
DROP TRIGGER IF EXISTS child_wr_ai;
DROP TRIGGER IF EXISTS parent_wr_ai;
""",
            """-- partition: sqlite_shell_cli_diagnostics
.bail on
.headers on
.mode quote
.nullvalue NULL_VALUE
.stats on
.open :memory:
CREATE TABLE cli_diag(id INTEGER PRIMARY KEY, k TEXT, v INTEGER, ts TEXT);
INSERT INTO cli_diag VALUES
  (1, 'a', 10, '2024-01-01 10:00:00'),
  (2, 'b', 20, '2024-01-02 11:00:00'),
  (3, NULL, 30, '2024-01-03 12:00:00');
.parameter init
.parameter set @region 'east'
.parameter set @min_v 10
.eqp full
SELECT k, sum(v) FROM cli_diag WHERE v >= @min_v GROUP BY k ORDER BY sum(v) DESC;
.once shell_cli_export.csv
SELECT concat_ws(':', coalesce(k, 'null'), v), strftime('%F %T', ts)
FROM cli_diag
WHERE k IS NOT NULL
ORDER BY id;
.backup shell_cli_backup.db
.schema cli_diag
.dbconfig
.show
""",
        ]
    if dbms == "duckdb":
        setup = """CREATE TABLE t1(id INTEGER, grp VARCHAR, amount DOUBLE, score INTEGER, ts TIMESTAMP, tags VARCHAR[]);
CREATE TABLE t2(id INTEGER, grp VARCHAR, amount DOUBLE, score INTEGER, ts TIMESTAMP, tags VARCHAR[]);
INSERT INTO t1 VALUES (1, 'a', 10.5, 91, TIMESTAMP '2024-01-01 00:00:00', ['x','y']), (2, 'a', 20.0, 82, TIMESTAMP '2024-01-02 00:00:00', ['z']), (3, 'b', 5.0, 74, TIMESTAMP '2024-01-03 00:00:00', ['q']);
INSERT INTO t2 SELECT * FROM t1;"""
        return [
            setup + "\nSELECT *, ROW_NUMBER() OVER (PARTITION BY grp ORDER BY score DESC) AS rn FROM t1 QUALIFY rn <= 2;",
            setup + "\nWITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 10) SELECT LIST_VALUE(n, n + 1) FROM r;",
            setup + "\nSELECT id, tag FROM t1 CROSS JOIN UNNEST(tags) AS u(tag) ORDER BY id, tag;",
            setup + "\nCREATE MACRO ids(n) AS TABLE SELECT * FROM range(n); SELECT * FROM ids(5);",
        ]
    if dbms == "postgresql":
        setup = """SET search_path TO public;
DROP TABLE IF EXISTS t1 CASCADE;
DROP TABLE IF EXISTS t2 CASCADE;
CREATE TABLE t1(id integer PRIMARY KEY, grp text, name text, amount numeric, score integer, created_at timestamp, payload jsonb);
CREATE TABLE t2(id integer PRIMARY KEY, grp text, name text, amount numeric, score integer, created_at timestamp, payload jsonb);
INSERT INTO t1 VALUES (1,'a','alice',10.5,91,'2024-01-01','{"a":1,"items":[{"k":"x"}]}'::jsonb), (2,'a','bob',20,82,'2024-01-02','{"a":2}'::jsonb), (3,'b','carol',5,74,'2024-01-03','{"a":3}'::jsonb);
INSERT INTO t2 SELECT * FROM t1;"""
        return [
            setup + "\nSELECT DISTINCT ON (grp) grp, name, score, ROW_NUMBER() OVER (PARTITION BY grp ORDER BY score DESC) AS rn FROM t1 ORDER BY grp, score DESC;",
            setup + "\nSELECT t1.id, x.mx FROM t1 CROSS JOIN LATERAL (SELECT MAX(score) AS mx FROM t2 WHERE t2.grp = t1.grp) x WHERE x.mx >= t1.score;",
            setup + "\nSELECT grp, name, COUNT(*) FILTER (WHERE score > 80) FROM t1 GROUP BY GROUPING SETS ((grp), (name), (grp, name));",
            setup + "\nWITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 10) SELECT * FROM t1 WHERE payload @> '{\"a\":1}'::jsonb;",
        ]
    return []


def _forced_generation_seeds(dbms_type: str) -> List[Tuple[str, str, List[str], str]]:
    dbms = (dbms_type or "").lower()
    if dbms == "duckdb":
        return [
            (
                "duckdb_nested_window_qualify",
                "nested_window_qualify",
                ["duckdb_dql_44", "duckdb_dql_65", "duckdb_dql_66"],
                """PRAGMA threads=4;
DROP TABLE IF EXISTS t1;
CREATE TABLE t1(
  id INTEGER,
  grp VARCHAR,
  amount DOUBLE,
  score INTEGER,
  ts TIMESTAMP,
  tags VARCHAR[],
  payload STRUCT(name VARCHAR, metrics INTEGER[])
);
INSERT INTO t1 VALUES
  (1, 'a', 10.5, 91, TIMESTAMP '2024-01-01 00:00:00', ['x','y'], {'name':'alpha','metrics':[1,2,3]}),
  (2, 'a', 20.0, 82, TIMESTAMP '2024-01-02 00:00:00', ['y','z'], {'name':'beta','metrics':[4,5]}),
  (3, 'b', 5.0, 74, TIMESTAMP '2024-01-03 00:00:00', ['q'], {'name':'gamma','metrics':[6,7,8]}),
  (4, 'b', 35.0, 99, TIMESTAMP '2024-01-04 00:00:00', ['x','q'], {'name':'delta','metrics':[9]});
WITH nested_probe AS (
  SELECT
    id,
    payload.name AS payload_name,
    len(payload.metrics) AS metric_count,
    MAP(['grp', 'name'], [grp, payload.name]) AS metadata_map
  FROM t1
)
SELECT id, payload_name, metric_count, map_extract(metadata_map, 'name') AS mapped_name
FROM nested_probe
WHERE metric_count >= 1
ORDER BY id;
WITH expanded AS (
  SELECT
    id,
    grp,
    amount,
    score,
    tag,
    payload.name AS payload_name,
    list_transform(payload.metrics, lambda x: x + score) AS shifted_metrics
  FROM t1
  CROSS JOIN UNNEST(tags) AS u(tag)
)
SELECT *,
       row_number() OVER w AS rn,
       sum(amount) OVER w AS running_amount,
       list_extract(shifted_metrics, 1) AS first_metric
FROM expanded
WINDOW w AS (
  PARTITION BY grp
  ORDER BY score DESC, id
  ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
)
QUALIFY rn <= 3
ORDER BY grp, rn;
SELECT unnest([STRUCT_PACK(a := 1, b := [10, 20]), STRUCT_PACK(a := 2, b := [30])], recursive := true);""",
            ),
            (
                "duckdb_aggregate_window_union",
                "aggregate_window_union",
                ["duckdb_dql_35", "duckdb_dql_44", "duckdb_dql_75"],
                """DROP TABLE IF EXISTS sales;
CREATE TABLE sales(region VARCHAR, product VARCHAR, quarter VARCHAR, amount DOUBLE, units INTEGER);
INSERT INTO sales VALUES
  ('east','gadget','q1',10.0,2),
  ('east','gadget','q2',25.0,5),
  ('east','widget','q1',7.0,1),
  ('west','gadget','q1',12.0,3),
  ('west','widget','q3',30.0,7);
SELECT region,
       product,
       count(*) AS n,
       sum(amount) FILTER (WHERE amount >= 10) AS large_amount,
       avg(amount) AS avg_amount,
       list(product ORDER BY amount DESC) AS products_by_amount
FROM sales
GROUP BY region, product
HAVING count(*) >= 1
ORDER BY region, product;
WITH ranked AS (
  SELECT
    region,
    product,
    quarter,
    amount,
    units,
    row_number() OVER (PARTITION BY region ORDER BY amount DESC, product) AS rn,
    sum(units) OVER (PARTITION BY region ORDER BY quarter, product ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_units
  FROM sales
)
SELECT region, product, quarter, amount, units, rn, running_units
FROM ranked
WHERE rn <= 2
ORDER BY region, rn, product;
SELECT region, product, amount AS metric_value, 'amount' AS metric
FROM sales
UNION ALL BY NAME
SELECT region, product, CAST(units AS DOUBLE) AS metric_value, 'units' AS metric
FROM sales
ORDER BY region, product, metric;""",
            ),
            (
                "duckdb_macro_recursive_range",
                "macro_recursive_range",
                ["duckdb_dql_52", "duckdb_dql_55", "duckdb_dql_77"],
                """DROP TABLE IF EXISTS nodes;
CREATE TABLE nodes(id INTEGER, parent_id INTEGER, label VARCHAR, weight INTEGER);
INSERT INTO nodes VALUES
  (1, NULL, 'root', 10),
  (2, 1, 'left', 20),
  (3, 1, 'right', 15),
  (4, 2, 'leaf', 5);
CREATE OR REPLACE MACRO heavy_nodes(min_weight) AS TABLE
  SELECT id AS node_id, label, weight FROM nodes WHERE weight >= min_weight;
WITH RECURSIVE walk(node_id, depth, path) AS (
  SELECT id AS node_id, 0 AS depth, [id] AS path
  FROM nodes
  WHERE parent_id IS NULL
  UNION ALL
  SELECT child.id AS node_id, walk.depth + 1 AS depth, walk.path || [child.id] AS path
  FROM nodes AS child
  JOIN walk ON child.parent_id = walk.node_id
  WHERE walk.depth < 5
)
SELECT walk.node_id,
       walk.depth,
       walk.path,
       sq.square_value,
       STRUCT_PACK(node_id := walk.node_id, depth := walk.depth, path := walk.path) AS packed
FROM walk
JOIN LATERAL (SELECT walk.node_id * walk.node_id AS square_value) AS sq ON true
UNION ALL BY NAME
SELECT
  node_id,
  0 AS depth,
  [node_id] AS path,
  weight AS square_value,
  STRUCT_PACK(node_id := node_id, depth := 0, path := [node_id]) AS packed
FROM heavy_nodes(15)
ORDER BY node_id, depth;
FROM range(0, 8) AS r(i) SELECT i, i * i AS sq WHERE i % 2 = 0 ORDER BY ALL;
SELECT node_id, label, weight
FROM heavy_nodes(0)
UNION ALL BY NAME
SELECT id AS node_id, label, weight
FROM nodes
WHERE weight < 15
ORDER BY node_id;""",
            ),
            (
                "duckdb_dml_join_explain",
                "dml_join_explain",
                ["duckdb_dml_02", "duckdb_dql_38", "duckdb_dql_64"],
                """DROP TABLE IF EXISTS inventory;
DROP TABLE IF EXISTS incoming;
CREATE TABLE inventory(sku VARCHAR, qty INTEGER, price DOUBLE, updated_at TIMESTAMP);
CREATE TABLE incoming(sku VARCHAR, qty_delta INTEGER, price DOUBLE, updated_at TIMESTAMP);
INSERT INTO inventory VALUES
  ('a', 10, 1.5, TIMESTAMP '2024-01-01 09:00:00'),
  ('b', 5, 2.0, TIMESTAMP '2024-01-01 09:05:00'),
  ('d', 1, 4.5, TIMESTAMP '2024-01-01 09:15:00');
INSERT INTO incoming VALUES
  ('a', 3, 1.7, TIMESTAMP '2024-01-01 10:00:00'),
  ('c', 8, 3.5, TIMESTAMP '2024-01-01 10:10:00');
UPDATE inventory
SET qty = qty + 1
WHERE sku = 'a';
INSERT INTO inventory
SELECT sku, qty_delta, price, updated_at
FROM incoming AS src
WHERE NOT EXISTS (
  SELECT 1 FROM inventory AS dst WHERE dst.sku = src.sku
);
SELECT i.sku, i.qty, i.price, src.qty_delta
FROM inventory AS i
LEFT JOIN incoming AS src ON i.sku = src.sku
WHERE i.price BETWEEN 1.0 AND 4.0
ORDER BY i.price DESC, i.sku;
SELECT sku, qty, price
FROM inventory
SEMI JOIN incoming USING (sku)
ORDER BY sku;
SELECT sku, qty, price
FROM inventory
ANTI JOIN incoming USING (sku)
ORDER BY sku;
EXPLAIN
SELECT sku, qty, price
FROM inventory
WHERE price BETWEEN 1.0 AND 4.0
ORDER BY price DESC;""",
            ),
            (
                "duckdb_copy_csv_scan",
                "copy_csv_scan",
                ["duckdb_dql_72", "duckdb_dql_76", "duckdb_dml_04"],
                """DROP TABLE IF EXISTS copy_src;
DROP TABLE IF EXISTS copy_back;
CREATE TABLE copy_src(id INTEGER, grp VARCHAR, amount DOUBLE, created DATE);
INSERT INTO copy_src VALUES
  (1, 'a', 10.5, DATE '2024-01-01'),
  (2, 'a', 20.0, DATE '2024-01-02'),
  (3, 'b', 5.5, DATE '2024-02-01'),
  (4, 'b', 8.0, DATE '2024-02-03');
COPY copy_src TO '/tmp/guided_duckdb_copy_seed.csv' (HEADER, DELIMITER ',');
CREATE TABLE copy_back AS
SELECT *
FROM read_csv_auto('/tmp/guided_duckdb_copy_seed.csv', HEADER=true);
SELECT grp,
       count(*) AS n,
       min(created) AS first_day,
       max(created) AS last_day,
       sum(amount) AS total_amount
FROM copy_back
GROUP BY grp
ORDER BY grp;
SELECT *
FROM copy_back
WHERE amount > (SELECT avg(amount) FROM copy_back)
ORDER BY amount DESC;""",
            ),
            (
                "duckdb_prepare_transaction_constraints",
                "prepare_transaction_constraints",
                ["duckdb_ddl_03", "duckdb_dml_07", "duckdb_dql_84"],
                """DROP TABLE IF EXISTS accounts;
CREATE TABLE accounts(
  id INTEGER NOT NULL,
  name VARCHAR,
  balance DOUBLE DEFAULT 0,
  active BOOLEAN DEFAULT true,
  CHECK (balance >= 0)
);
BEGIN TRANSACTION;
INSERT INTO accounts(id, name, balance) VALUES
  (1, 'alpha', 10.0),
  (2, 'beta', 20.5),
  (3, 'gamma', 0.0);
UPDATE accounts SET balance = balance + 5 WHERE id IN (1, 2);
DELETE FROM accounts WHERE active = false;
COMMIT;
PREPARE rich_accounts AS
  SELECT id, name, balance,
         CASE WHEN balance >= 20 THEN 'large' ELSE 'small' END AS bucket
  FROM accounts
  WHERE balance >= $1
  ORDER BY balance DESC, id;
EXECUTE rich_accounts(5);
DEALLOCATE rich_accounts;""",
            ),
            (
                "duckdb_ctas_view_alter_star",
                "ctas_view_alter_star",
                ["duckdb_ddl_02", "duckdb_dql_79", "duckdb_dql_86"],
                """DROP VIEW IF EXISTS v_orders;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS order_summary;
CREATE TABLE orders(order_id INTEGER, customer VARCHAR, amount DOUBLE, status VARCHAR);
INSERT INTO orders VALUES
  (1, 'amy', 12.0, 'new'),
  (2, 'amy', 18.0, 'paid'),
  (3, 'bob', 7.0, 'new'),
  (4, 'cyd', 30.0, 'paid');
CREATE TABLE order_summary AS
SELECT customer, count(*) AS order_count, sum(amount) AS total_amount
FROM orders
GROUP BY customer;
ALTER TABLE order_summary ADD COLUMN label VARCHAR DEFAULT 'seed';
CREATE VIEW v_orders AS
SELECT o.*, s.total_amount, s.label
FROM orders AS o
JOIN order_summary AS s USING (customer);
SELECT * EXCLUDE(status)
FROM v_orders
WHERE total_amount >= 18
ORDER BY customer, order_id;
SELECT customer, COLUMNS('.*amount')
FROM v_orders
ORDER BY customer;""",
            ),
            (
                "duckdb_text_temporal_case",
                "text_temporal_case",
                ["duckdb_dql_24", "duckdb_dql_31", "duckdb_dql_58"],
                """DROP TABLE IF EXISTS events;
CREATE TABLE events(id INTEGER, name VARCHAR, event_ts TIMESTAMP, note VARCHAR);
INSERT INTO events VALUES
  (1, 'alpha-01', TIMESTAMP '2024-01-01 10:00:00', 'first event'),
  (2, 'beta-02', TIMESTAMP '2024-01-02 11:30:00', 'second event'),
  (3, 'gamma-03', TIMESTAMP '2024-02-03 09:15:00', 'third event'),
  (4, 'delta-04', TIMESTAMP '2024-02-04 20:45:00', 'fourth event');
WITH prepared AS (
  SELECT
    id,
    upper(name) AS upper_name,
    regexp_extract(name, '([a-z]+)-([0-9]+)', 1) AS prefix,
    date_trunc('month', event_ts) AS event_month,
    CASE
      WHEN note LIKE '%first%' THEN 'early'
      WHEN note LIKE '%third%' THEN 'middle'
      ELSE 'other'
    END AS bucket
  FROM events
)
SELECT event_month, bucket, count(*) AS n, string_agg(prefix, ',' ORDER BY prefix) AS prefixes
FROM prepared
GROUP BY event_month, bucket
ORDER BY event_month, bucket;
SELECT id, upper_name
FROM prepared
WHERE regexp_matches(upper_name, 'A|E')
ORDER BY id;""",
            ),
            (
                "duckdb_nested_list_aggregate",
                "nested_list_aggregate",
                ["duckdb_dql_65", "duckdb_dql_66", "duckdb_dql_81"],
                """DROP TABLE IF EXISTS nested_items;
CREATE TABLE nested_items(
  id INTEGER,
  grp VARCHAR,
  values INTEGER[],
  meta STRUCT(kind VARCHAR, score INTEGER)
);
INSERT INTO nested_items VALUES
  (1, 'a', [1,2,3], {'kind':'x','score':10}),
  (2, 'a', [4,5], {'kind':'y','score':20}),
  (3, 'b', [6,7,8], {'kind':'x','score':30});
WITH exploded AS (
  SELECT
    id,
    grp,
    meta.kind AS kind,
    meta.score AS score,
    value
  FROM nested_items
  CROSS JOIN UNNEST(values) AS u(value)
)
SELECT grp,
       kind,
       list(value ORDER BY value DESC) AS ordered_values,
       histogram(value) AS value_histogram,
       avg(score) AS avg_score
FROM exploded
GROUP BY grp, kind
ORDER BY grp, kind;
SELECT id,
       list_transform(values, lambda x: x * meta.score) AS weighted_values,
       list_filter(values, lambda x: x % 2 = 0) AS even_values
FROM nested_items
ORDER BY id;""",
            ),
            (
                "duckdb_setop_subquery_join",
                "setop_subquery_join",
                ["duckdb_dql_13", "duckdb_dql_14", "duckdb_dql_38"],
                """DROP TABLE IF EXISTS left_t;
DROP TABLE IF EXISTS right_t;
CREATE TABLE left_t(id INTEGER, grp VARCHAR, amount INTEGER);
CREATE TABLE right_t(id INTEGER, grp VARCHAR, amount INTEGER);
INSERT INTO left_t VALUES (1,'a',10), (2,'a',20), (3,'b',30), (4,'c',40);
INSERT INTO right_t VALUES (2,'a',20), (3,'b',35), (5,'d',50);
SELECT id, grp
FROM left_t
INTERSECT
SELECT id, grp
FROM right_t
ORDER BY id;
SELECT id, grp
FROM left_t
EXCEPT
SELECT id, grp
FROM right_t
ORDER BY id;
SELECT l.id, l.grp, l.amount,
       EXISTS (SELECT 1 FROM right_t AS r WHERE r.grp = l.grp AND r.amount >= l.amount) AS has_peer
FROM left_t AS l
WHERE l.amount >= ANY (SELECT amount FROM right_t WHERE grp IN ('a', 'b'))
ORDER BY l.id;""",
            ),
            (
                "duckdb_temp_schema_catalog",
                "temp_schema_catalog",
                ["duckdb_ddl_01", "duckdb_dql_80", "duckdb_dql_86"],
                """CREATE TEMP TABLE temp_metrics(id INTEGER, name VARCHAR, value DOUBLE);
INSERT INTO temp_metrics VALUES
  (1, 'cpu', 0.7),
  (2, 'mem', 0.8),
  (3, 'io', 0.2);
CREATE OR REPLACE TEMP VIEW temp_metric_view AS
SELECT name, value, value > avg(value) OVER () AS above_avg
FROM temp_metrics;
SELECT table_name
FROM information_schema.tables
WHERE table_name LIKE 'temp_%'
ORDER BY table_name;
SELECT name, value, above_avg
FROM temp_metric_view
ORDER BY value DESC;
DESCRIBE temp_metric_view;""",
            ),
        ]
    if dbms == "postgresql":
        setup = """SET search_path TO public;
DROP TABLE IF EXISTS t2 CASCADE;
DROP TABLE IF EXISTS t1 CASCADE;
CREATE TABLE t1(
  id integer PRIMARY KEY,
  parent_id integer,
  grp text NOT NULL,
  name text,
  amount numeric(12,2),
  score integer,
  event_ts timestamptz,
  tags text[],
  payload jsonb,
  active boolean DEFAULT true
);
CREATE TABLE t2 (LIKE t1 INCLUDING DEFAULTS INCLUDING CONSTRAINTS);
INSERT INTO t1 VALUES
  (1,NULL,'a','alpha',10.50,91,'2024-01-01 10:00+00',ARRAY['red','sql'],'{"kind":"root","items":[{"name":"x","qty":3}]}'::jsonb,true),
  (2,1,'a','beta',20.00,82,'2024-01-02 11:00+00',ARRAY['blue'],'{"kind":"leaf","items":[{"name":"y","qty":1}]}'::jsonb,true),
  (3,1,'b','gamma',5.25,74,'2024-01-03 12:00+00',ARRAY['red','json'],'{"kind":"leaf","items":[]}'::jsonb,false),
  (4,2,'b',NULL,NULL,NULL,'2024-01-04 13:00+00',ARRAY[]::text[],'{"kind":"edge"}'::jsonb,true);
INSERT INTO t2 SELECT * FROM t1;"""
        return [
            (
                "postgresql_lateral_distinct_window",
                "planner_lateral_window",
                ["pg_dql_41", "pg_dql_52", "pg_dql_75"],
                setup + """
SELECT DISTINCT ON (a.grp)
       a.grp, a.id, a.name, x.max_score,
       row_number() OVER (PARTITION BY a.grp ORDER BY a.score DESC NULLS LAST) AS rn
FROM t1 AS a
CROSS JOIN LATERAL (
  SELECT max(b.score) AS max_score FROM t2 AS b WHERE b.grp = a.grp
) AS x
ORDER BY a.grp, a.score DESC NULLS LAST;""",
            ),
            (
                "postgresql_recursive_search_cycle",
                "recursive_search_cycle",
                ["pg_dql_56", "pg_dql_57", "pg_dql_76"],
                setup + """
WITH RECURSIVE walk(id, parent_id, depth) AS (
  SELECT id, parent_id, 0 FROM t1 WHERE parent_id IS NULL
  UNION ALL
  SELECT c.id, c.parent_id, w.depth + 1
  FROM t1 AS c JOIN walk AS w ON c.parent_id = w.id
) SEARCH DEPTH FIRST BY id SET traversal_order
  CYCLE id SET is_cycle USING traversal_path
SELECT id, depth, is_cycle, traversal_order
FROM walk ORDER BY traversal_order;""",
            ),
            (
                "postgresql_json_recordset",
                "jsonb_path_recordset",
                ["pg_dql_34", "pg_dql_62", "pg_dql_63"],
                setup + """
SELECT t.id, item.name, item.qty,
       jsonb_path_exists(t.payload, '$.items[*] ? (@.qty >= 2)') AS has_large_item
FROM t1 AS t
LEFT JOIN LATERAL jsonb_to_recordset(
  CASE WHEN jsonb_typeof(t.payload->'items') = 'array'
       THEN t.payload->'items' ELSE '[]'::jsonb END
) AS item(name text, qty integer) ON true
WHERE t.payload @? '$.kind';""",
            ),
            (
                "postgresql_grouping_ordered_set",
                "grouping_ordered_set",
                ["pg_dql_28", "pg_dql_54", "pg_dql_64"],
                setup + """
SELECT grp, active,
       grouping(grp, active) AS grouping_mask,
       count(*) FILTER (WHERE score >= 80) AS high_count,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY score) AS median_score
FROM t1
GROUP BY GROUPING SETS ((grp, active), (grp), ());""",
            ),
            (
                "postgresql_window_frames_ntile",
                "window_frames_ntile",
                ["pg_dql_52", "pg_dql_58", "pg_dql_75"],
                setup + """
SELECT id,
       grp,
       score,
       ntile(3) OVER (ORDER BY score DESC NULLS LAST) AS bucket,
       lag(score) OVER (PARTITION BY grp ORDER BY event_ts) AS prev_score,
       sum(coalesce(score, 0)) OVER (
         PARTITION BY grp
         ORDER BY event_ts
         ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
       ) AS running_score
FROM t1
ORDER BY grp, event_ts;""",
            ),
            (
                "postgresql_indexes_explain",
                "indexes_explain",
                ["pg_ddl_12", "pg_ddl_13", "pg_dql_66"],
                setup + """
CREATE INDEX t1_lower_name_partial ON t1 (lower(name)) WHERE active;
CREATE INDEX t1_grp_score_cover ON t1 (grp, score DESC) INCLUDE (name, amount);
CREATE INDEX t1_payload_gin ON t1 USING gin (payload);
ANALYZE t1;
EXPLAIN (ANALYZE, BUFFERS, VERBOSE, FORMAT JSON)
SELECT id, name, amount FROM t1
WHERE active AND grp = 'a' AND lower(name) LIKE 'a%'
ORDER BY score DESC;""",
            ),
            (
                "postgresql_range_multirange",
                "range_multirange",
                ["pg_ddl_15", "pg_dql_59", "pg_dql_73"],
                """SET search_path TO public;
DROP TABLE IF EXISTS t1 CASCADE;
CREATE TABLE t1(id integer PRIMARY KEY, span int4range, spans int4multirange);
INSERT INTO t1 VALUES
  (1, int4range(1,5,'[)'), int4multirange(int4range(1,5), int4range(8,12))),
  (2, int4range(5,9,'[)'), int4multirange(int4range(5,9), int4range(20,25)));
CREATE INDEX t1_span_gist ON t1 USING gist(span);
SELECT id, lower(span), upper(span), span @> 3,
       spans && int4multirange(int4range(3,10))
FROM t1 WHERE span && int4range(2,8);""",
            ),
            (
                "postgresql_xmltable_xpath",
                "xmltable_xpath",
                ["pg_dql_67", "pg_dql_70", "pg_dql_77"],
                """SET search_path TO public;
DROP TABLE IF EXISTS t1 CASCADE;
CREATE TABLE t1(id integer PRIMARY KEY, doc xml, grp text);
INSERT INTO t1 VALUES
  (1, xmlparse(document '<root><item kind="a" qty="3"/><item kind="b" qty="1"/></root>'), 'a'),
  (2, xmlparse(document '<root><item kind="c" qty="2"/></root>'), 'b');
SELECT t.id,
       x.kind,
       x.qty,
       xpath_exists('/root/item[@qty >= 2]', t.doc) AS has_large
FROM t1 AS t,
LATERAL XMLTABLE(
  '/root/item'
  PASSING t.doc
  COLUMNS
    kind text PATH '@kind',
    qty integer PATH '@qty'
) AS x
ORDER BY t.id, x.kind;""",
            ),
            (
                "postgresql_full_text_rank_highlight",
                "full_text_rank_highlight",
                ["pg_dql_60", "pg_dql_65", "pg_dql_71"],
                """SET search_path TO public;
DROP TABLE IF EXISTS docs CASCADE;
CREATE TABLE docs(
  id integer PRIMARY KEY,
  title text,
  body text,
  tags text[],
  searchable tsvector
);
INSERT INTO docs VALUES
  (1, 'json search', 'jsonb path search and ranking with postgres text search', ARRAY['json','fts'],
   to_tsvector('english', 'jsonb path search and ranking with postgres text search')),
  (2, 'recursive graph', 'recursive cte traversal and cycle detection', ARRAY['cte','graph'],
   to_tsvector('english', 'recursive cte traversal and cycle detection')),
  (3, 'window groups', 'window functions grouping sets and ordered set aggregates', ARRAY['window','group'],
   to_tsvector('english', 'window functions grouping sets and ordered set aggregates'));
CREATE INDEX docs_fts_idx ON docs USING gin (searchable);
SELECT id,
       ts_rank_cd(searchable, plainto_tsquery('english', 'search ranking')) AS rank,
       ts_headline('english', body, plainto_tsquery('english', 'search ranking')) AS snippet
FROM docs
WHERE searchable @@ plainto_tsquery('english', 'search ranking')
ORDER BY rank DESC, id;""",
            ),
            (
                "postgresql_partition_merge",
                "partition_merge",
                ["pg_ddl_14", "pg_dml_11", "pg_dml_12"],
                """SET search_path TO public;
DROP TABLE IF EXISTS t2 CASCADE;
DROP TABLE IF EXISTS t1 CASCADE;
CREATE TABLE t1(id integer, grp text, score integer) PARTITION BY RANGE(id);
CREATE TABLE t1_low PARTITION OF t1 FOR VALUES FROM (0) TO (100);
CREATE TABLE t1_high PARTITION OF t1 FOR VALUES FROM (100) TO (200);
CREATE TABLE t2(id integer PRIMARY KEY, grp text, score integer);
INSERT INTO t1 VALUES (1,'a',10),(101,'b',20);
INSERT INTO t2 VALUES (1,'a',11),(2,'c',30),(101,'b',0);
MERGE INTO t1 AS dst
USING t2 AS src ON dst.id = src.id
WHEN MATCHED AND src.score = 0 THEN DELETE
WHEN MATCHED THEN UPDATE SET score = src.score
WHEN NOT MATCHED THEN INSERT(id,grp,score) VALUES(src.id,src.grp,src.score)
RETURNING merge_action(), dst.id, dst.score;
SELECT tableoid::regclass, * FROM t1 ORDER BY id;""",
            ),
            (
                "postgresql_copy_prepare_sample",
                "copy_prepare_sample",
                ["pg_dml_13", "pg_dql_61", "pg_dql_68"],
                setup + """
PREPARE q(text, integer) AS
  SELECT id, grp, score FROM t1
  WHERE grp = $1 AND score >= $2 ORDER BY score DESC NULLS LAST;
EXECUTE q('a', 70);
DEALLOCATE q;
SELECT * FROM t1 TABLESAMPLE BERNOULLI (50) REPEATABLE (42);
COPY (SELECT id, name, score FROM t1 ORDER BY id)
TO STDOUT WITH (FORMAT CSV, HEADER);""",
            ),
            (
                "postgresql_partition_window_json",
                "partition_window_json",
                ["pg_ddl_14", "pg_dql_52", "pg_dql_63"],
                """SET search_path TO public;
DROP TABLE IF EXISTS sales CASCADE;
CREATE TABLE sales(
  id integer,
  region text,
  event_month date,
  amount numeric,
  payload jsonb
) PARTITION BY LIST(region);
CREATE TABLE sales_east PARTITION OF sales FOR VALUES IN ('east');
CREATE TABLE sales_west PARTITION OF sales FOR VALUES IN ('west');
INSERT INTO sales VALUES
  (1, 'east', DATE '2024-01-01', 10, '{"channel":"web","items":[1,2]}'::jsonb),
  (2, 'east', DATE '2024-02-01', 25, '{"channel":"store","items":[3]}'::jsonb),
  (3, 'west', DATE '2024-01-01', 12, '{"channel":"web","items":[]}'::jsonb),
  (4, 'west', DATE '2024-03-01', 30, '{"channel":"partner","items":[4,5]}'::jsonb);
SELECT region,
       event_month,
       amount,
       sum(amount) OVER (PARTITION BY region ORDER BY event_month) AS running_amount,
       jsonb_path_exists(payload, '$.items[*] ? (@ >= 4)') AS has_large_item
FROM sales
ORDER BY region, event_month;""",
            ),
        ]
    if dbms != "sqlite":
        return []
    return [
        (
            "sqlite_planner_covering_index",
            "planner_index",
            ["sqlite_dql_42", "sqlite_dql_57"],
            """-- partition: sqlite_planner_covering_index
DROP TABLE IF EXISTS pi_orders;
CREATE TABLE pi_orders(
  id INTEGER PRIMARY KEY,
  customer TEXT NOT NULL,
  region TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  total REAL NOT NULL
) WITHOUT ROWID;
INSERT INTO pi_orders VALUES
  (1, 'alice', 'east', 'open', '2024-01-01 10:00:00', 120.5),
  (2, 'bob', 'west', 'open', '2024-01-02 11:00:00', 80.0),
  (3, 'carol', 'east', 'closed', '2024-01-03 12:00:00', 42.0),
  (4, 'dave', 'north', 'open', '2024-01-04 13:00:00', 150.0);
CREATE INDEX pi_orders_cov_idx ON pi_orders(region, status, total DESC, customer);
ANALYZE;
EXPLAIN QUERY PLAN
SELECT region, count(*), sum(total), group_concat(customer, ',' ORDER BY total DESC)
FROM pi_orders
WHERE status = 'open' AND region IN ('east', 'north')
GROUP BY region
ORDER BY region;
SELECT region, total, customer FROM pi_orders INDEXED BY pi_orders_cov_idx
WHERE status = 'open' AND total >= 80
ORDER BY region, total DESC;
""",
        ),
        (
            "sqlite_json_recursive_only",
            "json_recursive",
            ["sqlite_dql_27", "sqlite_dql_41", "sqlite_dql_59"],
            """-- partition: sqlite_json_recursive_only
DROP TABLE IF EXISTS jr_docs;
CREATE TABLE jr_docs(id INTEGER PRIMARY KEY, parent_id INTEGER, doc TEXT NOT NULL);
INSERT INTO jr_docs VALUES
  (1, NULL, '{"name":"root","items":[{"k":"x","v":1}]}'),
  (2, 1, '{"name":"branch","items":[{"k":"y","v":2}]}'),
  (3, 2, '{"name":"leaf","items":[{"k":"z","v":3}]}'),
  (4, 2, '{"name":"leaf2","items":[]}');
WITH RECURSIVE walk(id, parent_id, depth, path) AS (
  SELECT id, parent_id, 0, printf('/%d', id) FROM jr_docs WHERE parent_id IS NULL
  UNION ALL
  SELECT jr_docs.id, jr_docs.parent_id, walk.depth + 1, walk.path || '/' || jr_docs.id
  FROM jr_docs JOIN walk ON jr_docs.parent_id = walk.id
  WHERE walk.depth < 6
),
items AS (
  SELECT jr_docs.id, json_extract(json_each.value, '$.k') AS k,
         json_extract(json_each.value, '$.v') AS v
  FROM jr_docs, json_each(jr_docs.doc, '$.items')
)
SELECT walk.id, walk.depth, items.k, items.v,
       row_number() OVER (PARTITION BY walk.depth ORDER BY items.v DESC) AS rn,
       json_group_array(items.k) OVER (
         PARTITION BY walk.depth ORDER BY items.k
         ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
       ) AS ordered_keys
FROM walk LEFT JOIN items ON items.id = walk.id
ORDER BY walk.depth, rn;
""",
        ),
        (
            "sqlite_storage_txn_triggers",
            "storage_txn",
            ["sqlite_ddl_02", "sqlite_dml_03", "sqlite_dql_47"],
            """-- partition: sqlite_storage_txn_triggers
PRAGMA foreign_keys = ON;
DROP TABLE IF EXISTS st_child;
DROP TABLE IF EXISTS st_parent;
CREATE TABLE st_parent(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  score INTEGER CHECK(score BETWEEN 0 AND 100)
) STRICT;
CREATE TABLE st_child(
  parent_id INTEGER NOT NULL REFERENCES st_parent(id) ON UPDATE CASCADE,
  seq INTEGER NOT NULL,
  note TEXT DEFAULT 'new',
  total INTEGER GENERATED ALWAYS AS (parent_id + seq) STORED,
  PRIMARY KEY(parent_id, seq)
) WITHOUT ROWID;
CREATE TRIGGER st_parent_ai AFTER INSERT ON st_parent BEGIN
  UPDATE st_parent SET score = min(100, score + 1) WHERE id = new.id;
END;
CREATE TRIGGER st_child_ai AFTER INSERT ON st_child BEGIN
  UPDATE st_parent SET score = min(100, score + new.seq) WHERE id = new.parent_id;
END;
BEGIN IMMEDIATE;
INSERT INTO st_parent(id, name, score) VALUES (1, 'root', 90), (2, 'leaf', 70);
INSERT INTO st_child(parent_id, seq, note) VALUES (1, 1, 'alpha');
INSERT INTO st_child(parent_id, seq) VALUES (1, 2);
INSERT INTO st_parent(id, name, score) VALUES (1, 'root2', 95)
  ON CONFLICT(id) DO UPDATE SET score = excluded.score
  RETURNING id, score;
SAVEPOINT st_sp;
UPDATE st_parent SET id = id + 10 WHERE id = 2;
ROLLBACK TO st_sp;
RELEASE st_sp;
COMMIT;
PRAGMA foreign_key_check;
SELECT st_parent.id, st_child.seq, st_child.total
FROM st_parent LEFT JOIN st_child ON st_child.parent_id = st_parent.id
ORDER BY st_parent.id, st_child.seq;
""",
        ),
        (
            "sqlite_shell_pragma_cli",
            "shell_pragma_cli",
            ["sqlite_pragmas_01", "sqlite_dql_57", "sqlite_cli_01"],
            """-- partition: sqlite_shell_pragma_cli
.bail on
.headers on
.mode column
.nullvalue NULL
.open :memory:
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = MEMORY;
PRAGMA cache_size = -2000;
CREATE TABLE cli_cfg(id INTEGER PRIMARY KEY, key TEXT UNIQUE, value TEXT NOT NULL);
INSERT INTO cli_cfg VALUES
  (1, 'alpha', '10'),
  (2, 'beta', NULL),
  (3, 'gamma', '30');
CREATE INDEX cli_cfg_key_idx ON cli_cfg(key);
EXPLAIN QUERY PLAN
SELECT key, concat_ws(':', key, coalesce(value, 'missing')) AS rendered
FROM cli_cfg
WHERE key IN ('alpha', 'gamma')
ORDER BY key;
.schema cli_cfg
SELECT key, value, strftime('%F %T', 'now') AS snapshot
FROM cli_cfg
WHERE value IS NOT NULL;
.show
""",
        ),
    ]


def _postgresql_recovery_seed(
    selection: Optional[GuidedSelection],
    index: int,
) -> Tuple[str, str, List[str], str]:
    """Choose a stable feature-shaped seed after malformed LLM output."""
    seeds = _forced_generation_seeds("postgresql")
    text = ""
    if selection is not None:
        text = (
            f"{selection.functional_name} {selection.syntactic_subregion} "
            f"{selection.syntax_path_example}"
        ).lower()
    routes = (
        (("json", "jsonb", "recordset", "path", "array"), [2, 9]),
        (("recursive", "cycle", "search", "cte"), [1]),
        (("group", "aggregate", "having", "ordered set", "grouping"), [3]),
        (("window", "rank", "lag", "lead", "ntile", "frame"), [4, 9]),
        (("index", "explain", "include", "partial"), [5]),
        (("range", "multirange", "exclude"), [6]),
        (("xml", "xmltable", "xpath"), [7]),
        (("full text", "text search", "tsquery", "tsvector", "headline"), [8]),
        (("partition", "merge", "returning"), [9, 10]),
        (("copy", "prepare", "sample", "tablesample"), [10]),
        (("join", "lateral", "distinct", "order"), [0, 4]),
    )
    candidate_indices: List[int] = []
    for keywords, route_indices in routes:
        if any(keyword in text for keyword in keywords):
            candidate_indices.extend(route_indices)
    if not candidate_indices:
        candidate_indices = list(range(len(seeds)))
    selected_idx = candidate_indices[index % len(candidate_indices)]
    name, partition, rules, sql = seeds[selected_idx]
    return (
        f"{name}_recovery",
        partition,
        rules,
        f"-- recovery_case: {index}\n{sql}\nSELECT {index}::integer AS recovery_case_id;\n",
    )


def _sqlite_subsystem_probe_sql(
    attempt_index: int, rule_ids: List[str]
) -> Tuple[str, str, str]:
    """Return a deterministic SQLite subsystem probe used as its own test case."""
    suffix = f"{attempt_index:04d}"
    mode = attempt_index % 16
    rules = "+".join(rule_ids) if rule_ids else "none"
    header = f"\n-- GuidedExploration SQLite subsystem probe {suffix} ({rules})\n"
    if mode == 0:
        return "partial_expression_index", "planner_index", header + f"""DROP TABLE IF EXISTS ge_probe_{suffix};
CREATE TABLE ge_probe_{suffix}(
  id INTEGER PRIMARY KEY,
  grp TEXT,
  name TEXT,
  amount REAL,
  payload TEXT
);
INSERT INTO ge_probe_{suffix} VALUES
  (1, 'a', 'alpha', 1.5, '{{"k":1}}'),
  (2, 'a', 'bravo', 2.5, '{{"k":2}}'),
  (3, 'b', 'charlie', NULL, '{{"k":3}}');
CREATE INDEX ge_probe_{suffix}_expr_idx
  ON ge_probe_{suffix}(substr(name, 1, 1), amount)
  WHERE amount IS NOT NULL;
EXPLAIN QUERY PLAN
SELECT p.id, p.name
FROM ge_probe_{suffix} AS p
WHERE substr(p.name, 1, 1) IN ('a', 'b')
  AND EXISTS (
    SELECT 1 FROM ge_probe_{suffix} AS q
    WHERE q.grp = p.grp AND ifnull(q.amount, 0) >= ifnull(p.amount, 0)
  )
ORDER BY p.grp, p.id;
SELECT p.grp, COUNT(*) AS c
FROM ge_probe_{suffix} AS p
GROUP BY p.grp
HAVING c >= 1;
"""
    if mode == 1:
        return "json_virtual_table_walk", "json", header + f"""DROP TABLE IF EXISTS ge_json_{suffix};
CREATE TABLE ge_json_{suffix}(
  id INTEGER PRIMARY KEY,
  data TEXT CHECK (json_valid(data))
);
INSERT INTO ge_json_{suffix} VALUES
  (1, '{{"items":[{{"k":"a","v":1}},{{"k":"b","v":2}}]}}'),
  (2, '{{"items":[{{"k":"c","v":3}}]}}');
SELECT j.id, each.key, json_extract(each.value, '$.k') AS k
FROM ge_json_{suffix} AS j, json_each(j.data, '$.items') AS each
WHERE EXISTS (
  SELECT 1 FROM json_tree(j.data) AS tree
  WHERE tree.type IN ('integer', 'text')
)
ORDER BY j.id, each.key;
SELECT id FROM ge_json_{suffix}
WHERE json_type(data, '$.items') = 'array'
INTERSECT
SELECT id FROM ge_json_{suffix}
WHERE json_array_length(json_extract(data, '$.items')) >= 1;
"""
    if mode == 2:
        return "trigger_conflict_case", "trigger_conflict", header + f"""DROP TRIGGER IF EXISTS ge_conflict_{suffix}_ai;
DROP TABLE IF EXISTS ge_conflict_log_{suffix};
DROP TABLE IF EXISTS ge_conflict_{suffix};
CREATE TABLE ge_conflict_{suffix}(
  id INTEGER PRIMARY KEY,
  v INTEGER UNIQUE ON CONFLICT IGNORE,
  note TEXT DEFAULT 'seed'
);
CREATE TABLE ge_conflict_log_{suffix}(id INTEGER, old_note TEXT, new_note TEXT);
CREATE TRIGGER ge_conflict_{suffix}_ai
AFTER INSERT ON ge_conflict_{suffix}
BEGIN
  INSERT INTO ge_conflict_log_{suffix} VALUES (new.id, NULL, new.note);
END;
INSERT OR IGNORE INTO ge_conflict_{suffix}(id, v, note)
VALUES (1, 10, 'a'), (2, 10, 'duplicate'), (3, 30, 'c');
UPDATE ge_conflict_{suffix}
SET note = CASE WHEN v >= 20 THEN 'large' ELSE 'small' END
WHERE id IN (SELECT id FROM ge_conflict_{suffix} WHERE v IS NOT NULL);
SELECT id, v, note FROM ge_conflict_{suffix}
WHERE note IS NOT NULL
ORDER BY CASE note WHEN 'small' THEN 0 ELSE 1 END, id;
"""
    if mode == 3:
        return "recursive_cte_window", "cte_window", header + f"""WITH RECURSIVE ge_n_{suffix}(n, path) AS (
  SELECT 1, '1'
  UNION ALL
  SELECT n + 1, path || ',' || (n + 1)
  FROM ge_n_{suffix}
  WHERE n < 6
)
SELECT n, path FROM ge_n_{suffix}
WHERE n IN (SELECT n FROM ge_n_{suffix} WHERE n % 2 = 0)
UNION ALL
SELECT n, path FROM ge_n_{suffix}
WHERE n IN (SELECT n FROM ge_n_{suffix} WHERE n % 3 = 0)
ORDER BY n, path;
WITH ge_vals_{suffix}(x) AS (VALUES (1), (2), (3), (4))
SELECT x, SUM(x) OVER (ORDER BY x ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) AS rolling
FROM ge_vals_{suffix}
WHERE x BETWEEN 1 AND 4;
"""
    if mode == 4:
        return "view_collation_pattern", "collation_view", header + f"""DROP VIEW IF EXISTS ge_view_{suffix};
DROP TABLE IF EXISTS ge_text_{suffix};
CREATE TABLE ge_text_{suffix}(
  id INTEGER PRIMARY KEY,
  txt TEXT COLLATE NOCASE,
  marker TEXT
);
INSERT INTO ge_text_{suffix} VALUES
  (1, 'Alpha', NULL),
  (2, 'beta', 'b'),
  (3, 'gamma', 'g');
CREATE VIEW ge_view_{suffix} AS
SELECT id, txt, coalesce(marker, 'missing') AS marker
FROM ge_text_{suffix}
WHERE txt GLOB '[A-Za-z]*' OR marker IS NULL;
SELECT * FROM ge_view_{suffix}
WHERE txt LIKE 'a%' COLLATE NOCASE
   OR marker IN (SELECT marker FROM ge_view_{suffix} WHERE marker <> 'missing')
ORDER BY id DESC;
"""
    if mode == 5:
        return "without_rowid_foreign_key", "constraints_storage", header + f"""PRAGMA foreign_keys = ON;
DROP TABLE IF EXISTS ge_child_{suffix};
DROP TABLE IF EXISTS ge_parent_{suffix};
CREATE TABLE ge_parent_{suffix}(
  a INTEGER,
  b TEXT,
  payload TEXT,
  PRIMARY KEY(a, b)
) WITHOUT ROWID;
CREATE TABLE ge_child_{suffix}(
  id INTEGER PRIMARY KEY,
  a INTEGER,
  b TEXT,
  value INTEGER CHECK(value BETWEEN 0 AND 100),
  FOREIGN KEY(a, b) REFERENCES ge_parent_{suffix}(a, b)
    ON UPDATE CASCADE ON DELETE SET NULL
);
INSERT INTO ge_parent_{suffix} VALUES (1, 'x', 'one'), (2, 'y', 'two');
INSERT INTO ge_child_{suffix}(id, a, b, value) VALUES (1, 1, 'x', 10), (2, 2, 'y', 90);
UPDATE ge_parent_{suffix} SET a = 3 WHERE a = 2 AND b = 'y';
SELECT c.id, p.payload, c.value
FROM ge_child_{suffix} AS c LEFT JOIN ge_parent_{suffix} AS p
  ON p.a = c.a AND p.b = c.b
WHERE c.value IS NOT NULL
ORDER BY c.id;
"""
    if mode == 6:
        return "generated_column_upsert", "generated_upsert", header + f"""DROP TABLE IF EXISTS ge_gen_{suffix};
CREATE TABLE ge_gen_{suffix}(
  id INTEGER PRIMARY KEY,
  raw TEXT NOT NULL,
  raw_len INTEGER GENERATED ALWAYS AS (length(raw)) STORED,
  tag TEXT UNIQUE
);
CREATE INDEX ge_gen_{suffix}_len_idx ON ge_gen_{suffix}(raw_len DESC);
INSERT INTO ge_gen_{suffix}(id, raw, tag) VALUES (1, 'alpha', 'a'), (2, 'beta', 'b');
INSERT INTO ge_gen_{suffix}(id, raw, tag) VALUES (3, 'bravo', 'b')
ON CONFLICT(tag) DO UPDATE SET raw = excluded.raw || ':' || ge_gen_{suffix}.raw;
SELECT id, raw, raw_len, tag
FROM ge_gen_{suffix}
WHERE raw_len >= 4
ORDER BY raw_len DESC, id;
"""
    if mode == 7:
        return "temp_attach_schema", "temp_attach", header + f"""ATTACH DATABASE ':memory:' AS ge_aux_{suffix};
CREATE TEMP TABLE ge_temp_{suffix}(id INTEGER PRIMARY KEY, v TEXT);
CREATE TABLE ge_aux_{suffix}.aux_t(id INTEGER PRIMARY KEY, v TEXT);
INSERT INTO ge_temp_{suffix} VALUES (1, 'local'), (2, 'shared');
INSERT INTO ge_aux_{suffix}.aux_t VALUES (2, 'remote'), (3, 'aux');
SELECT t.id, t.v, a.v
FROM ge_temp_{suffix} AS t LEFT JOIN ge_aux_{suffix}.aux_t AS a
  ON a.id = t.id
WHERE t.id >= 1
UNION ALL
SELECT a.id, NULL, a.v
FROM ge_aux_{suffix}.aux_t AS a
WHERE NOT EXISTS (SELECT 1 FROM ge_temp_{suffix} AS t WHERE t.id = a.id)
ORDER BY 1;
DETACH DATABASE ge_aux_{suffix};
"""
    if mode == 8:
        return "pragma_analyze_schema", "pragma_stats", header + f"""DROP TABLE IF EXISTS ge_stat_{suffix};
CREATE TABLE ge_stat_{suffix}(id INTEGER PRIMARY KEY, k TEXT, v INTEGER);
CREATE INDEX ge_stat_{suffix}_kv ON ge_stat_{suffix}(k, v);
INSERT INTO ge_stat_{suffix} VALUES
  (1, 'a', 1), (2, 'a', 2), (3, 'b', 3), (4, 'c', 4);
ANALYZE;
PRAGMA table_info(ge_stat_{suffix});
PRAGMA index_list(ge_stat_{suffix});
SELECT name, type
FROM sqlite_schema
WHERE tbl_name = 'ge_stat_{suffix}' OR name LIKE 'ge_stat_{suffix}%'
ORDER BY type, name;
EXPLAIN QUERY PLAN SELECT * FROM ge_stat_{suffix} WHERE k = 'a' AND v > 0;
"""
    if mode == 9:
        return "savepoint_replace_delete", "transaction_conflict", header + f"""DROP TABLE IF EXISTS ge_tx_{suffix};
CREATE TABLE ge_tx_{suffix}(id INTEGER PRIMARY KEY, code TEXT UNIQUE, note TEXT);
SAVEPOINT ge_sp_{suffix};
INSERT INTO ge_tx_{suffix} VALUES (1, 'a', 'first'), (2, 'b', 'second');
INSERT OR REPLACE INTO ge_tx_{suffix} VALUES (3, 'b', 'replacement');
DELETE FROM ge_tx_{suffix}
WHERE id IN (SELECT id FROM ge_tx_{suffix} WHERE note LIKE 'first%');
RELEASE ge_sp_{suffix};
SELECT id, code, note
FROM ge_tx_{suffix}
WHERE code IS NOT NULL
ORDER BY id;
"""
    if mode == 10:
        return "alter_table_rename_drop", "alter_schema", header + f"""DROP VIEW IF EXISTS ge_alter_view_{suffix};
DROP TABLE IF EXISTS ge_alter_{suffix};
CREATE TABLE ge_alter_{suffix}(id INTEGER PRIMARY KEY, a TEXT, b INTEGER DEFAULT 7);
INSERT INTO ge_alter_{suffix}(id, a) VALUES (1, 'one'), (2, 'two');
ALTER TABLE ge_alter_{suffix} RENAME COLUMN a TO label;
ALTER TABLE ge_alter_{suffix} ADD COLUMN c TEXT DEFAULT 'added';
CREATE VIEW ge_alter_view_{suffix} AS
SELECT id, label, b, c FROM ge_alter_{suffix} WHERE b >= 0;
SELECT * FROM ge_alter_view_{suffix} ORDER BY id;
"""
    if mode == 11:
        return "pragma_journal_integrity", "pragma_maintenance", header + f"""PRAGMA user_version = {attempt_index + 1};
PRAGMA application_id = 1196446287;
PRAGMA cache_size = -2000;
PRAGMA temp_store = MEMORY;
PRAGMA journal_mode;
PRAGMA synchronous;
DROP TABLE IF EXISTS ge_maint_{suffix};
CREATE TABLE ge_maint_{suffix}(id INTEGER PRIMARY KEY, v TEXT UNIQUE);
INSERT OR IGNORE INTO ge_maint_{suffix} VALUES (1, 'a'), (2, 'b'), (3, 'b');
PRAGMA integrity_check;
PRAGMA quick_check;
SELECT * FROM ge_maint_{suffix} ORDER BY id;
"""
    if mode == 12:
        return "vacuum_page_rewrite", "vacuum_maintenance", header + f"""DROP TABLE IF EXISTS ge_vac_{suffix};
CREATE TABLE ge_vac_{suffix}(id INTEGER PRIMARY KEY, payload TEXT);
INSERT INTO ge_vac_{suffix}
WITH RECURSIVE n(x) AS (
  SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 20
)
SELECT x, printf('payload-%04d-%s', x, hex(randomblob(4))) FROM n;
DELETE FROM ge_vac_{suffix} WHERE id % 3 = 0;
VACUUM;
SELECT COUNT(*), MIN(id), MAX(id) FROM ge_vac_{suffix};
"""
    if mode == 13:
        return "strict_table_checks", "strict_constraints", header + f"""DROP TABLE IF EXISTS ge_strict_{suffix};
CREATE TABLE ge_strict_{suffix}(
  id INTEGER PRIMARY KEY,
  qty INTEGER NOT NULL CHECK(qty >= 0),
  note TEXT
) STRICT;
INSERT INTO ge_strict_{suffix}(id, qty, note) VALUES (1, 0, 'zero'), (2, 5, 'five');
UPDATE ge_strict_{suffix}
SET qty = qty + CASE WHEN note LIKE 'f%' THEN 10 ELSE 1 END
WHERE id IN (SELECT id FROM ge_strict_{suffix});
SELECT id, typeof(qty), qty, note FROM ge_strict_{suffix} ORDER BY id;
"""
    if mode == 14:
        return "recursive_trigger_cascade", "recursive_trigger", header + f"""PRAGMA recursive_triggers = ON;
DROP TRIGGER IF EXISTS ge_rt_{suffix}_au;
DROP TABLE IF EXISTS ge_rt_{suffix};
CREATE TABLE ge_rt_{suffix}(id INTEGER PRIMARY KEY, depth INTEGER, note TEXT);
CREATE TRIGGER ge_rt_{suffix}_au
AFTER UPDATE ON ge_rt_{suffix}
WHEN new.depth < 3
BEGIN
  UPDATE ge_rt_{suffix} SET depth = new.depth + 1, note = note || ':' || new.depth
  WHERE id = new.id;
END;
INSERT INTO ge_rt_{suffix} VALUES (1, 0, 'seed');
UPDATE ge_rt_{suffix} SET depth = 1 WHERE id = 1;
SELECT * FROM ge_rt_{suffix};
"""
    return "partial_unique_conflict", "partial_unique_index", header + f"""DROP TABLE IF EXISTS ge_pu_{suffix};
CREATE TABLE ge_pu_{suffix}(id INTEGER PRIMARY KEY, k TEXT, active INTEGER, payload TEXT);
CREATE UNIQUE INDEX ge_pu_{suffix}_uniq_active
  ON ge_pu_{suffix}(k) WHERE active = 1;
INSERT INTO ge_pu_{suffix} VALUES (1, 'a', 1, 'first'), (2, 'a', 0, 'inactive');
INSERT INTO ge_pu_{suffix}(id, k, active, payload) VALUES (3, 'a', 1, 'replace')
ON CONFLICT(k) WHERE active = 1 DO UPDATE SET payload = excluded.payload || ':' || ge_pu_{suffix}.payload;
SELECT id, k, active, payload
FROM ge_pu_{suffix}
WHERE active IN (0, 1)
ORDER BY active DESC, id;
"""


def _sqlite_coverage_probe_sql(attempt_index: int, rule_ids: List[str]) -> str:
    """Backward-compatible SQL-only wrapper for local probe tests."""
    _, _, sql = _sqlite_subsystem_probe_sql(attempt_index, rule_ids)
    return sql


def _sqlite_sql_subsystems(sql: str) -> Dict[str, Any]:
    """Best-effort SQLite subsystem classification from SQL/shell features."""
    text = (sql or "").lower()
    labels: List[str] = []
    evidence: List[str] = []

    def mark(label: str, *tokens: str) -> None:
        for token in tokens:
            if token in text:
                if label not in labels:
                    labels.append(label)
                if token not in evidence:
                    evidence.append(token)
                break

    mark("planner", "explain query plan", "indexed by", "analyze", "pragma optimize")
    mark("aggregate_window", "group by", "having", "string_agg", "group_concat", "over (", "row_number() over")
    mark("json", "json_extract", "json_each", "json_group_array", "json(")
    mark("recursive_cte", "with recursive")
    mark("virtual_table", "using fts5", "using rtree", "virtual table", "match ")
    mark("storage_schema", "create table", "drop table", "without rowid", "strict")
    mark("index", "create index", "partial", "indexed by")
    mark("generated_column", "generated always")
    mark("constraints_fk", "foreign key", "references ", "check(", "check (", "not null", "unique")
    mark("trigger", "create trigger", "recursive_triggers")
    mark("upsert_returning", "on conflict", "returning")
    mark("transaction", "begin ", "commit", "rollback", "savepoint", "release ")
    mark("wal_vacuum", "journal_mode = wal", "wal_checkpoint", "vacuum")
    mark("pragma_meta", "pragma ", "table_xinfo", "index_list", "foreign_key_check", "integrity_check", "quick_check")
    mark("datetime_textfunc", "strftime(", "concat_ws(", "concat(")
    mark("shell_dotcmd", "\n.", ".bail", ".headers", ".mode", ".once", ".import", ".schema", ".backup", ".open", ".eqp", ".stats", ".parameter", ".dbconfig", ".fullschema")
    mark("shell_io", ".once", ".output", ".import", ".backup", ".save", ".open")

    return {
        "labels": labels,
        "evidence": evidence[:16],
        "primary": labels[0] if labels else "uncategorized",
    }


def _verify_sqlite_coverage_mapping(
    *,
    target: Any,
    coverage_tracker: CoverageTracker,
    run_dir: str,
    logger: Logger,
    abort_on_failure: bool,
) -> bool:
    """Verify that the configured sqlite3 binary writes .gcda into build_dir."""
    sqlite_exe = getattr(target, "coverage_sqlite_path", None) or getattr(
        target, "sqlite_path", ""
    )
    build_dir = getattr(target, "coverage_build_dir", None)
    logger.info(
        "SQLite coverage mapping preflight: "
        f"sqlite_exe={sqlite_exe} | sqlite_real={os.path.realpath(str(sqlite_exe)) if sqlite_exe else ''} | "
        f"build_dir={build_dir} | build_real={os.path.realpath(str(build_dir)) if build_dir else ''}"
    )
    artifact_inventory = coverage_tracker.coverage_artifact_inventory()
    logger.info(
        "SQLite coverage build inventory: "
        f"gcno_count={artifact_inventory.get('gcno_count', 0)} | "
        f"compiled_units={artifact_inventory.get('compiled_units', [])} | "
        f"gcno_files={artifact_inventory.get('gcno_files', [])}"
    )
    coverage_tracker.reset_runtime_counters(reason="sqlite coverage mapping preflight")
    before = coverage_tracker.gcda_snapshot()
    smoke_path = os.path.join(run_dir, "00_sqlite_coverage_mapping_smoke.fuzz")
    smoke_sql = """-- GuidedExploration coverage mapping smoke test
.bail on
.headers on
.mode list
CREATE TABLE ge_mapping_smoke(id INTEGER PRIMARY KEY, txt TEXT);
INSERT INTO ge_mapping_smoke VALUES (1, 'coverage'), (2, 'mapping');
SELECT id, upper(txt) FROM ge_mapping_smoke WHERE id IN (1, 2) ORDER BY id;
"""
    with open(smoke_path, "w", encoding="utf-8") as f:
        f.write(smoke_sql)
    res, err = target.validate_sql(smoke_path)
    label = _result_label(res)
    after = coverage_tracker.gcda_snapshot()
    cov = coverage_tracker.collect(label="coverage_mapping_smoke")
    overall = cov.get("overall") or {}
    lines_hit = int(overall.get("lines_hit", 0))
    branches_hit = int(overall.get("branches_hit", 0))
    gcda_created = int(after.get("count", 0)) > int(before.get("count", 0))
    gcda_present = int(after.get("count", 0)) > 0
    coverage_nonzero = lines_hit > 0 or branches_hit > 0
    mapping_ok = label == "SAFE" and gcda_present and coverage_nonzero
    logger.info(
        "SQLite coverage mapping preflight result: "
        f"label={label} | gcda_before={before} | gcda_after={after} | "
        f"gcda_created={gcda_created} | lines_hit={lines_hit} | branches_hit={branches_hit} | "
        f"mapping_ok={mapping_ok}"
    )
    if not mapping_ok:
        msg = (
            "SQLite coverage mapping failed: the configured coverage_sqlite_path did not "
            "produce readable .gcda coverage under target.coverage_build_dir. "
            "This makes branch coverage appear frozen. Use the build directory that belongs "
            "to the configured sqlite3 binary, or rebuild sqlite3 with --coverage in the "
            "configured coverage_build_dir. "
            f"sqlite_exe={sqlite_exe}; build_dir={build_dir}; smoke_result={label}; "
            f"error={(err or '')[:200]}"
        )
        logger.info(msg)
        if abort_on_failure:
            raise SystemExit(msg)
        return False
    coverage_tracker.reset_runtime_counters(reason="start actual GuidedExploration run")
    return True


def _sqlite_force_exploration_sql(
    case_index: int,
    rule_ids: List[str],
    artifact_dir: str,
) -> Tuple[str, str, str]:
    """Return a high-pressure SQLite shell/engine exploration case.

    These cases intentionally exercise sqlite3 shell dot-commands, diagnostics,
    optional virtual tables, and controlled error paths that ordinary SQL
    mutation rarely reaches. Some cases may fail on builds without optional
    modules; they are still useful because error-handling paths can add coverage.
    """
    suffix = f"{case_index:04d}"
    mode = case_index % 24
    rules = "+".join(rule_ids) if rule_ids else "none"
    safe_dir = artifact_dir.replace("\\", "/")
    out_txt = f"{safe_dir}/force_{suffix}.txt"
    backup_db = f"{safe_dir}/force_{suffix}_backup.db"
    save_db = f"{safe_dir}/force_{suffix}_save.db"
    csv_file = f"{safe_dir}/force_{suffix}.csv"
    header = f"-- GuidedExploration SQLite FORCE case {suffix} ({rules})\n"

    if mode == 0:
        return "shell_output_modes", "shell_modes", header + f""".bail on
.headers on
.nullvalue NULL_VALUE
.separator |
.mode list
CREATE TABLE force_mode_{suffix}(id INTEGER PRIMARY KEY, txt TEXT, val REAL);
INSERT INTO force_mode_{suffix} VALUES (1, 'alpha', 1.5), (2, NULL, -2.25), (3, 'comma,value', 0.0);
SELECT * FROM force_mode_{suffix} ORDER BY id;
.mode quote
SELECT txt, val FROM force_mode_{suffix} ORDER BY id DESC;
.mode csv
SELECT id, txt, val FROM force_mode_{suffix};
.mode column
.width 6 18 10
SELECT id, coalesce(txt, 'fallback') AS txt, val FROM force_mode_{suffix};
"""
    if mode == 1:
        return "shell_schema_introspection", "shell_schema", header + f""".bail on
CREATE TABLE force_schema_{suffix}(id INTEGER PRIMARY KEY, parent INTEGER, name TEXT UNIQUE);
CREATE INDEX force_schema_{suffix}_name ON force_schema_{suffix}(name COLLATE NOCASE);
CREATE VIEW force_schema_{suffix}_view AS SELECT id, name FROM force_schema_{suffix} WHERE parent IS NULL;
CREATE TRIGGER force_schema_{suffix}_ai AFTER INSERT ON force_schema_{suffix}
BEGIN
  UPDATE force_schema_{suffix} SET parent = new.id WHERE id = new.id AND parent IS NULL;
END;
INSERT INTO force_schema_{suffix}(id, parent, name) VALUES (1, NULL, 'root'), (2, 1, 'leaf');
.databases
.tables
.indexes force_schema_{suffix}
.schema force_schema_{suffix}
.schema force_schema_{suffix}_view
.fullschema
SELECT * FROM force_schema_{suffix}_view;
"""
    if mode == 2:
        return "shell_eqp_explain_stats", "shell_diagnostics", header + f""".bail on
.eqp full
.explain auto
.stats on
CREATE TABLE force_plan_{suffix}(id INTEGER PRIMARY KEY, k TEXT, v INTEGER);
CREATE INDEX force_plan_{suffix}_kv ON force_plan_{suffix}(k, v);
INSERT INTO force_plan_{suffix} VALUES (1, 'a', 10), (2, 'a', 20), (3, 'b', 30);
EXPLAIN SELECT * FROM force_plan_{suffix} WHERE k = 'a' AND v > 0;
SELECT * FROM force_plan_{suffix} WHERE k = 'a' AND v IN (SELECT v FROM force_plan_{suffix} WHERE v >= 10);
.stats off
.eqp off
"""
    if mode == 3:
        return "shell_parameters_limits", "shell_parameters", header + f""".bail on
.parameter init
.parameter set @min 2
.parameter set @label 'force'
.parameter list
.limit
.dbconfig
CREATE TABLE force_param_{suffix}(id INTEGER PRIMARY KEY, label TEXT);
INSERT INTO force_param_{suffix} VALUES (1, 'skip'), (2, 'force'), (3, 'force');
SELECT id, label, @label AS bound_label FROM force_param_{suffix} WHERE id >= @min;
.parameter clear
"""
    if mode == 4:
        return "shell_output_once_readback", "shell_output", header + f""".bail on
.headers on
.mode csv
.once {out_txt}
SELECT 1 AS id, 'alpha' AS txt UNION ALL SELECT 2, 'beta';
.output stdout
.mode list
.print force-output-written-{suffix}
CREATE TABLE force_output_{suffix}(id INTEGER, txt TEXT);
INSERT INTO force_output_{suffix} VALUES (1, 'alpha'), (2, 'beta');
SELECT * FROM force_output_{suffix} ORDER BY id;
"""
    if mode == 5:
        return "shell_backup_save_open", "shell_backup", header + f""".bail on
CREATE TABLE force_backup_{suffix}(id INTEGER PRIMARY KEY, payload TEXT);
INSERT INTO force_backup_{suffix} VALUES (1, 'before-backup'), (2, hex(randomblob(8)));
.backup {backup_db}
.save {save_db}
.open {backup_db}
.databases
SELECT COUNT(*), max(payload) FROM force_backup_{suffix};
.open :memory:
CREATE TABLE force_memory_{suffix}(id INTEGER);
INSERT INTO force_memory_{suffix} VALUES (1);
SELECT * FROM force_memory_{suffix};
"""
    if mode == 6:
        return "shell_dump_recover", "shell_recover", header + f""".bail on
CREATE TABLE force_dump_{suffix}(id INTEGER PRIMARY KEY, txt TEXT);
INSERT INTO force_dump_{suffix} VALUES (1, 'dump'), (2, 'recover');
.dump force_dump_{suffix}
.recover
SELECT COUNT(*) FROM force_dump_{suffix};
"""
    if mode == 7:
        return "shell_trace_timer_progress", "shell_trace", header + f""".bail on
.timer on
.trace stdout
CREATE TABLE force_trace_{suffix}(id INTEGER PRIMARY KEY, value TEXT);
INSERT INTO force_trace_{suffix} VALUES (1, 'trace'), (2, 'timer');
SELECT id, upper(value) FROM force_trace_{suffix} WHERE value GLOB '*e';
.trace off
.timer off
"""
    if mode == 8:
        return "builtin_dbstat_virtual_table", "optional_dbstat", header + f""".bail on
CREATE TABLE force_dbstat_base_{suffix}(id INTEGER PRIMARY KEY, payload TEXT);
INSERT INTO force_dbstat_base_{suffix}
WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 8)
SELECT x, hex(randomblob(16)) FROM n;
CREATE VIRTUAL TABLE temp.force_dbstat_{suffix} USING dbstat(main);
SELECT name, path, pageno, pagetype FROM force_dbstat_{suffix}
WHERE name LIKE 'force_dbstat_base_%'
ORDER BY pageno LIMIT 8;
"""
    if mode == 9:
        return "fts5_match_snippet", "optional_fts5", header + f""".bail on
CREATE VIRTUAL TABLE force_fts_{suffix} USING fts5(title, body, tokenize='porter');
INSERT INTO force_fts_{suffix}(title, body) VALUES
  ('alpha', 'sqlite force exploration branch coverage'),
  ('beta', 'mutation should search deeper paths');
SELECT rowid, highlight(force_fts_{suffix}, 1, '[', ']') AS h
FROM force_fts_{suffix}
WHERE force_fts_{suffix} MATCH 'explor* OR mutation'
ORDER BY rank;
"""
    if mode == 10:
        return "rtree_overlap_query", "optional_rtree", header + f""".bail on
CREATE VIRTUAL TABLE force_rtree_{suffix} USING rtree(id, x1, x2, y1, y2);
INSERT INTO force_rtree_{suffix} VALUES
  (1, 0.0, 5.0, 0.0, 5.0),
  (2, 4.0, 9.0, 4.0, 9.0),
  (3, -5.0, -1.0, -5.0, -1.0);
SELECT id FROM force_rtree_{suffix}
WHERE x1 <= 6.0 AND x2 >= 3.0 AND y1 <= 6.0 AND y2 >= 3.0
ORDER BY id;
"""
    if mode == 11:
        return "shell_import_csv", "shell_import", header + f""".bail on
.mode csv
.once {csv_file}
SELECT 'id' AS id, 'txt' AS txt UNION ALL SELECT '1', 'alpha' UNION ALL SELECT '2', 'beta';
CREATE TABLE force_import_{suffix}(id TEXT, txt TEXT);
.import --csv --skip 1 {csv_file} force_import_{suffix}
.mode list
SELECT id, txt FROM force_import_{suffix} ORDER BY id;
"""
    if mode == 12:
        return "intentional_error_recovery", "error_recovery", header + f""".bail off
CREATE TABLE force_err_{suffix}(id INTEGER PRIMARY KEY, v INTEGER UNIQUE);
INSERT INTO force_err_{suffix} VALUES (1, 10);
INSERT INTO force_err_{suffix} VALUES (1, 20);
SELECT * FROM missing_force_table_{suffix};
INSERT OR IGNORE INTO force_err_{suffix} VALUES (1, 30);
SELECT COUNT(*) FROM force_err_{suffix};
"""
    if mode == 13:
        return "parser_boundary_expression", "parser_boundary", header + f""".bail on
CREATE TABLE force_expr_{suffix}(id INTEGER PRIMARY KEY, a INTEGER, b TEXT);
INSERT INTO force_expr_{suffix} VALUES (1, 0, 'a'), (2, 1, 'b'), (3, 2, 'c');
SELECT id,
  CASE
    WHEN a IS NULL THEN 'null'
    WHEN a BETWEEN 0 AND 1 THEN printf('%s:%d', b, a)
    ELSE json_quote(json_object('b', b, 'a', a))
  END AS complex_value
FROM force_expr_{suffix}
WHERE ((a + 1) * (a + 2) / 2) IN (1, 3, 6)
  OR b GLOB '[abc]'
ORDER BY id COLLATE BINARY;
"""
    if mode == 14:
        return "recursive_depth_boundary", "recursion_boundary", header + f""".bail on
WITH RECURSIVE force_depth_{suffix}(n, txt) AS (
  SELECT 0, 'root'
  UNION ALL
  SELECT n + 1, txt || '/' || (n + 1)
  FROM force_depth_{suffix}
  WHERE n < 64
)
SELECT COUNT(*), max(length(txt)), sum(n) FROM force_depth_{suffix};
"""
    if mode == 15:
        return "large_sort_temp_store", "sorter_temp", header + f""".bail on
PRAGMA temp_store = FILE;
PRAGMA cache_size = 10;
CREATE TABLE force_sort_{suffix}(id INTEGER PRIMARY KEY, k TEXT, v INTEGER);
INSERT INTO force_sort_{suffix}
WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 80)
SELECT x, printf('k%03d', 80 - x), abs(random()) % 17 FROM n;
SELECT k, v, COUNT(*) FROM force_sort_{suffix}
GROUP BY k, v
ORDER BY v DESC, k ASC
LIMIT 20;
"""
    if mode == 16:
        return "wal_journal_transaction", "journal_transaction", header + f""".bail on
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
CREATE TABLE force_wal_{suffix}(id INTEGER PRIMARY KEY, v TEXT);
BEGIN IMMEDIATE;
INSERT INTO force_wal_{suffix} VALUES (1, 'wal'), (2, 'txn');
SAVEPOINT force_sp_{suffix};
UPDATE force_wal_{suffix} SET v = v || ':updated' WHERE id = 2;
ROLLBACK TO force_sp_{suffix};
RELEASE force_sp_{suffix};
COMMIT;
PRAGMA wal_checkpoint(PASSIVE);
SELECT * FROM force_wal_{suffix} ORDER BY id;
"""
    if mode == 17:
        return "attach_uri_memory_modes", "attach_uri", header + f""".bail on
ATTACH DATABASE 'file:force_aux_{suffix}?mode=memory&cache=shared' AS aux_force_{suffix};
CREATE TABLE aux_force_{suffix}.t(id INTEGER PRIMARY KEY, v TEXT);
INSERT INTO aux_force_{suffix}.t VALUES (1, 'aux'), (2, 'shared-cache');
.databases
SELECT * FROM aux_force_{suffix}.t ORDER BY id;
DETACH DATABASE aux_force_{suffix};
"""
    if mode == 18:
        return "collation_like_glob_escape", "text_pattern", header + f""".bail on
CREATE TABLE force_text_{suffix}(id INTEGER PRIMARY KEY, txt TEXT COLLATE NOCASE);
INSERT INTO force_text_{suffix} VALUES (1, 'Alpha_1'), (2, 'alpha%2'), (3, 'BETA-3');
SELECT id, txt FROM force_text_{suffix}
WHERE txt LIKE 'alpha!%%' ESCAPE '!'
   OR txt COLLATE NOCASE LIKE 'ALPHA!_%' ESCAPE '!'
   OR txt GLOB '[AB]*-[0-9]'
ORDER BY txt COLLATE RTRIM;
"""
    if mode == 19:
        return "regexp_missing_function_error", "missing_function_error", header + f""".bail off
CREATE TABLE force_missing_fn_{suffix}(id INTEGER PRIMARY KEY, txt TEXT);
INSERT INTO force_missing_fn_{suffix} VALUES (1, 'alpha'), (2, 'beta');
SELECT regexp_like(txt, 'a') FROM force_missing_fn_{suffix};
SELECT nosuchfunc_{suffix}(txt) FROM force_missing_fn_{suffix};
SELECT COUNT(*) FROM force_missing_fn_{suffix};
"""
    if mode == 20:
        return "sqlite_master_write_guard", "schema_write_guard", header + f""".bail off
CREATE TABLE force_guard_{suffix}(id INTEGER PRIMARY KEY, v TEXT);
PRAGMA writable_schema = OFF;
UPDATE sqlite_schema SET sql = sql WHERE name = 'force_guard_{suffix}';
PRAGMA writable_schema = ON;
SELECT name, type FROM sqlite_schema WHERE name = 'force_guard_{suffix}';
PRAGMA writable_schema = OFF;
"""
    if mode == 21:
        return "deserialize_serialize_cli", "shell_serialize", header + f""".bail on
CREATE TABLE force_ser_{suffix}(id INTEGER PRIMARY KEY, v BLOB);
INSERT INTO force_ser_{suffix} VALUES (1, randomblob(4)), (2, zeroblob(8));
.sha3sum
SELECT id, length(v), hex(v) FROM force_ser_{suffix} ORDER BY id;
"""
    if mode == 22:
        return "selftest_lint_fk", "shell_lint", header + f""".bail on
PRAGMA foreign_keys = ON;
CREATE TABLE force_parent_{suffix}(id INTEGER PRIMARY KEY);
CREATE TABLE force_child_{suffix}(id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES force_parent_{suffix}(id));
INSERT INTO force_parent_{suffix} VALUES (1);
INSERT INTO force_child_{suffix} VALUES (1, 1);
.lint fkey-indexes
.selftest
SELECT * FROM force_child_{suffix};
"""
    return "help_and_unknown_safe_error", "shell_help_error", header + f""".bail off
.help
.help mode
.show
.unknown_force_command_{suffix}
CREATE TABLE force_help_{suffix}(id INTEGER PRIMARY KEY, v TEXT);
INSERT INTO force_help_{suffix} VALUES (1, 'after-unknown-command');
SELECT * FROM force_help_{suffix};
"""


def _sqlite_short_sprint_sql(
    case_index: int,
    artifact_dir: str,
) -> Tuple[str, str, List[str], str]:
    """Return one partitioned SQLite coverage sprint case.

    The sprint cases are deterministic and intentionally broad. They keep the
    partition idea, but avoid spending feasibility-test budget on repeated LLM
    calls before we know which SQLite subsystems actually move coverage.
    """
    suffix = f"{case_index:04d}"
    mode = case_index % 4
    safe_dir = artifact_dir.replace("\\", "/")
    backup_db = f"{safe_dir}/sprint_{suffix}_backup.db"
    save_db = f"{safe_dir}/sprint_{suffix}_save.db"
    csv_file = f"{safe_dir}/sprint_{suffix}.csv"
    out_txt = f"{safe_dir}/sprint_{suffix}.txt"
    header = f"-- GuidedExploration SQLite short sprint case {suffix}\n"

    if mode == 0:
        return "planner_ordered_aggregate_344", "planner_aggregate", [
            "sqlite_dql_42",
            "sqlite_dql_57",
            "sqlite_dql_60",
        ], header + f""".bail on
PRAGMA automatic_index = ON;
PRAGMA reverse_unordered_selects = OFF;
DROP TABLE IF EXISTS sprint_plan_{suffix};
CREATE TABLE sprint_plan_{suffix}(
  id INTEGER PRIMARY KEY,
  grp TEXT,
  name TEXT,
  code TEXT,
  amount REAL,
  flag INTEGER,
  created_at TEXT,
  payload TEXT,
  amount_bucket INTEGER GENERATED ALWAYS AS (CAST(amount AS INTEGER) / 10) STORED
);
INSERT INTO sprint_plan_{suffix}(id, grp, name, code, amount, flag, created_at, payload) VALUES
  (1, 'a', 'alice', 'abc001', 10.5, 1, '2024-01-01 10:00:00', '{{"x":1}}'),
  (2, 'a', 'bob', 'abc002', 28.0, 1, '2024-01-02 11:00:00', '{{"x":2}}'),
  (3, 'b', 'carol', 'def001', 5.0, 0, '2024-01-03 12:00:00', '{{"x":3}}'),
  (4, 'b', 'dave', 'def002', 42.0, 1, '2024-01-04 13:00:00', '{{"x":4}}');
CREATE INDEX sprint_plan_{suffix}_partial
  ON sprint_plan_{suffix}(grp, amount_bucket, name COLLATE NOCASE)
  WHERE flag = 1;
CREATE INDEX sprint_plan_{suffix}_expr
  ON sprint_plan_{suffix}(substr(code, 1, 3), json_extract(payload, '$.x'));
ANALYZE;
EXPLAIN QUERY PLAN
SELECT grp,
       string_agg(name, ',' ORDER BY amount DESC),
       group_concat(code, '|' ORDER BY code),
       concat_ws(':', grp, strftime('%F', created_at), amount_bucket)
FROM sprint_plan_{suffix}
WHERE flag = 1
  AND substr(code, 1, 3) IN ('abc', 'def')
  AND amount_bucket >= 1
GROUP BY grp
HAVING COUNT(*) >= 1
ORDER BY grp;
SELECT * FROM (
  SELECT DISTINCT grp, amount_bucket FROM sprint_plan_{suffix} WHERE flag = 1
) AS d
WHERE grp IS NOT NULL
ORDER BY grp, amount_bucket;
PRAGMA optimize;
"""

    if mode == 1:
        return "json_window_virtual_integrity", "json_virtual", [
            "sqlite_dql_27",
            "sqlite_dql_41",
            "sqlite_dql_59",
        ], header + f""".bail off
DROP TABLE IF EXISTS sprint_json_{suffix};
CREATE TABLE sprint_json_{suffix}(id INTEGER PRIMARY KEY, parent_id INTEGER, doc TEXT NOT NULL);
INSERT INTO sprint_json_{suffix} VALUES
  (1, NULL, '{{"name":"root","items":[{{"k":"a","v":1}},{{"k":"b","v":2}}]}}'),
  (2, 1, '{{"name":"leaf","items":[{{"k":"c","v":3}}]}}'),
  (3, 1, '{{"name":"side","items":[]}}');
WITH RECURSIVE tree(id, depth, doc) AS (
  SELECT id, 0, doc FROM sprint_json_{suffix} WHERE parent_id IS NULL
  UNION ALL
  SELECT sprint_json_{suffix}.id, tree.depth + 1, sprint_json_{suffix}.doc
  FROM sprint_json_{suffix} JOIN tree ON sprint_json_{suffix}.parent_id = tree.id
  WHERE tree.depth < 6
),
items AS (
  SELECT tree.id, tree.depth, json_extract(json_each.value, '$.k') AS k,
         json_extract(json_each.value, '$.v') AS v
  FROM tree, json_each(tree.doc, '$.items')
)
SELECT id, depth, k, v,
       row_number() OVER (PARTITION BY depth ORDER BY v DESC) AS rn,
       json_group_array(k) OVER (
         ORDER BY k ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
       ) AS ordered_keys
FROM items
ORDER BY depth, rn;
CREATE VIRTUAL TABLE sprint_fts_{suffix} USING fts5(content);
INSERT INTO sprint_fts_{suffix}(content) VALUES ('sqlite json virtual table'), ('coverage sprint mutation');
SELECT rowid, snippet(sprint_fts_{suffix}, 0, '[', ']', '...', 8)
FROM sprint_fts_{suffix}
WHERE sprint_fts_{suffix} MATCH 'sqlite OR coverage'
ORDER BY rank;
CREATE VIRTUAL TABLE sprint_rtree_{suffix} USING rtree(id, x1, x2, y1, y2);
INSERT INTO sprint_rtree_{suffix} VALUES (1, 0, 5, 0, 5), (2, 4, 9, 4, 9), (3, -3, -1, -3, -1);
SELECT id FROM sprint_rtree_{suffix}
WHERE x1 <= 6 AND x2 >= 3 AND y1 <= 6 AND y2 >= 3
ORDER BY id;
PRAGMA integrity_check;
PRAGMA quick_check;
"""

    if mode == 2:
        return "storage_transaction_maintenance", "storage_txn", [
            "sqlite_ddl_02",
            "sqlite_dml_03",
            "sqlite_dql_47",
        ], header + f""".bail on
PRAGMA foreign_keys = ON;
PRAGMA recursive_triggers = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA temp_store = FILE;
DROP TABLE IF EXISTS sprint_child_{suffix};
DROP TABLE IF EXISTS sprint_parent_{suffix};
CREATE TABLE sprint_parent_{suffix}(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  score INTEGER CHECK(score BETWEEN 0 AND 100)
) STRICT;
CREATE TABLE sprint_child_{suffix}(
  parent_id INTEGER NOT NULL REFERENCES sprint_parent_{suffix}(id) ON UPDATE CASCADE,
  seq INTEGER NOT NULL,
  note TEXT DEFAULT 'new',
  total INTEGER GENERATED ALWAYS AS (parent_id + seq) STORED,
  PRIMARY KEY(parent_id, seq)
) WITHOUT ROWID;
CREATE TRIGGER sprint_child_{suffix}_ai AFTER INSERT ON sprint_child_{suffix}
BEGIN
  UPDATE sprint_parent_{suffix} SET score = min(100, score + new.seq)
  WHERE id = new.parent_id;
END;
BEGIN IMMEDIATE;
INSERT INTO sprint_parent_{suffix}(id, name, score) VALUES (1, 'root', 90), (2, 'leaf', 70);
INSERT INTO sprint_child_{suffix}(parent_id, seq, note) VALUES (1, 1, 'alpha');
INSERT INTO sprint_child_{suffix}(parent_id, seq) VALUES (1, 2);
INSERT INTO sprint_parent_{suffix}(id, name, score) VALUES (1, 'root2', 95)
  ON CONFLICT(id) DO UPDATE SET score = excluded.score
  RETURNING id, score;
SAVEPOINT sprint_sp_{suffix};
UPDATE sprint_parent_{suffix} SET id = id + 10 WHERE id = 2;
ROLLBACK TO sprint_sp_{suffix};
RELEASE sprint_sp_{suffix};
COMMIT;
PRAGMA foreign_key_check;
PRAGMA table_xinfo(sprint_child_{suffix});
PRAGMA index_list(sprint_child_{suffix});
ANALYZE;
PRAGMA wal_checkpoint(PASSIVE);
VACUUM;
SELECT parent.id, parent.score, child.seq, child.total
FROM sprint_parent_{suffix} AS parent
LEFT JOIN sprint_child_{suffix} AS child ON child.parent_id = parent.id
ORDER BY parent.id, child.seq;
"""

    return "shell_cli_diagnostics_io", "shell_cli", [
        "sqlite_dql_46",
        "sqlite_dql_56",
        "sqlite_dql_58",
    ], header + f""".bail off
.headers on
.nullvalue NULL_VALUE
.separator |
.mode list
CREATE TABLE sprint_cli_{suffix}(id INTEGER PRIMARY KEY, k TEXT, v INTEGER, ts TEXT);
INSERT INTO sprint_cli_{suffix} VALUES
  (1, 'alpha', 10, '2024-01-01 10:00:00'),
  (2, 'beta', 20, '2024-01-02 11:00:00'),
  (3, NULL, 30, '2024-01-03 12:00:00');
.eqp full
.explain auto
.stats on
EXPLAIN SELECT k, sum(v) FROM sprint_cli_{suffix} GROUP BY k ORDER BY sum(v) DESC;
SELECT concat_ws(':', coalesce(k, 'null'), v), strftime('%F %T', ts), strftime('%I:%M %p', ts)
FROM sprint_cli_{suffix}
ORDER BY id;
.stats off
.eqp off
.mode quote
SELECT * FROM sprint_cli_{suffix};
.once {out_txt}
SELECT 'id' AS id, 'txt' AS txt UNION ALL SELECT '1', 'alpha' UNION ALL SELECT '2', 'beta';
.output stdout
.mode csv
.once {csv_file}
SELECT 'id' AS id, 'txt' AS txt UNION ALL SELECT '1', 'alpha' UNION ALL SELECT '2', 'beta';
.output stdout
CREATE TABLE sprint_import_{suffix}(id TEXT, txt TEXT);
.import --csv --skip 1 {csv_file} sprint_import_{suffix}
.mode list
.parameter init
.parameter set @min 2
SELECT id, txt, @min FROM sprint_import_{suffix} WHERE CAST(id AS INTEGER) < @min;
.parameter clear
.databases
.tables
.indexes sprint_cli_{suffix}
.schema sprint_cli_{suffix}
.fullschema
.limit
.dbconfig
.sha3sum
.backup {backup_db}
.save {save_db}
.open {backup_db}
SELECT COUNT(*) FROM sprint_cli_{suffix};
.open :memory:
CREATE TABLE sprint_mem_{suffix}(id INTEGER);
INSERT INTO sprint_mem_{suffix} VALUES (1);
SELECT * FROM sprint_mem_{suffix};
"""


@dataclass
class IterationRecord:
    index: int
    phase: str
    branches_after: int
    coverage_delta: float
    result: str
    direction_key: str = ""
    seed_id: str = ""
    functional_region: str = ""
    syntactic_subregion: str = ""
    partition_kind: str = ""
    sql_path: str = ""
    coverage_signal: str = ""
    coverage_signal_after: int = 0


@dataclass
class GuidedRunSummary:
    started_at: float
    elapsed_sec: float
    generation_iterations: int
    mutation_rounds: int
    stop_reason: str
    final_branches: int
    initial_sql_count: int
    initial_safe_count: int
    mutated_sql_count: int
    run_dir: str = ""
    records: List[Dict[str, Any]] = field(default_factory=list)
    coverage: Dict[str, Any] = field(default_factory=dict)


class GuidedExplorationPipeline:
    """Phase 1: guided generation → initial SQL set. Phase 2: per-seed rule mutation."""

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.guided = config.get("guided_exploration", {})
        self.llm_cfg = config.get("llm", {})
        self.fuzzing = config.get("fuzzing", {})

    def _stage_skip_generation_seeds(
        self,
        *,
        dbms: str,
        initial_dir: str,
        logger: Logger,
        diag_paths: Optional[Dict[str, str]] = None,
    ) -> List[str]:
        seed_source = str(
            self.guided.get("skip_generation_seed_source", "existing_or_curated")
        ).lower()
        if seed_source not in {"existing_or_curated", "curated"}:
            logger.info(
                f"Skip-generation seed source `{seed_source}` is unsupported; no seeds staged."
            )
            return []

        curated = _curated_generation_seeds(dbms)
        if not curated:
            logger.info(
                f"Skip-generation seed staging skipped: dbms={dbms} has no curated seeds."
            )
            return []

        requested = int(
            self.guided.get(
                "skip_generation_seed_count",
                self.guided.get(
                    "curated_generation_seed_count",
                    self.guided.get("generation_max_iterations", len(curated)),
                ),
            )
        )
        requested = max(1, requested)
        staged_sql = curated[: min(len(curated), requested)]
        paths = _write_seed_files(initial_dir, staged_sql, prefix="skipgen_seed")
        logger.info(
            f"Skip-generation seed staging: source=curated | dbms={dbms} | count={len(paths)} | initial_dir={initial_dir}"
        )
        if diag_paths is not None:
            _append_jsonl(
                diag_paths["timeline"],
                {
                    "event": "skip_generation_seed_staging",
                    "dbms": dbms,
                    "seed_source": "curated",
                    "seed_count": len(paths),
                    "initial_dir": initial_dir,
                    "files": [os.path.basename(p) for p in paths],
                },
            )
        return paths

    def run(self) -> GuidedRunSummary:
        t0 = time.time()
        target_config = self.config["target"]
        dbms = target_config["dbms_type"]

        base_out = self.fuzzing.get("output_folder", "outputs/guided")
        run_dir = os.path.join(base_out, "guided_runs", time.strftime("%Y%m%d_%H%M%S"))
        initial_dir = os.path.join(run_dir, "01_initial")
        mutated_dir = os.path.join(run_dir, "02_mutated")
        os.makedirs(initial_dir, exist_ok=True)
        os.makedirs(mutated_dir, exist_ok=True)

        logger = Logger(run_dir, "guided_exploration.log", self.fuzzing.get("log_level", 2))
        run_audit_path = os.path.join(run_dir, "run_audit.jsonl")
        diag_paths = _diagnostic_paths(run_dir, dbms)
        os.makedirs(diag_paths["dir"], exist_ok=True)
        knowledge = KnowledgeManager(run_dir, dbms)
        errors = ErrorMemoryFormatter(
            max_items=int(self.guided.get("error_memory_max_items", 15)),
            knowledge=knowledge,
        )
        llm_model_name = str(self.llm_cfg.get("model_name", ""))
        llm_model_tier = model_tier_for(llm_model_name)
        base_composite_probability = float(
            self.guided.get("composite_feature_probability", 0.6)
        )
        base_specific_partition_probability = float(
            self.guided.get("specific_partition_probability", 0.35)
        )
        composite_probability = _apply_model_profile(
            base_composite_probability, tier=llm_model_tier, kind="composite"
        )
        specific_partition_probability = _apply_model_profile(
            base_specific_partition_probability, tier=llm_model_tier, kind="specific"
        )
        selector = GuidedFeatureSelector(
            dbms_type=dbms,
            doc_folder=target_config.get("documentation_folder"),
            selection_mode=str(self.guided.get("selection_mode", "guided")),
            composite_probability=composite_probability,
            specific_partition_probability=specific_partition_probability,
            rotate_region_after_cycle=bool(
                self.guided.get("rotate_region_after_cycle", True)
            ),
        )
        logger.info("=" * 70)
        logger.info("GuidedExploration run initialized")
        _append_jsonl(run_audit_path, {"event": "run_start", "dbms": dbms, "run_dir": run_dir})
        _append_jsonl(
            diag_paths["timeline"],
            {
                "event": "run_start",
                "dbms": dbms,
                "run_dir": run_dir,
                "diagnostic_dir": diag_paths["dir"],
            },
        )
        logger.info(
            f"Run context: dbms={dbms} | run_dir={run_dir} | "
            f"coverage_interval={self.fuzzing.get('coverage_interval', self.guided.get('coverage_interval', 300))}"
        )
        logger.info(f"Diagnostics directory: {diag_paths['dir']}")
        logger.info(
            "Guided settings: "
            f"generation_mode={self.guided.get('generation_mode', 'guided')} | "
            f"selection_mode={self.guided.get('selection_mode', 'guided')} | "
            f"mutation_mode={self.guided.get('mutation_mode', 'mcts_rule')} | "
            f"skip_generation={bool(self.guided.get('skip_generation', False))} | "
            f"skip_mutation={bool(self.guided.get('skip_mutation', False))}"
        )
        logger.info(
            f"LLM profile: model={llm_model_name} tier={llm_model_tier} | "
            f"composite_probability={composite_probability:.2f} | "
            f"specific_partition_probability={specific_partition_probability:.2f}"
        )
        _prepare_embedded_dbms_environment(dbms, target_config, logger)
        if dbms == "postgresql":
            psql_path = str(target_config.get("psql_path", "psql"))
            if os.path.sep in psql_path and not os.path.isfile(psql_path):
                msg = (
                    f"PostgreSQL psql client not found: {psql_path}. "
                    "Set target.psql_path to an existing psql binary or just `psql` if it is on PATH."
                )
                logger.info(msg)
                raise SystemExit(msg)
            if os.path.sep not in psql_path and shutil.which(psql_path) is None:
                msg = (
                    f"PostgreSQL psql client not found on PATH: {psql_path}. "
                    "Install PostgreSQL client tools or set target.psql_path to the full psql path."
                )
                logger.info(msg)
                raise SystemExit(msg)
        target = _make_target(self.config, run_dir)
        _append_jsonl(
            run_audit_path,
            {
                "event": "target_created",
                "target_class": type(target).__name__,
                "coverage_build_dir": getattr(target, "coverage_build_dir", None),
                "coverage_sqlite_path": getattr(target, "coverage_sqlite_path", None),
                "sqlite_path": getattr(target, "sqlite_path", None),
            },
        )
        logger.info(
            "Coverage settings: "
            f"build_dir={getattr(target, 'coverage_build_dir', None)} | "
            f"collect_script={getattr(target, 'coverage_collect_script', None)} | "
            f"lcov_path={getattr(target, 'lcov_path', None)} | "
            f"gcov_path={getattr(target, 'gcov_path', None)}"
        )
        if hasattr(target, "setup_dbms"):
            if not target.setup_dbms():
                hint = f"Cannot connect to {dbms} test target — aborting before generation."
                if dbms == "postgresql":
                    host = target_config.get("pg_host", "localhost")
                    port = target_config.get("pg_port", 5432)
                    hint += (
                        f" Check server at {host}:{port} "
                        f"(`pg_isready -h {host} -p {port}` or `sudo systemctl start postgresql`)."
                    )
                elif dbms == "duckdb":
                    duck = (
                        target_config.get("coverage_duckdb_path")
                        or target_config.get("duckdb_path")
                    )
                    hint += (
                        f" DuckDB is a CLI binary (no server to stop/start). "
                        f"Test manually: {duck} -c \"SELECT 1;\""
                    )
                logger.info(hint)
                raise SystemExit(hint)
        coverage_tracker = CoverageTracker(
            target=target,
            dbms_type=dbms,
            run_dir=run_dir,
            lcov_path=target_config.get("lcov_path"),
            logger=logger,
        )
        if dbms == "sqlite" and bool(
            self.guided.get("coverage_verify_runtime_mapping", True)
        ):
            _append_jsonl(run_audit_path, {"event": "coverage_mapping_preflight_start"})
            _verify_sqlite_coverage_mapping(
                target=target,
                coverage_tracker=coverage_tracker,
                run_dir=run_dir,
                logger=logger,
                abort_on_failure=bool(
                    self.guided.get("coverage_abort_on_mapping_failure", True)
                ),
            )
            _append_jsonl(run_audit_path, {"event": "coverage_mapping_preflight_end"})
        elif bool(self.guided.get("coverage_reset_at_start", False)):
            coverage_tracker.reset_runtime_counters(reason="start GuidedExploration run")
            _append_jsonl(run_audit_path, {"event": "coverage_reset_at_start"})
        llm = make_llm_model(
            model_name=llm_model_name,
            device=self.llm_cfg.get("device"),
            max_length=int(self.llm_cfg.get("max_length", 8192)),
            tensor_parallel_size=int(self.llm_cfg.get("tensor_parallel_size", 1)),
            gpu_memory_utilization=float(self.llm_cfg.get("gpu_memory_utilization", 0.9)),
            api_base_url=self.llm_cfg.get("api_base_url") or self.llm_cfg.get("base_url"),
            api_key=self.llm_cfg.get("api_key"),
            request_timeout=float(self.llm_cfg.get("request_timeout", 120)),
            max_retries=int(self.llm_cfg.get("max_retries", 2)),
        )
        coverage_interval = int(
            self.fuzzing.get("coverage_interval", self.guided.get("coverage_interval", 300))
        )
        coverage_interval = max(1, coverage_interval)

        records: List[IterationRecord] = []
        stop_reason = "completed"

        skip_gen = bool(self.guided.get("skip_generation", False))
        skip_mut = bool(self.guided.get("skip_mutation", False))
        generated_paths: List[str] = []
        safe_paths: List[str] = []

        if not skip_gen:
            logger.info("=" * 70)
            logger.info("Phase 1: Guided generation → initial test case set")
            logger.info("=" * 70)
            _append_jsonl(run_audit_path, {"event": "generation_start"})
            selector.begin_generation_phase()
            generated_paths, safe_paths, gen_stop, records = self._run_generation_phase(
                llm=llm,
                target=target,
                dbms=dbms,
                selector=selector,
                errors=errors,
                initial_dir=initial_dir,
                logger=logger,
                records=records,
                coverage_tracker=coverage_tracker,
                coverage_interval=coverage_interval,
                diag_paths=diag_paths,
            )
            stop_reason = gen_stop
            self._write_manifest(initial_dir, generated_paths, phase="initial")
            _append_jsonl(
                run_audit_path,
                {
                    "event": "generation_complete",
                    "generated": len(generated_paths),
                    "safe": len(safe_paths),
                    "stop_reason": gen_stop,
                },
            )
            _append_jsonl(
                diag_paths["timeline"],
                {
                    "event": "generation_complete",
                    "generated": len(generated_paths),
                    "safe": len(safe_paths),
                    "stop_reason": gen_stop,
                    "manifest_path": os.path.join(initial_dir, "manifest.json"),
                },
            )
            logger.info(
                f"Phase 1 done: {len(generated_paths)} generated SQLs "
                f"({len(safe_paths)} SAFE), stop={gen_stop}"
            )
            logger.info(
                f"Phase 1 outputs: initial_dir={initial_dir} | "
                f"generated={len(generated_paths)} | safe={len(safe_paths)} | records={len(records)}"
            )
        else:
            import glob

            generated_paths = sorted(
                glob.glob(os.path.join(initial_dir, "*.fuzz"))
                + glob.glob(os.path.join(initial_dir, "*.sql"))
            )
            if not generated_paths:
                generated_paths = self._stage_skip_generation_seeds(
                    dbms=dbms,
                    initial_dir=initial_dir,
                    logger=logger,
                    diag_paths=diag_paths,
                )
            safe_paths = list(generated_paths)

        mutation_seeds = self._mutation_seed_paths(generated_paths, safe_paths)
        if not skip_mut and mutation_seeds:
            logger.info("=" * 70)
            logger.info(
                f"Phase 2: Rule-guided mutation on {len(mutation_seeds)} seed(s) "
                f"({len(safe_paths)} SAFE / {len(generated_paths)} generated)"
            )
            logger.info("=" * 70)
            _append_jsonl(run_audit_path, {"event": "mutation_start", "seed_count": len(mutation_seeds)})
            logger.info(
                f"Phase 2 inputs: seed_mode={self.guided.get('mutation_seed_mode', 'safe_only')} | "
                f"first_seeds={[os.path.basename(p) for p in mutation_seeds[:3]]}"
            )
            mut_rounds, mut_paths, mut_stop, records = self._run_mutation_phase(
                llm=llm,
                target=target,
                dbms=dbms,
                errors=errors,
                initial_paths=mutation_seeds,
                mutated_dir=mutated_dir,
                logger=logger,
                records=records,
                coverage_tracker=coverage_tracker,
                coverage_interval=coverage_interval,
                diag_paths=diag_paths,
            )
            stop_reason = mut_stop if not skip_gen else mut_stop
            self._write_manifest(mutated_dir, mut_paths, phase="mutated")
            _append_jsonl(
                run_audit_path,
                {
                    "event": "mutation_complete",
                    "mutated": len(mut_paths),
                    "rounds": mut_rounds,
                    "stop_reason": mut_stop,
                },
            )
            _append_jsonl(
                diag_paths["timeline"],
                {
                    "event": "mutation_complete",
                    "mutated": len(mut_paths),
                    "rounds": mut_rounds,
                    "stop_reason": mut_stop,
                    "manifest_path": os.path.join(mutated_dir, "manifest.json"),
                },
            )
            logger.info(
                f"Phase 2 done: {len(mut_paths)} mutated SQLs, rounds={mut_rounds}, stop={mut_stop}"
            )
            logger.info(
                f"Phase 2 outputs: mutated_dir={mutated_dir} | "
                f"mutated={len(mut_paths)} | records={len(records)}"
            )
        elif not skip_mut:
            mut_rounds = 0
            mut_paths = []
            logger.info("Phase 2 skipped: no SQL files available as mutation seeds.")
        else:
            mut_rounds = 0
            mut_paths = []
            _append_jsonl(run_audit_path, {"event": "mutation_skipped"})

        knowledge.save_knowledge()
        knowledge.save_error_experience()

        logger.info("=" * 70)
        logger.info("Phase 3: Final coverage collection and report assembly")
        logger.info("=" * 70)
        _append_jsonl(run_audit_path, {"event": "final_coverage_start"})
        final_coverage = coverage_tracker.collect_final()
        overall = final_coverage.get("overall") or {}
        last_b = int(overall.get("branches_hit", 0))
        logger.info(
            "Phase 3 coverage snapshot: "
            f"lines={overall.get('lines_hit', 0)}/{overall.get('lines_total', 0)} | "
            f"functions={overall.get('functions_hit', 0)}/{overall.get('functions_total', 0)} | "
            f"branches={overall.get('branches_hit', 0)}/{overall.get('branches_total', 0)} | "
            f"complete={bool(final_coverage.get('coverage_complete'))}"
        )
        _write_json(
            diag_paths["final"],
            {
                "dbms": dbms,
                "run_dir": run_dir,
                "stop_reason": stop_reason,
                "generation_iterations": len([r for r in records if r.phase == "generate"]),
                "mutation_rounds": mut_rounds if not skip_mut else 0,
                "initial_sql_count": len(generated_paths),
                "initial_safe_count": len(safe_paths),
                "mutated_sql_count": len(mut_paths) if not skip_mut else 0,
                "coverage": final_coverage,
                "coverage_artifacts": coverage_tracker.coverage_artifact_inventory(),
                "timeline_log": diag_paths["timeline"],
                "generation_log": diag_paths["generation"],
                "mutation_log": diag_paths["mutation"],
            },
        )
        _append_jsonl(
            diag_paths["timeline"],
            {
                "event": "final_coverage_complete",
                "coverage_complete": bool(final_coverage.get("coverage_complete")),
                "coverage_error": final_coverage.get("error"),
                "final_summary_path": diag_paths["final"],
            },
        )

        summary = GuidedRunSummary(
            started_at=t0,
            elapsed_sec=time.time() - t0,
            generation_iterations=len([r for r in records if r.phase == "generate"]),
            mutation_rounds=mut_rounds if not skip_mut else 0,
            stop_reason=stop_reason,
            final_branches=last_b,
            initial_sql_count=len(generated_paths),
            initial_safe_count=len(safe_paths),
            mutated_sql_count=len(mut_paths) if not skip_mut else 0,
            run_dir=run_dir,
            records=[asdict(r) for r in records],
            coverage=final_coverage,
        )
        self._write_summary(run_dir, summary, target, dbms)
        _append_jsonl(
            run_audit_path,
            {
                "event": "summary_written",
                "summary_path": os.path.join(run_dir, "guided_summary.json"),
                "final_branches": summary.final_branches,
                "elapsed_sec": summary.elapsed_sec,
            },
        )
        logger.info("Phase 3 artifacts written: guided_summary.json, searched_cases.json, coverage report")

        report_text = format_final_report(
            elapsed_sec=summary.elapsed_sec,
            stop_reason=summary.stop_reason,
            run_dir=run_dir,
            records=summary.records,
            initial_sql_count=summary.initial_sql_count,
            initial_safe_count=summary.initial_safe_count,
            mutated_sql_count=summary.mutated_sql_count,
            mutation_rounds=summary.mutation_rounds,
            coverage=final_coverage,
        )
        print_final_report(logger, report_text)
        with open(os.path.join(run_dir, "final_report.txt"), "w", encoding="utf-8") as f:
            f.write(report_text)
        logger.info(f"Run completed: output={run_dir}")

        return summary

    def _mutation_seed_paths(
        self, generated_paths: List[str], safe_paths: List[str]
    ) -> List[str]:
        """Pick mutation seeds: all generated SQLs by default, or SAFE-only if configured."""
        if not generated_paths:
            return []
        mode = str(self.guided.get("mutation_seed_mode", "all")).lower()
        if mode == "safe_only":
            return list(safe_paths)
        return list(generated_paths)

    def _run_generation_phase(
        self,
        *,
        llm: Any,
        target: Any,
        dbms: str,
        selector: GuidedFeatureSelector,
        errors: ErrorMemoryFormatter,
        initial_dir: str,
        logger: Logger,
        records: List[IterationRecord],
        coverage_tracker: CoverageTracker,
        coverage_interval: int,
        diag_paths: Optional[Dict[str, str]] = None,
    ) -> Tuple[List[str], List[str], str, List[IterationRecord]]:
        max_iter = int(self.guided.get("generation_max_iterations", 900))
        llm_model_tier = model_tier_for(str(self.llm_cfg.get("model_name", "")))
        gen_temp = _apply_model_profile(
            float(self.guided.get("generation_temperature", 0.2)),
            tier=llm_model_tier,
            kind="temperature",
        )
        gen_tokens = int(self.guided.get("max_tokens_generate", 2048))
        generation_mode = str(self.guided.get("generation_mode", "guided")).lower()
        coverage_interval = max(1, int(coverage_interval))
        dbms_style_guidance = dbms_style_guidance_for(dbms)
        dbms_region_guidance = dbms_region_guidance_for(dbms)
        dbms_mutation_guidance = dbms_mutation_guidance_for(dbms)
        model_guidance = llm_model_guidance_for(dbms, str(self.llm_cfg.get("model_name", "")))
        generation_seed_template_guidance = dbms_generation_seed_template_for(dbms)

        generated_paths: List[str] = []
        safe_paths: List[str] = []
        pending_safe_feedback: List[Tuple[int, Any]] = []
        postgresql_recovery_count = 0
        postgresql_recovery_max_cases = max(
            0,
            int(self.guided.get("postgresql_recovery_max_cases", 64)),
        )
        duckdb_recovery_count = 0
        duckdb_recovery_max_cases = max(
            0,
            int(self.guided.get("duckdb_recovery_max_cases", 64)),
        )
        stop_reason = "generation_max_iterations"
        prev_gen_signal_hits = coverage_tracker.guidance_hits()
        curated_seeds = _curated_generation_seeds(dbms) if bool(
            self.guided.get("use_curated_generation_seeds", True)
        ) else []
        forced_generation_seeds = _forced_generation_seeds(dbms)
        if not bool(
            self.guided.get(
                "use_forced_generation_seeds",
                dbms in ("duckdb", "sqlite", "postgresql"),
            )
        ):
            forced_generation_seeds = []
        postgresql_revisit_seeds = (
            [seed for seed in forced_generation_seeds if _postgresql_forced_seed_supported(seed)]
            if dbms == "postgresql"
            else []
        )
        postgresql_revisit_interval = max(
            0,
            int(self.guided.get("postgresql_forced_seed_revisit_interval", 12)),
        )
        curated_limit = 0 if dbms == "sqlite" else min(len(curated_seeds), max_iter)
        logger.info(
            f"Generation inputs: curated_limit={curated_limit} | "
            f"curated_seed_count={len(curated_seeds)} | "
            f"selector_mode={self.guided.get('selection_mode', 'guided')}"
        )
        sqlite_generation_diag_path: Optional[str] = None
        sqlite_generation_zero_growth_streak = 0
        sqlite_generation_partition_summary: Dict[str, Dict[str, Any]] = {}
        sqlite_generation_seen_hashes: Dict[str, Dict[str, Any]] = {}
        if dbms == "sqlite":
            diag_dir = os.path.join(os.path.dirname(initial_dir), "04_sqlite_diagnostics")
            os.makedirs(diag_dir, exist_ok=True)
            sqlite_generation_diag_path = os.path.join(diag_dir, "sqlite_generation.jsonl")
            logger.info(
                f"SQLite generation diagnostics enabled: path={sqlite_generation_diag_path}"
            )
            if forced_generation_seeds:
                logger.info(
                    f"SQLite forced generation seeds prepared: {len(forced_generation_seeds)} "
                    f"forced partitions={[item[1] for item in forced_generation_seeds]}"
                )
            if len(forced_generation_seeds) < 4:
                logger.info(
                    "SQLite forced seed pool is smaller than the initial generation target; "
                    "falling back to selector-driven generation for missing slots."
                )
        elif dbms == "postgresql" and forced_generation_seeds:
            logger.info(
                f"PostgreSQL stable seed floor prepared: {len(forced_generation_seeds)} "
                f"partitions={[item[1] for item in forced_generation_seeds]}"
            )
        elif dbms == "duckdb" and forced_generation_seeds:
            logger.info(
                f"DuckDB high-value seed floor prepared: {len(forced_generation_seeds)} "
                f"partitions={[item[1] for item in forced_generation_seeds]}"
            )
        duckdb_visit_all_regions_queue: List[Any] = []
        if dbms == "duckdb" and bool(
            self.guided.get("duckdb_visit_all_functional_regions_first", True)
        ):
            duckdb_visit_all_regions_queue = list(selector.specific_regions) + [
                region for region in selector.common_regions if region not in selector.specific_regions
            ]
            logger.info(
                f"DuckDB coverage-first region sweep enabled: "
                f"{len(duckdb_visit_all_regions_queue)} functional regions will be visited "
                "once after forced seeds before weighted generation resumes"
            )

        for i in range(max_iter):
            sel = None
            forced_seed = None
            recovery_reason = ""
            prevalidation_error = ""
            if dbms in ("duckdb", "sqlite", "postgresql") and i < len(forced_generation_seeds):
                forced_seed = forced_generation_seeds[i]
                raw_sql = forced_seed[3]
                logger.info(
                    f"[Gen {i+1}/{max_iter}] forced partition seed selected "
                    f"name={forced_seed[0]} | partition={forced_seed[1]} | rules={forced_seed[2]}"
                )
            elif (
                dbms == "postgresql"
                and postgresql_revisit_seeds
                and postgresql_revisit_interval > 0
                and i >= len(forced_generation_seeds)
                and (i - len(forced_generation_seeds)) % postgresql_revisit_interval == 0
            ):
                revisit_idx = ((i - len(forced_generation_seeds)) // postgresql_revisit_interval) % len(
                    postgresql_revisit_seeds
                )
                forced_seed = postgresql_revisit_seeds[revisit_idx]
                raw_sql = forced_seed[3]
                logger.info(
                    f"[Gen {i+1}/{max_iter}] PostgreSQL revisit forced seed selected "
                    f"name={forced_seed[0]} | partition={forced_seed[1]} | rules={forced_seed[2]}"
                )
            elif dbms == "duckdb" and duckdb_visit_all_regions_queue:
                region = duckdb_visit_all_regions_queue.pop(0)
                sub_candidates = [
                    sub
                    for sub in region.subregions
                    if sub.reference_sql and not sub.syntax_path_example.startswith("--")
                ] or list(region.subregions)
                sub = sub_candidates[i % len(sub_candidates)]
                composite = selector._maybe_composite_hints(region, sub)
                sel = GuidedSelection(
                    functional_region=region.name,
                    functional_name=region.functional_name,
                    document_chapter=region.document_chapter,
                    syntactic_subregion=sub.name,
                    syntax_path_example=sub.syntax_path_example,
                    reference_sql=sub.reference_sql,
                    composite_features=composite,
                    partition_kind=region.partition_kind,
                )
                logger.info(
                    f"[Gen {i+1}/{max_iter}] DuckDB coverage-first region sweep: "
                    f"remaining={len(duckdb_visit_all_regions_queue)} | "
                    f"region={sel.functional_name} | sub={sel.syntactic_subregion} | "
                    f"partition={sel.partition_kind} | composite={len(sel.composite_features)}"
                )
                composite_block = (
                    "\n".join(f"- {c}" for c in sel.composite_features)
                    if sel.composite_features
                    else "- (No extra composite hints.)"
                )
                ref_sql_line = ""
                if sel.reference_sql and not sel.syntax_path_example.startswith("--"):
                    ref_sql_line = (
                        f"\n- **Reference SQL from documentation** (shape / style guide):\n"
                        f"```sql\n{sel.reference_sql}\n```"
                    )
                prompt = GUIDED_GENERATION_PROMPT.format(
                    target_dbms=dbms,
                    execution_requirements=execution_requirements_for(dbms),
                    dbms_style_guidance=dbms_style_guidance,
                    dbms_region_guidance=dbms_region_guidance,
                    dbms_mutation_guidance=dbms_mutation_guidance,
                    model_guidance=model_guidance,
                    seed_template_guidance=generation_seed_template_guidance,
                    functional_region=(
                        f"{sel.functional_name} (chapter: {sel.document_chapter}; "
                        f"partition: {sel.partition_kind})"
                    ),
                    syntactic_subregion=sel.syntactic_subregion,
                    composite_features=composite_block
                    + f"\n- **Syntax path example**: `{sel.syntax_path_example}`"
                    + ref_sql_line,
                    error_memory_list=errors.format_list(),
                )
                texts = llm.generate(prompt, batch_size=1, temperature=gen_temp, max_length=gen_tokens)
                raw_sql = _strip_markdown_sql_fence(texts[0]) if texts else ""
            elif i < curated_limit:
                raw_sql = curated_seeds[i]
                logger.info(
                    f"[Gen {i+1}/{max_iter}] curated seed selected "
                    f"({i + 1}/{curated_limit})"
                )
            elif generation_mode == "simple":
                sel = selector.select()
                logger.info(
                    f"[Gen {i+1}/{max_iter}] simple generation selected "
                    f"region={sel.functional_name if sel else 'n/a'} | "
                    f"sub={sel.syntactic_subregion if sel else 'n/a'}"
                )
                prompt = SIMPLE_GENERATION_PROMPT.format(
                    target_dbms=dbms,
                    execution_requirements=execution_requirements_for(dbms),
                    dbms_style_guidance=dbms_style_guidance,
                    dbms_region_guidance=dbms_region_guidance,
                    dbms_mutation_guidance=dbms_mutation_guidance,
                    model_guidance=model_guidance,
                    seed_template_guidance=generation_seed_template_guidance,
                    error_memory_list=errors.format_list(),
                )
                texts = llm.generate(prompt, batch_size=1, temperature=gen_temp, max_length=gen_tokens)
                raw_sql = _strip_markdown_sql_fence(texts[0]) if texts else ""
            else:
                sel = selector.select()
                if dbms == "duckdb" and _duckdb_generation_selection_blocked(sel):
                    logger.info(
                        f"[Gen {i+1}/{max_iter}] DuckDB selection skipped due to unstable local region: "
                        f"region={sel.functional_name} | sub={sel.syntactic_subregion}"
                    )
                    if duckdb_recovery_count < duckdb_recovery_max_cases:
                        forced_seed = _duckdb_recovery_seed(sel, i)
                        raw_sql = forced_seed[3]
                        recovery_reason = "unstable_duckdb_region"
                        duckdb_recovery_count += 1
                        logger.info(
                            f"[Gen {i+1}/{max_iter}] DuckDB recovery seed substituted "
                            f"name={forced_seed[0]} | partition={forced_seed[1]} | "
                            f"recovery={duckdb_recovery_count}/{duckdb_recovery_max_cases}"
                        )
                    else:
                        raw_sql = ""
                        prevalidation_error = (
                            "DuckDB invalid SQL: unstable local region and recovery budget exhausted"
                        )
                        recovery_reason = "recovery_budget_exhausted"
                    sel = None
                elif dbms == "postgresql" and _postgresql_generation_selection_blocked(sel):
                    logger.info(
                        f"[Gen {i+1}/{max_iter}] PostgreSQL selection skipped due to unsupported/low-value region: "
                        f"region={sel.functional_name} | sub={sel.syntactic_subregion}"
                    )
                    fallback_idx = i % len(_forced_generation_seeds("postgresql"))
                    forced_seed = _forced_generation_seeds("postgresql")[fallback_idx]
                    raw_sql = forced_seed[3]
                    logger.info(
                        f"[Gen {i+1}/{max_iter}] fallback forced partition seed selected "
                        f"name={forced_seed[0]} | partition={forced_seed[1]} | rules={forced_seed[2]}"
                    )
                    sel = None
                else:
                    logger.info(
                        f"[Gen {i+1}/{max_iter}] guided selection: "
                        f"region={sel.functional_name} | "
                        f"sub={sel.syntactic_subregion} | "
                        f"partition={sel.partition_kind} | "
                        f"composite={len(sel.composite_features)}"
                    )
                    composite_block = (
                        "\n".join(f"- {c}" for c in sel.composite_features)
                        if sel.composite_features
                        else "- (No extra composite hints.)"
                    )
                    ref_sql_line = ""
                    if sel.reference_sql and not sel.syntax_path_example.startswith("--"):
                        ref_sql_line = (
                            f"\n- **Reference SQL from documentation** (shape / style guide):\n"
                            f"```sql\n{sel.reference_sql}\n```"
                        )
                    prompt = GUIDED_GENERATION_PROMPT.format(
                        target_dbms=dbms,
                        execution_requirements=execution_requirements_for(dbms),
                        dbms_style_guidance=dbms_style_guidance,
                        dbms_region_guidance=dbms_region_guidance,
                        dbms_mutation_guidance=dbms_mutation_guidance,
                        model_guidance=model_guidance,
                        seed_template_guidance=generation_seed_template_guidance,
                        functional_region=(
                            f"{sel.functional_name} (chapter: {sel.document_chapter}; "
                            f"partition: {sel.partition_kind})"
                        ),
                        syntactic_subregion=sel.syntactic_subregion,
                        composite_features=composite_block
                        + f"\n- **Syntax path example**: `{sel.syntax_path_example}`"
                        + ref_sql_line,
                        error_memory_list=errors.format_list(),
                    )
                    texts = llm.generate(prompt, batch_size=1, temperature=gen_temp, max_length=gen_tokens)
                    raw_sql = _strip_markdown_sql_fence(texts[0]) if texts else ""
            if dbms == "duckdb" and bool(self.guided.get("duckdb_generation_recovery", True)):
                duckdb_recovery_reason = _duckdb_sql_needs_recovery(raw_sql)
                if duckdb_recovery_reason:
                    if duckdb_recovery_count < duckdb_recovery_max_cases:
                        forced_seed = _duckdb_recovery_seed(sel, i)
                        raw_sql = forced_seed[3]
                        recovery_reason = duckdb_recovery_reason
                        duckdb_recovery_count += 1
                        logger.info(
                            f"[Gen {i+1}/{max_iter}] DuckDB recovery seed substituted "
                            f"before execution: {forced_seed[0]} | reason={duckdb_recovery_reason} | "
                            f"recovery={duckdb_recovery_count}/{duckdb_recovery_max_cases}"
                        )
                    else:
                        prevalidation_error = (
                            f"DuckDB invalid SQL: {duckdb_recovery_reason} and recovery budget exhausted"
                        )
                        recovery_reason = "recovery_budget_exhausted"
            if (
                dbms == "postgresql"
                and bool(self.guided.get("postgresql_generation_recovery", True))
                and _postgresql_output_is_degenerate(raw_sql)
            ):
                if postgresql_recovery_count < postgresql_recovery_max_cases:
                    forced_seed = _postgresql_recovery_seed(sel, i)
                    raw_sql = forced_seed[3]
                    recovery_reason = "degenerate_llm_output"
                    postgresql_recovery_count += 1
                    logger.info(
                        f"[Gen {i+1}/{max_iter}] PostgreSQL recovery seed substituted "
                        f"before execution: {forced_seed[0]} | "
                        f"recovery={postgresql_recovery_count}/{postgresql_recovery_max_cases}"
                    )
                else:
                    prevalidation_error = (
                        "PostgreSQL invalid SQL: degenerate model output and "
                        "recovery budget exhausted"
                    )
                    recovery_reason = "recovery_budget_exhausted"
            path = os.path.join(initial_dir, f"init_{i:04d}.fuzz")
            with open(path, "w", encoding="utf-8") as f:
                f.write(raw_sql)
            generated_paths.append(path)

            sql_fp = _sql_fingerprint(raw_sql)
            duplicate_of = sqlite_generation_seen_hashes.get(sql_fp)
            sqlite_generation_seen_hashes[sql_fp] = {
                "index": i,
                "path": path,
                "partition": forced_seed[1] if forced_seed is not None else (
                    "curated" if sel is None else sel.partition_kind
                ),
            }
            diag_before = (
                _coverage_diag_snapshot(coverage_tracker)
                if sqlite_generation_diag_path is not None
                else None
            )
            if prevalidation_error:
                label = "INVALID"
                err = prevalidation_error
            else:
                res, err = target.validate_sql(path)
                label = _result_label(res)
                if label != "INVALID":
                    coverage_tracker.record_query()
            if (
                dbms == "duckdb"
                and label != "SAFE"
                and bool(self.guided.get("duckdb_generation_recovery", True))
                and duckdb_recovery_count < duckdb_recovery_max_cases
                and not is_infrastructure_error(err or label)
            ):
                recovery_seed = _duckdb_recovery_seed(sel, i + duckdb_recovery_count + 1)
                raw_sql = recovery_seed[3]
                forced_seed = recovery_seed
                recovery_reason = f"post_execution_{label.lower()}"
                duckdb_recovery_count += 1
                with open(path, "w", encoding="utf-8") as f:
                    f.write(raw_sql)
                res, err = target.validate_sql(path)
                label = _result_label(res)
                if label != "INVALID":
                    coverage_tracker.record_query()
                sql_fp = _sql_fingerprint(raw_sql)
                logger.info(
                    f"[Gen {i+1}/{max_iter}] DuckDB post-execution recovery retried "
                    f"with seed={recovery_seed[0]} | result={label} | "
                    f"recovery={duckdb_recovery_count}/{duckdb_recovery_max_cases}"
                )
            if label != "SAFE":
                errors.add(err or label, raw_sql)
                if sel is not None:
                    selector.record_feedback(
                        sel,
                        is_safe=False,
                        error_msg=err or label,
                    )
                if is_infrastructure_error(err or label):
                    stop_reason = "generation_db_unreachable"
                    logger.info(
                        f"[Gen {i+1}/{max_iter}] database unreachable — aborting generation "
                        f"({(err or '')[:200]})"
                    )
                    break
            else:
                safe_paths.append(path)

            if forced_seed is not None:
                region_name = forced_seed[0]
                subregion_name = forced_seed[1]
                partition_kind = forced_seed[1]
            else:
                region_name = "curated_deep_seed" if sel is None else sel.functional_name
                subregion_name = f"seed_{i + 1}" if sel is None else sel.syntactic_subregion
                partition_kind = "curated" if sel is None else sel.partition_kind
            record = IterationRecord(
                i,
                "generate",
                0,
                0.0,
                label,
                functional_region=region_name,
                syntactic_subregion=subregion_name,
                partition_kind=partition_kind,
                sql_path=path,
            )
            records.append(record)
            if label == "SAFE" and sel is not None and not recovery_reason:
                pending_safe_feedback.append((len(records) - 1, sel))

            err_hint = ""
            if label != "SAFE" and err:
                err_hint = f" | err={(err or '')[:180].replace(chr(10), ' ')}"
            logger.info(
                f"[Gen {i+1}/{max_iter}] {label} | "
                f"region={region_name} | sub={subregion_name} | "
                f"generated={len(generated_paths)} safe={len(safe_paths)} "
                f"sql_fp={sql_fp}{' duplicate_of=' + str(duplicate_of['index']) if duplicate_of else ''}{err_hint}"
            )
            if diag_paths is not None:
                _append_jsonl(
                    diag_paths["generation"],
                    {
                        "event": "generation_case",
                        "index": i,
                        "dbms": dbms,
                        "path": path,
                        "result": label,
                        "error": (err or "")[:500],
                        "sql_fp": sql_fp,
                        "duplicate_of": duplicate_of,
                        "chars": len(raw_sql),
                        "preview": _sql_preview(raw_sql),
                        "region": region_name,
                        "subregion": subregion_name,
                        "partition": partition_kind,
                        "generated_count": len(generated_paths),
                        "safe_count": len(safe_paths),
                        "recovery_reason": recovery_reason,
                        "coverage_before": diag_before,
                    },
                )

            if (i + 1) % coverage_interval == 0 or (i + 1) == max_iter:
                coverage_tracker.collect_round(f"generation_{i + 1}")
                signal_name, current_signal_hits = coverage_tracker.guidance_metric()
                current_branches = coverage_tracker.branch_hits()
                growth = max(0, current_signal_hits - prev_gen_signal_hits)
                sqlite_generation_zero_growth_streak = (
                    sqlite_generation_zero_growth_streak + 1 if growth == 0 else 0
                )
                logger.info(
                    f"Generation coverage checkpoint [{i + 1}/{max_iter}]: "
                    f"+{signal_name}={growth} | total_{signal_name}={current_signal_hits}"
                )
                if dbms == "sqlite" and growth == 0:
                    logger.info(
                        f"SQLite generation repeat detected: seed={i + 1} did not move {signal_name}; "
                        f"zero_growth_streak={sqlite_generation_zero_growth_streak} | "
                        f"path={os.path.basename(path)}"
                    )
                logger.info(
                    f"Generation coverage totals [{i + 1}/{max_iter}]: "
                    f"lines={coverage_tracker.last_overall.get('lines_hit', 0)}/"
                    f"{coverage_tracker.last_overall.get('lines_total', 0)} | "
                    f"functions={coverage_tracker.last_overall.get('functions_hit', 0)}/"
                    f"{coverage_tracker.last_overall.get('functions_total', 0)} | "
                    f"branches={coverage_tracker.last_overall.get('branches_hit', 0)}/"
                    f"{coverage_tracker.last_overall.get('branches_total', 0)}"
                )
                if coverage_interval == 1 and records:
                    records[-1].coverage_delta = float(growth)
                    records[-1].branches_after = current_branches
                    records[-1].coverage_signal = signal_name
                    records[-1].coverage_signal_after = current_signal_hits
                if sqlite_generation_diag_path is not None and diag_before is not None:
                    diag_after = _coverage_diag_snapshot(coverage_tracker)
                    partition_key = (
                        forced_seed[1]
                        if forced_seed is not None
                        else ("curated" if sel is None else str(sel.partition_kind))
                    )
                    partition_bucket = sqlite_generation_partition_summary.setdefault(
                        partition_key,
                        {
                            "cases": 0,
                            "safe": 0,
                            "repeat_cases": 0,
                            "line_delta": 0,
                            "function_delta": 0,
                            "branch_delta": 0,
                            "signal_delta": 0,
                            "signals": [],
                        },
                    )
                    partition_bucket["cases"] += 1
                    partition_bucket["safe"] += 1 if label == "SAFE" else 0
                    partition_bucket["repeat_cases"] += 1 if growth == 0 else 0
                    partition_bucket["line_delta"] += int(diag_after["lines_hit"]) - int(diag_before["lines_hit"])
                    partition_bucket["function_delta"] += int(diag_after["functions_hit"]) - int(diag_before["functions_hit"])
                    partition_bucket["branch_delta"] += int(diag_after["branches_hit"]) - int(diag_before["branches_hit"])
                    partition_bucket["signal_delta"] += max(0, current_signal_hits - prev_gen_signal_hits)
                    partition_bucket["signals"] = sorted(
                        set(partition_bucket.get("signals", [])) | {signal_name}
                    )
                    _append_jsonl(
                        sqlite_generation_diag_path,
                        {
                            "event": "sqlite_generation_case",
                            "index": i,
                            "region": region_name,
                            "subregion": subregion_name,
                            "partition": partition_key,
                            "curated": sel is None,
                            "forced": forced_seed is not None,
                            "path": path,
                            "result": label,
                            "error": (err or "")[:500],
                            "chars": len(raw_sql),
                            "sql_fp": sql_fp,
                            "duplicate_of": duplicate_of,
                            "coverage_signal": signal_name,
                            "signal_delta": max(0, current_signal_hits - prev_gen_signal_hits),
                            "zero_growth_streak": sqlite_generation_zero_growth_streak,
                            "repeat_signal": bool(growth == 0),
                            "sql_subsystems": _sqlite_sql_subsystems(raw_sql),
                            "line_delta": int(diag_after["lines_hit"]) - int(diag_before["lines_hit"]),
                            "function_delta": int(diag_after["functions_hit"]) - int(diag_before["functions_hit"]),
                            "branch_delta": int(diag_after["branches_hit"]) - int(diag_before["branches_hit"]),
                            "before": diag_before,
                            "after": diag_after,
                        },
                    )
                if pending_safe_feedback:
                    per_safe_gain = growth / len(pending_safe_feedback) if growth > 0 else 0.0
                    for rec_idx, pending_sel in pending_safe_feedback:
                        records[rec_idx].coverage_delta = per_safe_gain
                        records[rec_idx].branches_after = current_branches
                        records[rec_idx].coverage_signal = signal_name
                        records[rec_idx].coverage_signal_after = current_signal_hits
                        selector.record_feedback(
                            pending_sel,
                            is_safe=True,
                            coverage_delta=per_safe_gain,
                        )
                    pending_safe_feedback.clear()
                if diag_paths is not None:
                    _append_jsonl(
                        diag_paths["generation"],
                        {
                            "event": "generation_checkpoint",
                            "index": i,
                            "dbms": dbms,
                            "label": f"generation_{i + 1}",
                            "coverage_signal": signal_name,
                            "signal_delta": growth,
                            "signal_after": current_signal_hits,
                            "branches_after": current_branches,
                            "coverage_after": _coverage_diag_snapshot(coverage_tracker),
                            "coverage_history_size": len(coverage_tracker.history),
                        },
                    )
                prev_gen_signal_hits = current_signal_hits

        if dbms == "sqlite" and sqlite_generation_diag_path is not None:
            summary_path = os.path.join(os.path.dirname(sqlite_generation_diag_path), "sqlite_generation_summary.json")
            with open(summary_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "mode": "sqlite_generation",
                        "curated_limit": curated_limit,
                        "cases": len(generated_paths),
                        "zero_growth_streak": sqlite_generation_zero_growth_streak,
                        "sql_fingerprints": sqlite_generation_seen_hashes,
                        "partitions": sqlite_generation_partition_summary,
                        "diagnostic_log": sqlite_generation_diag_path,
                        "coverage_artifacts": coverage_tracker.coverage_artifact_inventory(),
                        "final_coverage": _coverage_diag_snapshot(coverage_tracker),
                    },
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
            logger.info(
                f"SQLite generation summary written: {summary_path} | "
                f"partitions={list(sqlite_generation_partition_summary.keys())}"
            )
        if diag_paths is not None:
            _append_jsonl(
                diag_paths["timeline"],
                {
                    "event": "generation_phase_summary",
                    "generated": len(generated_paths),
                    "safe": len(safe_paths),
                    "stop_reason": stop_reason,
                    "generation_log": diag_paths["generation"],
                },
            )

        return generated_paths, safe_paths, stop_reason, records

    def _run_mutation_phase(
        self,
        *,
        llm: Any,
        target: Any,
        dbms: str,
        errors: ErrorMemoryFormatter,
        initial_paths: List[str],
        mutated_dir: str,
        logger: Logger,
        records: List[IterationRecord],
        coverage_tracker: CoverageTracker,
        coverage_interval: int,
        diag_paths: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, List[str], str, List[IterationRecord]]:
        coverage_interval = max(1, int(coverage_interval))
        stagnation_limit = int(self.guided.get("mutation_stagnation_rounds", 1))
        stagnation_check_interval = int(
            self.guided.get("mutation_stagnation_check_interval", coverage_interval)
        )
        stagnation_check_interval = max(1, stagnation_check_interval)
        if bool(self.guided.get("mutation_collect_after_each_case", False)):
            stagnation_check_interval = 1
        min_coverage_growth = max(
            1,
            int(
                self.guided.get(
                    "mutation_min_coverage_growth",
                    self.guided.get("mutation_min_branch_growth", 1),
                )
            ),
        )
        ema_alpha = float(self.guided.get("mutation_seed_gain_alpha", 0.3))
        ema_alpha = min(1.0, max(0.0, ema_alpha))
        max_queue_size = int(self.guided.get("mutation_max_queue_size", 1000))
        max_queue_size = max(1, max_queue_size)
        max_attempts = int(self.guided.get("mutation_max_attempts", 600))
        min_attempts_before_stagnation = int(
            self.guided.get("mutation_min_attempts_before_stagnation", 0)
        )
        min_attempts_before_stagnation = max(0, min_attempts_before_stagnation)
        max_runtime_sec = int(self.guided.get("mutation_max_runtime_seconds", 86400))
        max_runtime_sec = max(1, max_runtime_sec)
        exploration_probability = float(
            self.guided.get("mutation_rule_exploration_probability", 0.15)
        )
        exploration_probability = min(1.0, max(0.0, exploration_probability))
        max_branch_bonus = float(self.guided.get("mutation_rule_max_branch_bonus", 2.0))
        max_branch_bonus = max(0.0, max_branch_bonus)
        combo_probability = float(self.guided.get("mutation_rule_combo_probability", 0.25))
        llm_model_tier = model_tier_for(str(self.llm_cfg.get("model_name", "")))
        combo_probability = _apply_model_profile(
            combo_probability, tier=llm_model_tier, kind="combo"
        )
        combo_size = int(self.guided.get("mutation_rule_combo_size", 2))
        combo_size = max(2, combo_size)
        query_combo_boost = float(self.guided.get("mutation_query_combo_boost", 0.15))
        query_combo_boost = max(0.0, query_combo_boost)
        dql_combo_penalty = float(self.guided.get("mutation_dql_combo_penalty", 0.0))
        dql_combo_penalty = max(0.0, dql_combo_penalty)
        ddl_combo_penalty = float(self.guided.get("mutation_ddl_combo_penalty", 0.12))
        ddl_combo_penalty = max(0.0, ddl_combo_penalty)
        mut_temp = _apply_model_profile(
            float(self.guided.get("mutation_temperature", 0.2)),
            tier=llm_model_tier,
            kind="temperature",
        )
        mut_tokens = int(self.guided.get("max_tokens_mutate", 2048))
        max_examples = int(self.guided.get("mutation_rule_max_examples", 3))
        mutation_mode = str(self.guided.get("mutation_mode", "mcts_rule")).lower()
        sqlite_probe_enabled = bool(
            self.guided.get("mutation_sqlite_coverage_probe", dbms == "sqlite")
        )
        sqlite_probe_separate_execution = bool(
            self.guided.get("mutation_sqlite_probe_separate_execution", True)
        )
        sqlite_probe_append_to_llm = bool(
            self.guided.get("mutation_sqlite_probe_append_to_llm", False)
        )
        sqlite_force_enabled = bool(
            self.guided.get("mutation_sqlite_force_exploration", dbms == "sqlite")
        )
        sqlite_force_max_cases = int(
            self.guided.get("mutation_sqlite_force_max_cases", 24)
        )
        sqlite_force_max_cases = max(0, sqlite_force_max_cases)
        duckdb_force_enabled = bool(
            self.guided.get("mutation_duckdb_force_exploration", dbms == "duckdb")
        )
        duckdb_force_max_cases = int(
            self.guided.get("mutation_duckdb_force_max_cases", max_attempts)
        )
        duckdb_force_max_cases = max(0, duckdb_force_max_cases)
        branch_focus_after_rounds = int(
            self.guided.get("mutation_branch_focus_after_stagnation", 1)
        )
        branch_focus_after_rounds = max(0, branch_focus_after_rounds)
        branch_focus_keywords = self.guided.get(
            "mutation_branch_focus_keywords",
            [
                "recursive",
                "json",
                "exists",
                "case",
                "union",
                "intersect",
                "except",
                "having",
                "cte",
                "subquery",
                "join",
                "window",
                "trigger",
                "index",
            ],
        )
        deep_rule_probability = float(
            self.guided.get(
                "mutation_deep_rule_probability",
                self.guided.get("mutation_sqlite_deep_rule_probability", 0.0),
            )
        )
        deep_rule_probability = min(1.0, max(0.0, deep_rule_probability))
        deep_rule_keywords = self.guided.get(
            "mutation_deep_rule_keywords",
            self.guided.get(
                "mutation_sqlite_deep_rule_keywords",
                [
                    "alter",
                    "constraint",
                    "index",
                    "foreign key",
                    "generated",
                    "temporary",
                    "insert",
                    "upsert",
                    "conflict",
                    "update",
                    "delete",
                    "default",
                    "vacuum",
                    "explain",
                ],
            ),
        )
        if deep_rule_keywords is None:
            deep_rule_keywords = [
                "alter",
                "constraint",
                "index",
                "foreign key",
                "generated",
                "temporary",
                "insert",
                "upsert",
                "conflict",
                "update",
                "delete",
                "default",
                "vacuum",
                "explain",
            ]
        if "mutation_deep_rule_keywords" not in self.guided and dbms == "sqlite":
            deep_rule_keywords = self.guided.get(
                "mutation_sqlite_deep_rule_keywords",
                deep_rule_keywords,
            )
        legacy_sqlite_deep_rule_keywords = self.guided.get(
            "mutation_sqlite_deep_rule_keywords",
            [
                "alter",
                "constraint",
                "index",
                "foreign key",
                "generated",
                "temporary",
                "insert",
                "upsert",
                "conflict",
                "update",
                "delete",
                "default",
                "vacuum",
                "explain",
            ],
        )
        if "mutation_deep_rule_keywords" not in self.guided and dbms == "sqlite":
            deep_rule_keywords = legacy_sqlite_deep_rule_keywords
        dbms_style_guidance = dbms_style_guidance_for(dbms)
        dbms_region_guidance = dbms_region_guidance_for(dbms)
        dbms_mutation_guidance = dbms_mutation_guidance_for(dbms)
        model_guidance = llm_model_guidance_for(dbms, str(self.llm_cfg.get("model_name", "")))
        mutation_seed_template_guidance = dbms_mutation_seed_template_for(dbms)

        rule_pool = MutationRulePool(dbms)
        rule_stats = (
            {"simple_prompt": RuleStats(rule_id="simple_prompt")}
            if mutation_mode == "simple_prompt"
            else rule_pool.initial_stats()
        )
        branch_focus_candidates = (
            rule_pool.matching_rule_ids(branch_focus_keywords)
            if mutation_mode != "simple_prompt"
            else []
        )
        branch_focus_candidate_set = set(branch_focus_candidates)
        deep_rule_candidates = (
            rule_pool.matching_rule_ids(deep_rule_keywords)
            if mutation_mode != "simple_prompt"
            else []
        )
        deep_rule_candidate_set = set(deep_rule_candidates)
        if dbms == "postgresql":
            rule_stats = {
                rid: stat
                for rid, stat in rule_stats.items()
                if rid == "simple_prompt" or not _postgresql_rule_blocked(rule_pool, rid)
            }
            branch_focus_candidates = [
                rid for rid in branch_focus_candidates if rid in rule_stats
            ]
            branch_focus_candidate_set = set(branch_focus_candidates)
            deep_rule_candidates = [
                rid for rid in deep_rule_candidates if rid in rule_stats
            ]
            deep_rule_candidate_set = set(deep_rule_candidates)
        mutated_paths: List[str] = []
        stagnation = 0
        round_idx = 0
        stop_reason = "mutation_coverage_saturation"
        mut_counter = 0
        postgresql_mutation_recovery_count = 0
        postgresql_mutation_recovery_max_cases = max(
            0,
            int(self.guided.get("postgresql_recovery_max_cases", 64)),
        )
        sqlite_force_counter = 0
        duckdb_force_counter = 0
        sqlite_force_artifact_dir = os.path.join(mutated_dir, "sqlite_force_artifacts")
        if dbms == "sqlite" and sqlite_force_enabled:
            os.makedirs(sqlite_force_artifact_dir, exist_ok=True)

        heap_seq = 0
        best_heap: List[tuple] = []
        worst_heap: List[tuple] = []
        active_seeds: Dict[int, MutationSeed] = {}

        def push_seed(seed: MutationSeed) -> None:
            """Keep only the highest-potential seeds with O(log n) updates."""
            nonlocal heap_seq
            priority = float(seed.avg_gain)
            while worst_heap and worst_heap[0][2] not in active_seeds:
                heapq.heappop(worst_heap)
            if len(active_seeds) >= max_queue_size:
                if worst_heap and priority <= worst_heap[0][0]:
                    return
                if worst_heap:
                    _, _, stale_id = heapq.heappop(worst_heap)
                    active_seeds.pop(stale_id, None)

            seed_key = heap_seq
            heap_seq += 1
            active_seeds[seed_key] = seed
            heapq.heappush(best_heap, (-priority, seed.generation, seed_key))
            heapq.heappush(worst_heap, (priority, -seed.generation, seed_key))

        def pop_seed() -> Optional[MutationSeed]:
            while best_heap:
                _, _, seed_key = heapq.heappop(best_heap)
                seed = active_seeds.pop(seed_key, None)
                if seed is not None:
                    return seed
            return None

        for idx, path in enumerate(initial_paths):
            with open(path, "r", encoding="utf-8") as f:
                sql = f.read()
            seed = MutationSeed(
                seed_id=f"init_{idx:04d}",
                sql=sql,
                source_path=path,
                last_safe_sql=sql,
                generation=0,
            )
            push_seed(seed)

        coverage_tracker.collect_round("baseline")
        if diag_paths is not None:
            _append_jsonl(
                diag_paths["mutation"],
                {
                    "event": "mutation_baseline",
                    "dbms": dbms,
                    "seed_count": len(initial_paths),
                    "coverage": _coverage_diag_snapshot(coverage_tracker),
                },
            )
        mutation_started_at = time.time()
        prev_check_signal_hits = coverage_tracker.guidance_hits()
        check_attempts = 0
        check_safe_count = 0
        check_infra_failures = 0
        window_growth = 0
        pending_mutation_successes: List[Dict[str, Any]] = []

        logger.info(
            f"--- Adaptive mutation, queue size={len(active_seeds)}, "
            f"stagnation_check_interval={stagnation_check_interval}, "
            f"min_coverage_growth={min_coverage_growth}, "
            f"min_attempts_before_stagnation={min_attempts_before_stagnation}, "
            f"max_queue_size={max_queue_size}, "
            f"max_runtime_sec={max_runtime_sec} ---"
        )
        logger.info(
            f"Mutation inputs: seeds={len(initial_paths)} | "
            f"rule_pool={len(rule_stats)} | "
            f"exploration_probability={exploration_probability:.2f} | "
            f"combo_probability={combo_probability:.2f} | "
            f"query_combo_boost={query_combo_boost:.2f} | "
            f"dql_combo_penalty={dql_combo_penalty:.2f} | "
            f"ddl_combo_penalty={ddl_combo_penalty:.2f} | "
            f"combo_size={combo_size} | max_examples={max_examples} | "
            f"sqlite_probe={sqlite_probe_enabled} | "
            f"sqlite_probe_separate_execution={sqlite_probe_separate_execution} | "
            f"sqlite_probe_append_to_llm={sqlite_probe_append_to_llm} | "
            f"sqlite_force_enabled={sqlite_force_enabled} | "
            f"sqlite_force_max_cases={sqlite_force_max_cases} | "
            f"collect_after_each_case={stagnation_check_interval == 1} | "
            f"branch_focus_candidates={len(branch_focus_candidates)} | "
            f"deep_rule_probability={deep_rule_probability:.2f} | "
            f"deep_rule_candidates={len(deep_rule_candidates)}"
        )
        if dbms == "sqlite" and sqlite_probe_enabled:
            logger.info(
                "SQLite subsystem probe pool: "
                "16 buckets = planner_index, json, trigger_conflict, cte_window, "
                "collation_view, constraints_storage, generated_upsert, temp_attach, "
                "pragma_stats, transaction_conflict, alter_schema, pragma_maintenance, "
                "vacuum_maintenance, strict_constraints, recursive_trigger, "
                "partial_unique_index"
            )
        if dbms == "sqlite" and sqlite_force_enabled:
            logger.info(
                "SQLite FORCE exploration pool: "
                "24 cases = shell_modes, shell_schema, shell_diagnostics, "
                "shell_parameters, shell_output, shell_backup, shell_recover, "
                "shell_trace, optional_dbstat, optional_fts5, optional_rtree, "
                "shell_import, error_recovery, parser_boundary, recursion_boundary, "
                "sorter_temp, journal_transaction, attach_uri, text_pattern, "
                "missing_function_error, schema_write_guard, shell_serialize, "
                "shell_lint, shell_help_error"
            )
        if deep_rule_candidates:
            sample_deep = deep_rule_candidates[:10]
            logger.info(
                f"Deep rule scheduler: dbms={dbms} | probability={deep_rule_probability:.2f} | "
                f"candidates={len(deep_rule_candidates)} | sample={sample_deep}"
            )

        sqlite_short_sprint = bool(
            self.guided.get("sqlite_short_sprint_mode", False)
        )
        if dbms == "sqlite" and sqlite_short_sprint:
            sprint_cases = int(self.guided.get("sqlite_short_sprint_cases", 4))
            if max_attempts > 0:
                sprint_cases = min(sprint_cases, max_attempts)
            sprint_cases = max(0, sprint_cases)
            sprint_dir = os.path.join(mutated_dir, "sqlite_short_sprint_artifacts")
            diag_dir = os.path.join(os.path.dirname(mutated_dir), "04_sqlite_diagnostics")
            os.makedirs(sprint_dir, exist_ok=True)
            os.makedirs(diag_dir, exist_ok=True)
            diag_path = os.path.join(diag_dir, "sqlite_short_sprint.jsonl")
            partition_summary: Dict[str, Dict[str, Any]] = {}

            logger.info(
                f"SQLite short sprint mode enabled: cases={sprint_cases} | "
                f"diag={diag_path} | strategy=partitioned deterministic coverage probes"
            )
            for sprint_idx in range(sprint_cases):
                sprint_name, sprint_bucket, sprint_rules, sprint_sql = _sqlite_short_sprint_sql(
                    sprint_idx,
                    sprint_dir,
                )
                sprint_path = os.path.join(
                    mutated_dir,
                    f"sprint_{sprint_idx:05d}_{sprint_bucket}.fuzz",
                )
                with open(sprint_path, "w", encoding="utf-8") as f:
                    f.write(sprint_sql)

                before = _coverage_diag_snapshot(coverage_tracker)
                logger.info(
                    f"SQLite short sprint execute [{sprint_idx + 1}/{sprint_cases}]: "
                    f"name={sprint_name} | bucket={sprint_bucket} | "
                    f"rules={sprint_rules} | path={os.path.basename(sprint_path)} | "
                    f"chars={len(sprint_sql)} | preview={sprint_sql[:220].replace(chr(10), ' ')}"
                )
                res, err = target.validate_sql(sprint_path)
                label = _result_label(res)
                coverage_tracker.record_query()
                mutated_paths.append(sprint_path)

                collect_label = f"sqlite_sprint_{sprint_idx + 1}_{sprint_bucket}"
                coverage_tracker.collect_round(collect_label)
                signal_name, signal_after = coverage_tracker.guidance_metric()
                after = _coverage_diag_snapshot(coverage_tracker)
                branch_delta = int(after["branches_hit"]) - int(before["branches_hit"])
                line_delta = int(after["lines_hit"]) - int(before["lines_hit"])
                function_delta = int(after["functions_hit"]) - int(before["functions_hit"])
                signal_before = (
                    int(before["branches_hit"])
                    if signal_name == "branches"
                    else int(before["lines_hit"])
                )
                signal_delta = max(0, int(signal_after) - signal_before)
                if label != "SAFE":
                    errors.add(err or label, sprint_sql)

                record = IterationRecord(
                    len(records),
                    "mutate",
                    int(after["branches_hit"]),
                    float(signal_delta),
                    label,
                    "+".join(sprint_rules),
                    "sqlite_short_sprint",
                    partition_kind=sprint_bucket,
                    sql_path=sprint_path,
                    coverage_signal=signal_name,
                    coverage_signal_after=int(signal_after),
                )
                records.append(record)
                bucket_summary = partition_summary.setdefault(
                    sprint_bucket,
                    {
                        "cases": 0,
                        "safe": 0,
                        "line_delta": 0,
                        "function_delta": 0,
                        "branch_delta": 0,
                        "signal_delta": 0,
                        "rules": [],
                    },
                )
                bucket_summary["cases"] += 1
                bucket_summary["safe"] += 1 if label == "SAFE" else 0
                bucket_summary["line_delta"] += line_delta
                bucket_summary["function_delta"] += function_delta
                bucket_summary["branch_delta"] += branch_delta
                bucket_summary["signal_delta"] += signal_delta
                bucket_summary["rules"] = sorted(
                    set(bucket_summary.get("rules", [])) | set(sprint_rules)
                )

                event = {
                    "event": "sqlite_short_sprint_case",
                    "index": sprint_idx,
                    "name": sprint_name,
                    "bucket": sprint_bucket,
                    "rules": sprint_rules,
                    "path": sprint_path,
                    "result": label,
                    "error": (err or "")[:500],
                    "sql_subsystems": _sqlite_sql_subsystems(sprint_sql),
                    "coverage_signal": signal_name,
                    "signal_delta": signal_delta,
                    "line_delta": line_delta,
                    "function_delta": function_delta,
                    "branch_delta": branch_delta,
                    "before": before,
                    "after": after,
                }
                _append_jsonl(diag_path, event)
                if diag_paths is not None:
                    _append_jsonl(
                        diag_paths["mutation"],
                        {
                            "event": "mutation_case",
                            "mode": "sqlite_short_sprint",
                            "index": sprint_idx,
                            "dbms": dbms,
                            "seed_id": "sqlite_short_sprint",
                            "path": sprint_path,
                            "result": label,
                            "error": (err or "")[:500],
                            "rules": sprint_rules,
                            "bucket": sprint_bucket,
                            "coverage_signal": signal_name,
                            "signal_delta": signal_delta,
                            "before": before,
                            "after": after,
                        },
                    )
                logger.info(
                    f"SQLite short sprint result [{sprint_idx + 1}/{sprint_cases}]: "
                    f"{label} | bucket={sprint_bucket} | +{signal_name}={signal_delta} | "
                    f"lines={before['lines_hit']}->{after['lines_hit']} ({line_delta:+d}) | "
                    f"functions={before['functions_hit']}->{after['functions_hit']} ({function_delta:+d}) | "
                    f"branches={before['branches_hit']}->{after['branches_hit']} ({branch_delta:+d})"
                )

            summary_path = os.path.join(diag_dir, "sqlite_partition_summary.json")
            with open(summary_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "mode": "sqlite_short_sprint",
                        "cases": sprint_cases,
                        "partitions": partition_summary,
                        "coverage_artifacts": coverage_tracker.coverage_artifact_inventory(),
                        "final_coverage": _coverage_diag_snapshot(coverage_tracker),
                        "diagnostic_log": diag_path,
                    },
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
            logger.info(
                f"SQLite short sprint complete: cases={sprint_cases} | "
                f"mutated_paths={len(mutated_paths)} | summary={summary_path}"
            )
            if diag_paths is not None:
                _append_jsonl(
                    diag_paths["timeline"],
                    {
                        "event": "mutation_phase_summary",
                        "mode": "sqlite_short_sprint",
                        "mutated": len(mutated_paths),
                        "rounds": sprint_cases,
                        "stop_reason": "sqlite_short_sprint_complete",
                        "mutation_log": diag_paths["mutation"],
                    },
                )
            return sprint_cases, mutated_paths, "sqlite_short_sprint_complete", records

        def _credit_pending_successes(
            total_gain: float,
            branches_after: int,
            signal_name: str,
            signal_after: int,
        ) -> None:
            if not pending_mutation_successes:
                return
            per_safe_gain = (
                total_gain / len(pending_mutation_successes)
                if total_gain > 0
                else 0.0
            )
            for pending in pending_mutation_successes:
                rec_idx = int(pending["record_index"])
                records[rec_idx].coverage_delta = per_safe_gain
                records[rec_idx].branches_after = branches_after
                records[rec_idx].coverage_signal = signal_name
                records[rec_idx].coverage_signal_after = signal_after
                logger.info(
                    f"Mutation actual coverage [{pending['seed'].seed_id}]: "
                    f"+{signal_name}={per_safe_gain:.1f} | "
                    f"signal_after={signal_after} | "
                    f"branches_after={branches_after}"
                )
                for rid in pending["rule_ids"]:
                    if rid in rule_pool.rules_by_id or rid == "simple_prompt":
                        rule_stats.setdefault(rid, RuleStats(rule_id=rid)).credit_coverage_gain(
                            per_safe_gain
                        )
                pending_seed = pending["seed"]
                pending_seed.avg_gain = (
                    (1.0 - ema_alpha) * pending_seed.avg_gain
                    + ema_alpha * per_safe_gain
                )
                new_seed = pending.get("new_seed")
                if new_seed is not None:
                    new_seed.avg_gain = max(new_seed.avg_gain, pending_seed.avg_gain)
                if per_safe_gain > 0 or pending_seed.avg_gain > 0:
                    push_seed(pending_seed)
                    if new_seed is not None:
                        push_seed(new_seed)
            by_kind: Dict[str, int] = {}
            by_bucket: Dict[str, int] = {}
            for pending in pending_mutation_successes:
                kind = str(pending.get("source_kind", "llm_mutation"))
                bucket = str(pending.get("probe_bucket", "none"))
                by_kind[kind] = by_kind.get(kind, 0) + 1
                if bucket != "none":
                    by_bucket[bucket] = by_bucket.get(bucket, 0) + 1
            logger.info(
                f"Coverage credit attribution: gain={total_gain:.1f} {signal_name} | "
                f"pending={len(pending_mutation_successes)} | by_kind={by_kind} | "
                f"coverage_buckets={by_bucket}"
            )
            if total_gain > 0:
                logger.info(
                    f"Credited {total_gain:.1f} new {signal_name} hit(s) across "
                    f"{len(pending_mutation_successes)} SAFE mutation/probe case(s) | "
                    f"by_kind={by_kind} | coverage_buckets={by_bucket}"
                )
            pending_mutation_successes.clear()

        def _rule_combo_probability(rule_ids: List[str]) -> float:
            cats = [
                rule_pool.get_rule(rid).get("category", "")
                for rid in rule_ids
                if rid != "simple_prompt"
            ]
            if not cats:
                return combo_probability
            unique_cats = set(cats)
            if len(unique_cats) > 1:
                return max(0.03, combo_probability - 0.30)
            if all(cat == "DQL" for cat in cats):
                return max(0.03, min(0.9, combo_probability + query_combo_boost - dql_combo_penalty))
            if any(cat == "DDL" for cat in cats):
                return max(0.05, combo_probability - ddl_combo_penalty)
            return combo_probability

        def _combo_candidates(base_rule_id: str) -> List[str]:
            base_rule = rule_pool.get_rule(base_rule_id)
            base_cat = base_rule.get("category", "")
            candidates = [
                rid
                for rid in rule_stats.keys()
                if rid != base_rule_id
                and rid != "simple_prompt"
                and rid in rule_pool.rules_by_id
                and rule_pool.get_rule(rid).get("category", "") == base_cat
            ]
            if base_cat == "DDL":
                # DDL rules stay mostly single-rule to avoid structural clashes.
                return []
            if dbms == "postgresql":
                candidates = [
                    rid
                    for rid in candidates
                    if _postgresql_rule_combo_allowed(rule_pool, [base_rule_id, rid])
                ]
            return candidates

        def _combo_rule_score(rule_ids: List[str]) -> float:
            scores = [
                rule_stats[rid].score(max_branch_bonus=max_branch_bonus)
                for rid in rule_ids
                if rid in rule_stats
            ]
            return max(scores) if scores else 0.0

        while active_seeds and stagnation < stagnation_limit:
            if max_attempts > 0 and mut_counter >= max_attempts:
                stop_reason = "mutation_max_attempts"
                logger.info(f"Stopping mutation: reached max attempts ({max_attempts})")
                break
            if time.time() - mutation_started_at >= max_runtime_sec:
                stop_reason = "mutation_max_runtime"
                logger.info(f"Stopping mutation: reached max runtime ({max_runtime_sec}s)")
                break

            seed = pop_seed()
            if seed is None:
                break

            if mutation_mode == "simple_prompt":
                rule_id = "simple_prompt"
                rule_ids = [rule_id]
                logger.info(
                    f"Mutation choice [{seed.seed_id}]: simple_prompt | "
                    f"seed_generation={seed.generation} | queue={len(active_seeds)}"
                )
                mut_prompt = SIMPLE_MUTATION_PROMPT.format(
                    target_dbms=dbms,
                    execution_requirements=execution_requirements_for(dbms),
                    dbms_style_guidance=dbms_style_guidance,
                    dbms_region_guidance=dbms_region_guidance,
                    dbms_mutation_guidance=dbms_mutation_guidance,
                    model_guidance=model_guidance,
                    seed_template_guidance=mutation_seed_template_guidance,
                    error_memory_list=errors.format_list(),
                    original_sql=seed.sql,
                )
            else:
                base_rule_id: Optional[str] = None
                focus_candidates = (
                    branch_focus_candidates
                    if branch_focus_candidates and stagnation >= branch_focus_after_rounds
                    else None
                )
                deep_candidates = (
                    deep_rule_candidates
                    if deep_rule_candidates
                    and random.random() < deep_rule_probability
                    else None
                )
                if deep_candidates:
                    focus_candidates = deep_candidates
                    scheduler_name = "deep_rule"
                else:
                    scheduler_name = "branch_focus" if focus_candidates else "adaptive"
                if mutation_mode == "random_rule":
                    base_rule_id = random.choice(focus_candidates) if focus_candidates else rule_pool.random_choice()
                    combo_p = _rule_combo_probability([base_rule_id])
                    candidates = _combo_candidates(base_rule_id)
                    if focus_candidates and scheduler_name == "branch_focus":
                        candidates = [rid for rid in candidates if rid in branch_focus_candidate_set] or candidates
                    elif focus_candidates and scheduler_name == "deep_rule":
                        candidates = [rid for rid in candidates if rid in deep_rule_candidate_set] or candidates
                    if candidates and random.random() < combo_p:
                        picked = rule_pool.weighted_choice_group(
                            rule_stats,
                            candidate_rule_ids=candidates,
                            k=max(1, combo_size - 1),
                            exploration_probability=exploration_probability,
                            max_branch_bonus=max_branch_bonus,
                        )
                        rule_ids = [base_rule_id, *[rid for rid in picked if rid != base_rule_id]]
                        if dbms == "postgresql" and not _postgresql_rule_combo_allowed(rule_pool, rule_ids):
                            rule_ids = [base_rule_id]
                    else:
                        rule_ids = [base_rule_id]
                else:
                    base_rule_id = rule_pool.weighted_choice(
                        rule_stats,
                        candidate_rule_ids=focus_candidates,
                        exploration_probability=exploration_probability,
                        max_branch_bonus=max_branch_bonus,
                    )
                    combo_p = _rule_combo_probability([base_rule_id])
                    candidates = _combo_candidates(base_rule_id)
                    if focus_candidates and scheduler_name == "branch_focus":
                        candidates = [rid for rid in candidates if rid in branch_focus_candidate_set] or candidates
                    elif focus_candidates and scheduler_name == "deep_rule":
                        candidates = [rid for rid in candidates if rid in deep_rule_candidate_set] or candidates
                    if candidates and random.random() < combo_p:
                        picked = rule_pool.weighted_choice_group(
                            rule_stats,
                            candidate_rule_ids=candidates,
                            k=max(1, combo_size - 1),
                            exploration_probability=exploration_probability,
                            max_branch_bonus=max_branch_bonus,
                        )
                        rule_ids = [base_rule_id, *[rid for rid in picked if rid != base_rule_id]]
                        if dbms == "postgresql" and not _postgresql_rule_combo_allowed(rule_pool, rule_ids):
                            rule_ids = [base_rule_id]
                    else:
                        rule_ids = [base_rule_id]
                rule_id = "+".join(rule_ids)
                logger.info(
                    f"Mutation choice [{seed.seed_id}]: rule_ids={rule_ids} | "
                    f"base_rule={base_rule_id or rule_ids[0]} | "
                    f"combo={len(rule_ids) > 1} | seed_generation={seed.generation} | "
                    f"scheduler={scheduler_name}"
                )
                logger.info(
                    f"Mutation rule detail [{seed.seed_id}]: "
                    f"categories={[rule_pool.get_rule(rid).get('category', '') for rid in rule_ids]} | "
                    f"combo_p={combo_p:.2f} | exploration={exploration_probability:.2f} | "
                    f"deep_pool_used={scheduler_name == 'deep_rule'} | "
                    f"focus_pool_size={len(focus_candidates or [])}"
                )
                direction = (
                    rule_pool.direction_for_rules(rule_ids, max_examples=max_examples)
                    if len(rule_ids) > 1
                    else rule_pool.direction_for_rule(rule_ids[0], max_examples=max_examples)
                )
                logger.info(
                    f"Mutation prompt context [{seed.seed_id}]: "
                    f"direction_key={direction.key} | "
                    f"instruction_preview={direction.instruction[:220].replace(chr(10), ' ')}"
                )
                mut_prompt = MUTATION_PROMPT.format(
                    target_dbms=dbms,
                    mutation_direction=direction.instruction,
                    execution_requirements=execution_requirements_for(dbms),
                    dbms_style_guidance=dbms_style_guidance,
                    dbms_region_guidance=dbms_region_guidance,
                    dbms_mutation_guidance=dbms_mutation_guidance,
                    model_guidance=model_guidance,
                    seed_template_guidance=mutation_seed_template_guidance,
                    error_memory_list=errors.format_list(),
                    original_sql=seed.sql,
                )
            if (
                dbms == "duckdb"
                and duckdb_force_enabled
                and duckdb_force_counter < duckdb_force_max_cases
            ):
                force_name, force_bucket, force_sql = _duckdb_force_exploration_sql(
                    duckdb_force_counter,
                    rule_ids,
                )
                force_path = os.path.join(
                    mutated_dir,
                    f"duckdb_force_{mut_counter:05d}_{seed.seed_id}_{force_bucket}.fuzz",
                )
                mut_counter += 1
                with open(force_path, "w", encoding="utf-8") as f:
                    f.write(force_sql)

                force_branch_prev = coverage_tracker.branch_hits()
                force_line_prev = int(coverage_tracker.last_overall.get("lines_hit", 0))
                force_func_prev = int(coverage_tracker.last_overall.get("functions_hit", 0))
                logger.info(
                    f"DuckDB FORCE case execute [{seed.seed_id}]: "
                    f"index={duckdb_force_counter}/{duckdb_force_max_cases} | "
                    f"name={force_name} | bucket={force_bucket} | "
                    f"rule_context={rule_ids} | path={os.path.basename(force_path)} | "
                    f"chars={len(force_sql)} | preview={force_sql[:220].replace(chr(10), ' ')}"
                )
                force_res, force_err = target.validate_sql(force_path)
                force_label = _result_label(force_res)
                if force_label != "INVALID":
                    coverage_tracker.record_query()
                check_attempts += 1
                duckdb_force_counter += 1
                force_line_curr = int(
                    coverage_tracker.last_overall.get("lines_hit", force_line_prev)
                )
                force_func_curr = int(
                    coverage_tracker.last_overall.get("functions_hit", force_func_prev)
                )
                mutated_paths.append(force_path)
                new_force_seed: Optional[MutationSeed] = None
                if force_label == "SAFE":
                    check_safe_count += 1
                    force_seed = MutationSeed(
                        seed_id=f"{seed.seed_id}_duckforce{duckdb_force_counter:05d}",
                        sql=force_sql,
                        source_path=force_path,
                        last_safe_sql=force_sql,
                        generation=seed.generation + 1,
                        avg_gain=max(seed.avg_gain, 1.0),
                    )
                    push_seed(force_seed)
                    push_seed(seed)
                    new_force_seed = force_seed
                    pending_mutation_successes.append(
                        {
                            "seed": seed,
                            "new_seed": new_force_seed,
                            "rule_ids": [f"duckdb_force:{force_bucket}"],
                            "record_index": len(records),
                            "source_kind": "duckdb_force",
                            "probe_name": force_name,
                            "probe_bucket": force_bucket,
                        }
                    )
                else:
                    push_seed(seed)
                    if is_infrastructure_error(force_err or force_label):
                        check_infra_failures += 1
                    errors.add(force_err or force_label, force_sql)
                err_hint = (
                    f" | err={(force_err or '')[:180].replace(chr(10), ' ')}"
                    if force_label != "SAFE" and force_err
                    else ""
                )
                logger.info(
                    f"DuckDB FORCE case result [{seed.seed_id}]: {force_label} | "
                    f"name={force_name} | bucket={force_bucket} | "
                    f"pending_for_attribution={len(pending_mutation_successes)}"
                    f"{err_hint}"
                )
                records.append(
                    IterationRecord(
                        len(records),
                        "duckdb_force",
                        force_branch_prev,
                        0.0,
                        force_label,
                        f"duckdb_force:{force_bucket}",
                        seed.seed_id,
                        partition_kind=force_name,
                        sql_path=force_path,
                    )
                )
                logger.info(
                    f"DuckDB FORCE cached coverage [{seed.seed_id}]: "
                    f"lines={force_line_prev}->{force_line_curr} "
                    f"({force_line_curr - force_line_prev:+d}) | "
                    f"functions={force_func_prev}->{force_func_curr} "
                    f"({force_func_curr - force_func_prev:+d}) | "
                    f"branches={force_branch_prev}->{force_branch_prev} (+0 cached; "
                    "authoritative delta is computed at checkpoint)"
                )

                if check_attempts >= stagnation_check_interval:
                    round_idx += 1
                    coverage_tracker.collect_round(f"round_{round_idx}_duckdb_force")
                    signal_name, current_signal_hits = coverage_tracker.guidance_metric()
                    branch_curr = coverage_tracker.branch_hits()
                    window_growth = max(0, current_signal_hits - prev_check_signal_hits)
                    logger.info(
                        f"Mutation coverage checkpoint [round_{round_idx} after duckdb_force]: "
                        f"+{signal_name}={window_growth} | total_{signal_name}={current_signal_hits} | "
                        f"safe={check_safe_count} | attempts={check_attempts} | "
                        f"infra_failures={check_infra_failures} | active_seeds={len(active_seeds)} | "
                        f"pending_for_attribution={len(pending_mutation_successes)} | "
                        f"force_bucket={force_bucket}"
                    )
                    _credit_pending_successes(
                        window_growth,
                        branch_curr,
                        signal_name,
                        current_signal_hits,
                    )
                    if check_attempts > 0 and check_infra_failures == check_attempts:
                        stop_reason = "mutation_db_unreachable"
                        logger.info(
                            f"Round {round_idx}: all {check_attempts} attempt(s) failed due to "
                            "database connectivity -> aborting mutation"
                        )
                        break
                    if (
                        window_growth < min_coverage_growth
                        and mut_counter >= min_attempts_before_stagnation
                    ):
                        stagnation += 1
                        logger.info(
                            f"Round {round_idx}: {signal_name} growth {window_growth} "
                            f"< {min_coverage_growth} after DuckDB FORCE execution "
                            f"({stagnation}/{stagnation_limit})"
                        )
                    else:
                        stagnation = 0
                        logger.info(
                            f"Round {round_idx}: {signal_name} growth {window_growth} "
                            "after DuckDB FORCE execution; continuing mutation scheduler"
                        )
                    prev_check_signal_hits = current_signal_hits
                    window_growth = 0
                    check_attempts = 0
                    check_safe_count = 0
                    check_infra_failures = 0
                    if stagnation >= stagnation_limit:
                        logger.info(
                            f"Stopping mutation: coverage growth below {min_coverage_growth} for "
                            f"{stagnation_limit} check window(s)"
                        )
                        break
                continue
            if (
                dbms == "sqlite"
                and sqlite_force_enabled
                and sqlite_force_counter < sqlite_force_max_cases
            ):
                force_name, force_bucket, force_sql = _sqlite_force_exploration_sql(
                    sqlite_force_counter,
                    rule_ids,
                    sqlite_force_artifact_dir,
                )
                force_path = os.path.join(
                    mutated_dir,
                    f"force_{sqlite_force_counter:05d}_{seed.seed_id}_{force_bucket}.fuzz",
                )
                with open(force_path, "w", encoding="utf-8") as f:
                    f.write(force_sql)

                force_branch_prev = coverage_tracker.branch_hits()
                force_line_prev = int(coverage_tracker.last_overall.get("lines_hit", 0))
                force_func_prev = int(coverage_tracker.last_overall.get("functions_hit", 0))
                logger.info(
                    f"SQLite FORCE case execute [{seed.seed_id}]: "
                    f"index={sqlite_force_counter}/{sqlite_force_max_cases} | "
                    f"name={force_name} | bucket={force_bucket} | "
                    f"rule_context={rule_ids} | path={os.path.basename(force_path)} | "
                    f"chars={len(force_sql)} | preview={force_sql[:220].replace(chr(10), ' ')}"
                )
                force_res, force_err = target.validate_sql(force_path)
                force_label = _result_label(force_res)
                coverage_tracker.record_query()
                check_attempts += 1
                sqlite_force_counter += 1
                force_line_curr = int(
                    coverage_tracker.last_overall.get("lines_hit", force_line_prev)
                )
                force_func_curr = int(
                    coverage_tracker.last_overall.get("functions_hit", force_func_prev)
                )
                mutated_paths.append(force_path)
                if force_label == "SAFE":
                    check_safe_count += 1
                    force_seed = MutationSeed(
                        seed_id=f"{seed.seed_id}_force{sqlite_force_counter:05d}",
                        sql=force_sql,
                        source_path=force_path,
                        last_safe_sql=force_sql,
                        generation=seed.generation + 1,
                        avg_gain=seed.avg_gain,
                    )
                    push_seed(force_seed)
                    new_force_seed: Optional[MutationSeed] = force_seed
                else:
                    new_force_seed = None
                    if is_infrastructure_error(force_err or force_label):
                        check_infra_failures += 1
                    errors.add(force_err or force_label, force_sql)
                pending_mutation_successes.append(
                    {
                        "seed": seed,
                        "new_seed": new_force_seed,
                        "rule_ids": [f"sqlite_force:{force_bucket}"],
                        "record_index": len(records),
                        "source_kind": "sqlite_force",
                        "probe_name": force_name,
                        "probe_bucket": force_bucket,
                    }
                )
                err_hint = (
                    f" | err={(force_err or '')[:180].replace(chr(10), ' ')}"
                    if force_label != "SAFE" and force_err
                    else ""
                )
                logger.info(
                    f"SQLite FORCE case result [{seed.seed_id}]: {force_label} | "
                    f"name={force_name} | bucket={force_bucket} | "
                    f"pending_for_attribution={len(pending_mutation_successes)}"
                    f"{err_hint}"
                )
                records.append(
                    IterationRecord(
                        len(records),
                        "sqlite_force",
                        force_branch_prev,
                        0.0,
                        force_label,
                        f"sqlite_force:{force_bucket}",
                        seed.seed_id,
                        partition_kind=force_name,
                        sql_path=force_path,
                    )
                )
                logger.info(
                    f"SQLite FORCE cached coverage [{seed.seed_id}]: "
                    f"lines={force_line_prev}->{force_line_curr} "
                    f"({force_line_curr - force_line_prev:+d}) | "
                    f"functions={force_func_prev}->{force_func_curr} "
                    f"({force_func_curr - force_func_prev:+d}) | "
                    f"branches={force_branch_prev}->{force_branch_prev} (+0 cached; "
                    "authoritative delta is computed at checkpoint)"
                )

                if check_attempts >= stagnation_check_interval:
                    round_idx += 1
                    coverage_tracker.collect_round(f"round_{round_idx}")
                    signal_name, current_signal_hits = coverage_tracker.guidance_metric()
                    branch_curr = coverage_tracker.branch_hits()
                    window_growth = max(0, current_signal_hits - prev_check_signal_hits)
                    logger.info(
                        f"Mutation coverage checkpoint [round_{round_idx} after sqlite_force]: "
                        f"+{signal_name}={window_growth} | total_{signal_name}={current_signal_hits} | "
                        f"safe={check_safe_count} | attempts={check_attempts} | "
                        f"infra_failures={check_infra_failures} | active_seeds={len(active_seeds)} | "
                        f"pending_for_attribution={len(pending_mutation_successes)} | "
                        f"force_bucket={force_bucket}"
                    )
                    _credit_pending_successes(
                        window_growth,
                        branch_curr,
                        signal_name,
                        current_signal_hits,
                    )
                    if check_attempts > 0 and check_infra_failures == check_attempts:
                        stop_reason = "mutation_db_unreachable"
                        logger.info(
                            f"Round {round_idx}: all {check_attempts} attempt(s) failed due to "
                            "database connectivity -> aborting mutation"
                        )
                        break
                    if (
                        window_growth < min_coverage_growth
                        and mut_counter >= min_attempts_before_stagnation
                    ):
                        stagnation += 1
                        logger.info(
                            f"Round {round_idx}: {signal_name} growth {window_growth} "
                            f"< {min_coverage_growth} after FORCE execution "
                            f"({stagnation}/{stagnation_limit})"
                        )
                    else:
                        stagnation = 0
                        logger.info(
                            f"Round {round_idx}: {signal_name} growth {window_growth} "
                            "after FORCE execution; continuing mutation scheduler"
                        )
                    prev_check_signal_hits = current_signal_hits
                    window_growth = 0
                    check_attempts = 0
                    check_safe_count = 0
                    check_infra_failures = 0
                    if stagnation >= stagnation_limit:
                        logger.info(
                            f"Stopping mutation: coverage growth below {min_coverage_growth} for "
                            f"{stagnation_limit} check window(s)"
                        )
                        break
            if (
                dbms == "sqlite"
                and sqlite_probe_enabled
                and sqlite_probe_separate_execution
            ):
                probe_name, probe_bucket, probe_sql = _sqlite_subsystem_probe_sql(
                    mut_counter, rule_ids
                )
                probe_path = os.path.join(
                    mutated_dir,
                    f"probe_{mut_counter:05d}_{seed.seed_id}_{probe_bucket}.fuzz",
                )
                with open(probe_path, "w", encoding="utf-8") as f:
                    f.write(probe_sql)

                probe_branch_prev = coverage_tracker.branch_hits()
                probe_line_prev = int(coverage_tracker.last_overall.get("lines_hit", 0))
                probe_func_prev = int(coverage_tracker.last_overall.get("functions_hit", 0))
                logger.info(
                    f"SQLite subsystem probe execute [{seed.seed_id}]: "
                    f"name={probe_name} | bucket={probe_bucket} | "
                    f"rule_context={rule_ids} | path={os.path.basename(probe_path)} | "
                    f"chars={len(probe_sql)} | preview={probe_sql[:180].replace(chr(10), ' ')}"
                )
                probe_res, probe_err = target.validate_sql(probe_path)
                probe_label = _result_label(probe_res)
                coverage_tracker.record_query()
                check_attempts += 1
                probe_line_curr = int(
                    coverage_tracker.last_overall.get("lines_hit", probe_line_prev)
                )
                probe_func_curr = int(
                    coverage_tracker.last_overall.get("functions_hit", probe_func_prev)
                )
                if probe_label == "SAFE":
                    mutated_paths.append(probe_path)
                    check_safe_count += 1
                    probe_seed = MutationSeed(
                        seed_id=f"{seed.seed_id}_probe{mut_counter:05d}",
                        sql=probe_sql,
                        source_path=probe_path,
                        last_safe_sql=probe_sql,
                        generation=seed.generation + 1,
                        avg_gain=seed.avg_gain,
                    )
                    push_seed(probe_seed)
                    pending_mutation_successes.append(
                        {
                            "seed": seed,
                            "new_seed": probe_seed,
                            "rule_ids": [f"sqlite_probe:{probe_bucket}"],
                            "record_index": len(records),
                            "source_kind": "sqlite_probe",
                            "probe_name": probe_name,
                            "probe_bucket": probe_bucket,
                        }
                    )
                    logger.info(
                        f"SQLite subsystem probe result [{seed.seed_id}]: SAFE | "
                        f"name={probe_name} | bucket={probe_bucket} | "
                        f"pending_safe={len(pending_mutation_successes)}"
                    )
                else:
                    if is_infrastructure_error(probe_err or probe_label):
                        check_infra_failures += 1
                    errors.add(probe_err or probe_label, probe_sql)
                    err_hint = (
                        f" | err={(probe_err or '')[:160].replace(chr(10), ' ')}"
                        if probe_err
                        else ""
                    )
                    logger.info(
                        f"SQLite subsystem probe result [{seed.seed_id}]: {probe_label} | "
                        f"name={probe_name} | bucket={probe_bucket}{err_hint}"
                    )
                records.append(
                    IterationRecord(
                        len(records),
                        "sqlite_probe",
                        probe_branch_prev,
                        0.0,
                        probe_label,
                        f"sqlite_probe:{probe_bucket}",
                        seed.seed_id,
                        partition_kind=probe_name,
                        sql_path=probe_path,
                    )
                )
                logger.info(
                    f"SQLite subsystem probe cached coverage [{seed.seed_id}]: "
                    f"lines={probe_line_prev}->{probe_line_curr} "
                    f"({probe_line_curr - probe_line_prev:+d}) | "
                    f"functions={probe_func_prev}->{probe_func_curr} "
                    f"({probe_func_curr - probe_func_prev:+d}) | "
                    f"branches={probe_branch_prev}->{probe_branch_prev} (+0 cached; "
                    "authoritative delta is computed at checkpoint)"
                )

                if check_attempts >= stagnation_check_interval:
                    round_idx += 1
                    coverage_tracker.collect_round(f"round_{round_idx}")
                    signal_name, current_signal_hits = coverage_tracker.guidance_metric()
                    branch_curr = coverage_tracker.branch_hits()
                    window_growth = max(0, current_signal_hits - prev_check_signal_hits)
                    logger.info(
                        f"Mutation coverage checkpoint [round_{round_idx} after sqlite_probe]: "
                        f"+{signal_name}={window_growth} | total_{signal_name}={current_signal_hits} | "
                        f"safe={check_safe_count} | attempts={check_attempts} | "
                        f"infra_failures={check_infra_failures} | active_seeds={len(active_seeds)} | "
                        f"pending_safe={len(pending_mutation_successes)}"
                    )
                    _credit_pending_successes(
                        window_growth,
                        branch_curr,
                        signal_name,
                        current_signal_hits,
                    )
                    if check_attempts > 0 and check_infra_failures == check_attempts:
                        stop_reason = "mutation_db_unreachable"
                        logger.info(
                            f"Round {round_idx}: all {check_attempts} attempt(s) failed due to "
                            "database connectivity -> aborting mutation"
                        )
                        break
                    if (
                        window_growth < min_coverage_growth
                        and mut_counter >= min_attempts_before_stagnation
                    ):
                        stagnation += 1
                        logger.info(
                            f"Round {round_idx}: {signal_name} growth {window_growth} "
                            f"< {min_coverage_growth} after probe execution "
                            f"({stagnation}/{stagnation_limit})"
                        )
                    else:
                        stagnation = 0
                        logger.info(
                            f"Round {round_idx}: {signal_name} growth {window_growth}; "
                            "continuing mutation scheduler"
                        )
                    prev_check_signal_hits = current_signal_hits
                    window_growth = 0
                    check_attempts = 0
                    check_safe_count = 0
                    check_infra_failures = 0
                    if stagnation >= stagnation_limit:
                        logger.info(
                            f"Stopping mutation: coverage growth below {min_coverage_growth} for "
                            f"{stagnation_limit} check window(s)"
                        )
                        break
            texts = llm.generate(
                mut_prompt, batch_size=1, temperature=mut_temp, max_length=mut_tokens
            )
            mut_sql = _strip_markdown_sql_fence(texts[0]) if texts else ""
            probe_sql = ""
            probe_mode = -1
            mutation_recovery_reason = ""
            mutation_prevalidation_error = ""
            selected_rule_id = rule_id
            selected_rule_ids = list(rule_ids)
            recovery_rule_ids: List[str] = []
            if (
                dbms == "postgresql"
                and bool(self.guided.get("postgresql_mutation_recovery", True))
                and _postgresql_output_is_degenerate(mut_sql)
            ):
                rule_text = " ".join(
                    f"{rule_pool.get_rule(rid).get('name', '')} "
                    f"{rule_pool.get_rule(rid).get('description', '')}"
                    for rid in rule_ids
                    if rid in rule_pool.rules_by_id
                )
                route_selection = GuidedSelection(
                    functional_region="mutation_recovery",
                    functional_name=rule_text,
                    document_chapter="mutation_rules",
                    syntactic_subregion=rule_id,
                    syntax_path_example=rule_text,
                    reference_sql="",
                    composite_features=[],
                    partition_kind="specific",
                )
                if (
                    postgresql_mutation_recovery_count
                    < postgresql_mutation_recovery_max_cases
                ):
                    recovery_seed = _postgresql_recovery_seed(
                        route_selection,
                        mut_counter,
                    )
                    mut_sql = recovery_seed[3]
                    recovery_rule_ids = list(recovery_seed[2])
                    mutation_recovery_reason = "degenerate_llm_output"
                    postgresql_mutation_recovery_count += 1
                    logger.info(
                        f"PostgreSQL mutation recovery [{seed.seed_id}]: "
                        f"seed={recovery_seed[0]} | "
                        f"recovery={postgresql_mutation_recovery_count}/"
                        f"{postgresql_mutation_recovery_max_cases}"
                    )
                else:
                    mutation_recovery_reason = "recovery_budget_exhausted"
                    mutation_prevalidation_error = (
                        "PostgreSQL invalid SQL: degenerate mutation output and "
                        "recovery budget exhausted"
                    )
            if dbms == "duckdb" and bool(self.guided.get("duckdb_mutation_recovery", True)):
                duckdb_mutation_recovery_reason = _duckdb_sql_needs_recovery(mut_sql)
                if duckdb_mutation_recovery_reason:
                    fallback_sql = seed.last_safe_sql.strip() or seed.sql.strip()
                    if _duckdb_sql_needs_recovery(fallback_sql):
                        recovery_seed = _duckdb_recovery_seed(None, mut_counter)
                        fallback_sql = recovery_seed[3]
                        recovery_rule_ids = list(recovery_seed[2])
                    if fallback_sql:
                        mut_sql = fallback_sql
                        mutation_recovery_reason = duckdb_mutation_recovery_reason
                        logger.info(
                            f"DuckDB mutation recovery [{seed.seed_id}]: "
                            f"reason={duckdb_mutation_recovery_reason} | "
                            "fallback=last_safe_seed"
                        )
                    else:
                        mutation_recovery_reason = "recovery_budget_exhausted"
                        mutation_prevalidation_error = (
                            f"DuckDB invalid SQL: {duckdb_mutation_recovery_reason} "
                            "and no safe fallback seed"
                        )
            if dbms == "sqlite" and sqlite_probe_enabled and sqlite_probe_append_to_llm:
                probe_mode = mut_counter % 16
                probe_sql = _sqlite_coverage_probe_sql(mut_counter, rule_ids)
                mut_sql = (mut_sql.rstrip() + "\n" + probe_sql).strip() + "\n"
            logger.info(
                f"Mutation candidate [{seed.seed_id}]: "
                f"chars={len(mut_sql)} | has_sql={bool(mut_sql.strip())} | "
                f"source={'postgresql_recovery' if mutation_recovery_reason == 'degenerate_llm_output' else 'llm'} | "
                f"recovery_reason={mutation_recovery_reason or 'none'} | "
                f"probe_mode={probe_mode} | probe_chars={len(probe_sql)} | "
                f"preview={mut_sql[:180].replace(chr(10), ' ')}"
            )
            mut_path = os.path.join(
                mutated_dir, f"mut_{mut_counter:05d}_{seed.seed_id}_{rule_id}.fuzz"
            )
            mut_counter += 1
            with open(mut_path, "w", encoding="utf-8") as f:
                f.write(mut_sql)

            branch_prev = coverage_tracker.branch_hits()
            line_prev = int(coverage_tracker.last_overall.get("lines_hit", 0))
            func_prev = int(coverage_tracker.last_overall.get("functions_hit", 0))
            if mutation_prevalidation_error:
                label = "INVALID"
                err = mutation_prevalidation_error
            else:
                res, err = target.validate_sql(mut_path)
                label = _result_label(res)
                if label != "INVALID":
                    coverage_tracker.record_query()
            check_attempts += 1
            branch_curr = branch_prev
            line_curr = line_prev
            func_curr = func_prev
            delta = 0.0
            pending_success: Optional[Dict[str, Any]] = None

            if label == "SAFE":
                if not mutation_recovery_reason:
                    for rid in rule_ids:
                        rule_stats.setdefault(rid, RuleStats(rule_id=rid)).update(
                            is_safe=True, coverage_gain=delta
                        )
                seed.avg_gain = (1.0 - ema_alpha) * seed.avg_gain + ema_alpha * delta
                seed.last_safe_sql = mut_sql
                mutated_paths.append(mut_path)
                check_safe_count += 1

                new_seed = MutationSeed(
                    seed_id=f"{seed.seed_id}_m{mut_counter:05d}",
                    sql=mut_sql,
                    source_path=mut_path,
                    last_safe_sql=mut_sql,
                    generation=seed.generation + 1,
                    avg_gain=seed.avg_gain,
                )
                push_seed(new_seed)
                if seed.avg_gain > 0:
                    push_seed(seed)
                pending_success = {
                    "seed": seed,
                    "new_seed": new_seed,
                    "rule_ids": (
                        list(rule_ids) if not mutation_recovery_reason else []
                    ),
                    "source_kind": (
                        "llm_mutation"
                        if not mutation_recovery_reason
                        else "postgresql_recovery"
                    ),
                }
                logger.info(
                    f"  [{seed.seed_id}] "
                    f"{'rule ' + rule_id if not mutation_recovery_reason else 'PostgreSQL recovery seed'} SAFE | "
                    f"+coverage=pending | seed_gain={seed.avg_gain:.2f}"
                    + (
                        f" | rule_score={_combo_rule_score(rule_ids):.2f}"
                        if not mutation_recovery_reason
                        else f" | selected_rules={selected_rule_ids}"
                    )
                )
            else:
                if not mutation_recovery_reason:
                    for rid in rule_ids:
                        rule_stats.setdefault(rid, RuleStats(rule_id=rid)).update(
                            is_safe=False
                        )
                        rule_stats[rid].penalize_for_error(err or label)
                if is_infrastructure_error(err or label):
                    check_infra_failures += 1
                errors.add(err or label, mut_sql)

                if label == "ERROR" and seed.last_safe_sql.strip():
                    rollback_path = os.path.join(
                        mutated_dir,
                        f"mut_{mut_counter:05d}_{seed.seed_id}_rollback.fuzz",
                    )
                    mut_counter += 1
                    with open(rollback_path, "w", encoding="utf-8") as f:
                        f.write(seed.last_safe_sql)
                    if rollback_path not in mutated_paths:
                        mutated_paths.append(rollback_path)
                    logger.info(
                        f"  [{seed.seed_id}] CRASH on rule {rule_id} -> saved previous safe SQL"
                    )

                push_seed(seed)
                err_hint = f" | err={(err or '')[:120].replace(chr(10), ' ')}" if err else ""
                logger.info(
                    f"  [{seed.seed_id}] "
                    f"{'rule ' + rule_id if not mutation_recovery_reason else 'PostgreSQL recovery seed'} "
                    f"failed ({label})"
                    + (
                        f" | rule_score={_combo_rule_score(rule_ids):.2f}"
                        if not mutation_recovery_reason
                        else f" | selected_rules={selected_rule_ids}"
                    )
                    + err_hint
                )

            line_curr = int(coverage_tracker.last_overall.get("lines_hit", line_prev))
            func_curr = int(coverage_tracker.last_overall.get("functions_hit", func_prev))
            logger.info(
                f"Coverage delta cached [{seed.seed_id}]: "
                f"lines={line_prev}->{line_curr} ({line_curr - line_prev:+d}) | "
                f"functions={func_prev}->{func_curr} ({func_curr - func_prev:+d}) | "
                f"branches={branch_prev}->{branch_curr} ({branch_curr - branch_prev:+d}) | "
                "actual mutation gain is assigned at the next checkpoint"
            )
            if diag_paths is not None:
                _append_jsonl(
                    diag_paths["mutation"],
                    {
                        "event": "mutation_case",
                        "dbms": dbms,
                        "attempt": mut_counter,
                        "seed_id": seed.seed_id,
                        "path": mut_path,
                        "result": label,
                        "error": (err or "")[:500],
                        "rule_id": (
                            rule_id
                            if not mutation_recovery_reason
                            else "postgresql_recovery"
                        ),
                        "rule_ids": (
                            rule_ids
                            if not mutation_recovery_reason
                            else recovery_rule_ids
                        ),
                        "selected_rule_id": selected_rule_id,
                        "selected_rule_ids": selected_rule_ids,
                        "recovery_reason": mutation_recovery_reason,
                        "queue_size": len(active_seeds),
                        "pending_safe": len(pending_mutation_successes)
                        + (1 if pending_success is not None else 0),
                        "chars": len(mut_sql),
                        "preview": _sql_preview(mut_sql),
                        "line_before": line_prev,
                        "line_after": line_curr,
                        "function_before": func_prev,
                        "function_after": func_curr,
                        "branch_before": branch_prev,
                        "branch_after": branch_curr,
                        "coverage_reading": "cached",
                    },
                )

            record = IterationRecord(
                mut_counter,
                "mutate",
                branch_curr,
                delta,
                label,
                (
                    rule_id
                    if not mutation_recovery_reason
                    else "postgresql_recovery"
                ),
                seed.seed_id,
                sql_path=mut_path,
            )
            records.append(record)
            if pending_success is not None:
                pending_success["record_index"] = len(records) - 1
                pending_mutation_successes.append(pending_success)
            logger.info(
                f"Mutation result [{seed.seed_id}]: label={label} | "
                f"attempt={mut_counter} | pending_safe={len(pending_mutation_successes)} | "
                f"branch_before={branch_prev} | branch_after={branch_curr} | "
                f"line_before={line_prev} | line_after={line_curr} | "
                f"func_before={func_prev} | func_after={func_curr} | "
                "coverage=checkpoint_pending"
            )

            if check_attempts < stagnation_check_interval:
                continue

            round_idx += 1
            coverage_tracker.collect_round(f"round_{round_idx}")
            signal_name, current_signal_hits = coverage_tracker.guidance_metric()
            branch_curr = coverage_tracker.branch_hits()
            window_growth = max(0, current_signal_hits - prev_check_signal_hits)
            logger.info(
                f"Mutation coverage checkpoint [round_{round_idx}]: "
                f"+{signal_name}={window_growth} | total_{signal_name}={current_signal_hits} | "
                f"safe={check_safe_count} | attempts={check_attempts} | infra_failures={check_infra_failures} | "
                f"active_seeds={len(active_seeds)} | pending_safe={len(pending_mutation_successes)}"
            )
            if diag_paths is not None:
                _append_jsonl(
                    diag_paths["mutation"],
                    {
                        "event": "mutation_checkpoint",
                        "dbms": dbms,
                        "round": round_idx,
                        "coverage_signal": signal_name,
                        "signal_delta": window_growth,
                        "signal_after": current_signal_hits,
                        "safe": check_safe_count,
                        "attempts": check_attempts,
                        "infra_failures": check_infra_failures,
                        "active_seeds": len(active_seeds),
                        "pending_safe": len(pending_mutation_successes),
                        "coverage": _coverage_diag_snapshot(coverage_tracker),
                    },
                )
            _credit_pending_successes(
                window_growth,
                branch_curr,
                signal_name,
                current_signal_hits,
            )
            curr_signal_hits = current_signal_hits
            growth = window_growth

            if check_attempts > 0 and check_infra_failures == check_attempts:
                stop_reason = "mutation_db_unreachable"
                logger.info(
                    f"Round {round_idx}: all {check_attempts} attempt(s) failed due to "
                    "database connectivity (Connection refused, etc.) -> aborting mutation"
                )
                break

            if growth < min_coverage_growth and mut_counter >= min_attempts_before_stagnation:
                stagnation += 1
                logger.info(
                    f"Round {round_idx}: {signal_name} growth {growth} < {min_coverage_growth} "
                    f"({check_safe_count} SAFE in {check_attempts} attempts) "
                    f"({stagnation}/{stagnation_limit})"
                )
            elif growth < min_coverage_growth:
                stagnation = 0
                logger.info(
                    f"Round {round_idx}: {signal_name} growth {growth} < {min_coverage_growth}, "
                    f"but mutation continues until at least "
                    f"{min_attempts_before_stagnation} attempt(s) "
                    f"({mut_counter}/{min_attempts_before_stagnation})"
                )
            else:
                stagnation = 0
                logger.info(
                    f"Round {round_idx}: {signal_name} grew by {growth} "
                    f"({prev_check_signal_hits}->{curr_signal_hits}, "
                    f"{check_safe_count} SAFE in {check_attempts} attempts)"
                )
            logger.info(
                f"Round {round_idx} summary: stop_reason={stop_reason} | "
                f"stagnation={stagnation}/{stagnation_limit} | "
                f"queue_size={len(active_seeds)} | record_count={len(records)}"
            )
            prev_check_signal_hits = curr_signal_hits
            window_growth = 0
            check_attempts = 0
            check_safe_count = 0
            check_infra_failures = 0

            if stagnation >= stagnation_limit:
                logger.info(
                    f"Stopping mutation: coverage growth below {min_coverage_growth} for "
                    f"{stagnation_limit} check window(s)"
                )
                break

        if pending_mutation_successes and stop_reason != "mutation_db_unreachable":
            round_idx += 1
            coverage_tracker.collect_round(f"round_{round_idx}_tail")
            signal_name, tail_signal_hits = coverage_tracker.guidance_metric()
            tail_branches = coverage_tracker.branch_hits()
            tail_growth = max(0, tail_signal_hits - prev_check_signal_hits)
            logger.info(
                f"Mutation tail checkpoint [round_{round_idx}]: "
                f"+{signal_name}={tail_growth} | total_{signal_name}={tail_signal_hits} | "
                f"pending_safe={len(pending_mutation_successes)} | "
                f"tail_branches={tail_branches}"
            )
            if diag_paths is not None:
                _append_jsonl(
                    diag_paths["mutation"],
                    {
                        "event": "mutation_tail_checkpoint",
                        "dbms": dbms,
                        "round": round_idx,
                        "coverage_signal": signal_name,
                        "signal_delta": tail_growth,
                        "signal_after": tail_signal_hits,
                        "pending_safe": len(pending_mutation_successes),
                        "tail_branches": tail_branches,
                        "coverage": _coverage_diag_snapshot(coverage_tracker),
                    },
                )
            _credit_pending_successes(
                tail_growth,
                tail_branches,
                signal_name,
                tail_signal_hits,
            )

        if stop_reason == "mutation_db_unreachable":
            pass
        elif stagnation >= stagnation_limit:
            stop_reason = "mutation_coverage_saturation"
        elif not active_seeds:
            stop_reason = "mutation_rules_exhausted"

        if diag_paths is not None:
            _append_jsonl(
                diag_paths["timeline"],
                {
                    "event": "mutation_phase_summary",
                    "dbms": dbms,
                    "mutated": len(mutated_paths),
                    "rounds": round_idx,
                    "stop_reason": stop_reason,
                    "mutation_log": diag_paths["mutation"],
                },
            )

        return round_idx, mutated_paths, stop_reason, records

    @staticmethod
    def _write_manifest(folder: str, paths: List[str], phase: str) -> None:
        manifest = {
            "phase": phase,
            "count": len(paths),
            "files": [os.path.basename(p) for p in paths],
        }
        with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

    def _write_summary(
        self, run_dir: str, summary: GuidedRunSummary, target: Any, dbms: str
    ) -> None:
        cov = summary.coverage.get("overall") if summary.coverage else _snapshot_coverage(target, dbms)
        searched_cases = {
            "run_dir": summary.run_dir,
            "records": summary.records,
        }
        with open(os.path.join(run_dir, "searched_cases.json"), "w", encoding="utf-8") as f:
            json.dump(searched_cases, f, indent=2, ensure_ascii=False)
        with open(os.path.join(run_dir, "guided_summary.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "ablation_mode": self.guided.get("ablation_mode", ""),
                    "elapsed_sec": summary.elapsed_sec,
                    "stop_reason": summary.stop_reason,
                    "generation_iterations": summary.generation_iterations,
                    "mutation_rounds": summary.mutation_rounds,
                    "initial_sql_count": summary.initial_sql_count,
                    "initial_safe_count": summary.initial_safe_count,
                    "mutated_sql_count": summary.mutated_sql_count,
                    "final_branches": summary.final_branches,
                    "coverage": summary.coverage,
                    "coverage_snapshot": cov,
                    "records": summary.records,
                },
                f,
                indent=2,
                ensure_ascii=False,
            )

