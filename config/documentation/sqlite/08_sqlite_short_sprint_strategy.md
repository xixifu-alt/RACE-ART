# SQLite Short Sprint Coverage Strategy

This strategy keeps GuidedExploration's partition idea, but uses a short deterministic validation run before long fuzzing campaigns.

References:
- SQLite testing overview: https://sqlite.org/testing.html
- SQLite 3.44.2 release log: https://www3.sqlite.org/releaselog/3_44_2.html
- SQLancer paper: https://arxiv.org/abs/2006.02398
- Ratel coverage-guided DBMS fuzzing: https://arxiv.org/abs/2103.00804
- InsightQL fuzz blocker analysis: https://arxiv.org/abs/2510.04835
- FuzzySQL LLM-driven special-feature fuzzing: https://arxiv.org/abs/2602.19490

## Why Short Sprint Mode

During feasibility testing, repeated LLM mutations can spend many rounds in already-covered SQLite branches. Short sprint mode first runs four partitioned cases that deliberately target different SQLite subsystems. Each case is logged with before/after coverage and .gcda fingerprints.

The design follows four observations from the references above:

- SQLite's own testing stack combines SQL fuzzing, malformed database testing, boundary tests, and branch/MC/DC coverage checks; one generic SQL shape is not expected to exercise all important paths.
- SQLite 3.44.2 includes coverage-relevant features around ordered aggregate arguments, `string_agg`, `concat`/`concat_ws`, new `strftime` conversions, virtual-table integrity checks, planner changes for partial indexes and DISTINCT subqueries, and CLI fixes.
- Coverage-guided DBMS fuzzing work emphasizes precise coverage feedback, robust input generation, and root-cause analysis when growth stalls.
- Recent LLM-assisted fuzzing work points toward targeting under-tested special features and recording enough diagnostics to identify fuzz blockers quickly.

## Partitions

### planner_aggregate

Targets partial indexes, expression indexes, `EXPLAIN QUERY PLAN`, ordered aggregates, `string_agg`, `group_concat ORDER BY`, `concat_ws`, `strftime`, `ANALYZE`, and `PRAGMA optimize`.

### json_virtual

Targets JSON traversal, recursive CTEs, window functions, JSON ordered aggregation, optional FTS5, optional RTREE, and integrity checks. Optional module failures are kept in diagnostics because they explain unavailable feature paths.

### storage_txn

Targets STRICT tables, WITHOUT ROWID tables, generated columns, foreign keys, triggers, UPSERT, RETURNING, savepoints, WAL checkpointing, `VACUUM`, and schema PRAGMAs.

### shell_cli

Targets SQLite CLI behavior: output modes, `.eqp`, `.explain`, `.stats`, `.once`, `.import`, `.parameter`, `.schema`, `.fullschema`, `.limit`, `.dbconfig`, `.sha3sum`, `.backup`, `.save`, and `.open`.

## Diagnostics

Every generation case writes a JSONL event to `04_sqlite_diagnostics/sqlite_generation.jsonl`. Every short sprint case writes a JSONL event to `04_sqlite_diagnostics/sqlite_short_sprint.jsonl`. The summary file `04_sqlite_diagnostics/sqlite_partition_summary.json` groups coverage deltas by partition.

Each event records result label, selected partition, SQL path, coverage signal, line/function/branch deltas, and before/after `.gcda` fingerprints. If a case is SAFE but coverage stays unchanged, these fields distinguish SQL redundancy from coverage collection or runtime-mapping problems.
