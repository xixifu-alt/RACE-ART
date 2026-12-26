# DuckDB Official Feature Rules

Source set: DuckDB official stable documentation.

Official URLs:

- MERGE INTO: https://duckdb.org/docs/stable/sql/statements/merge_into.html
- CREATE MACRO: https://duckdb.org/docs/stable/sql/statements/create_macro.html
- SELECT syntax (`QUALIFY`, `SAMPLE`, `GROUPING SETS`): https://duckdb.org/docs/stable/sql/query_syntax/select.html
- PIVOT / UNPIVOT: https://duckdb.org/docs/stable/sql/statements/pivot.html
- FROM-first syntax: https://duckdb.org/docs/stable/sql/query_syntax/from.html
- Data types (`LIST`, `STRUCT`, `MAP`, `ENUM`): https://duckdb.org/docs/stable/sql/data_types/overview.html
- Functions (`list_*`, `struct_*`, `map_*`, regex, date/time): https://duckdb.org/docs/stable/sql/functions/overview.html
- COPY statement: https://duckdb.org/docs/stable/sql/statements/copy.html
- ATTACH / DETACH: https://duckdb.org/docs/stable/sql/statements/attach.html
- EXPORT / IMPORT DATABASE: https://duckdb.org/docs/stable/sql/statements/export.html
- PREPARE / EXECUTE: https://duckdb.org/docs/stable/sql/statements/prepare.html
- PRAGMA statements: https://duckdb.org/docs/stable/configuration/pragmas.html
- Constraints: https://duckdb.org/docs/stable/sql/constraints.html
- Utility statements (`DESCRIBE`, `SUMMARIZE`, `EXPLAIN`): https://duckdb.org/docs/stable/sql/statements/overview.html

## MERGE INTO

`MERGE INTO` combines matched and unmatched branches and is a good DML target because it routes through update, delete, and insert logic.

```sql
MERGE INTO t1 AS dst
USING t2 AS src
ON dst.id = src.id
WHEN MATCHED THEN
  UPDATE SET amount = src.amount
WHEN NOT MATCHED THEN
  INSERT (id, amount) VALUES (src.id, src.amount);
```

## GROUPING SETS / CUBE / ROLLUP

Advanced grouping syntax exercises aggregate planning beyond ordinary `GROUP BY`.

```sql
SELECT grp, category, count(*)
FROM t1
GROUP BY GROUPING SETS ((grp), (category), (grp, category));
```

```sql
SELECT grp, category, sum(amount)
FROM t1
GROUP BY CUBE (grp, category);
```

## Sampling

DuckDB supports sampling clauses that can reach alternate scan paths.

```sql
SELECT *
FROM t1 USING SAMPLE 25%;
```

```sql
SELECT *
FROM t1 TABLESAMPLE BERNOULLI (10 PERCENT) REPEATABLE (42);
```

## QUALIFY And Named Windows

`QUALIFY` filters after window evaluation and is useful for analytic query coverage.

```sql
SELECT id,
       grp,
       amount,
       row_number() OVER w AS rn
FROM t1
WINDOW w AS (PARTITION BY grp ORDER BY amount DESC)
QUALIFY rn <= 3;
```

## PIVOT / UNPIVOT

Reshaping queries exercise binder and execution paths that plain projections do not.

```sql
SELECT *
FROM (
  SELECT grp, category, amount
  FROM t1
)
PIVOT(sum(amount) FOR category IN ('a', 'b', 'c'));
```

```sql
SELECT *
FROM (
  SELECT id, amount, score
  FROM t1
)
UNPIVOT(value FOR metric IN (amount, score));
```

## LIST / STRUCT / MAP

Nested types are high-value DuckDB targets. Prefer built-in constructors and functions.

```sql
SELECT list_transform([1, 2, 3], lambda x: x + 10);
```

```sql
SELECT struct_extract(STRUCT_PACK(a := id, b := name), 'a')
FROM t1;
```

```sql
SELECT *
FROM unnest(map_entries(MAP(['x', 'y'], [10, 20])));
```

## Friendly SQL

DuckDB's FROM-first syntax and star expansion are useful parser and binder targets.

```sql
FROM t1
SELECT id, grp, amount
WHERE amount > 0
ORDER BY ALL;
```

```sql
SELECT * EXCLUDE (payload)
       REPLACE (amount * 2 AS amount)
FROM t1;
```

## Macros And ENUM Types

Macros and enum types add catalog and binder diversity.

```sql
CREATE MACRO plus_one(x) AS (x + 1);
SELECT id, plus_one(score)
FROM t1
WHERE plus_one(score) > 10;
```

```sql
CREATE TYPE mood AS ENUM ('sad', 'ok', 'happy');
CREATE TABLE t_enum(id INTEGER, m mood);
```

## COPY And CSV Scan Paths

COPY and CSV readers exercise file scan, serialization, type inference, and replacement scan paths.

### COPY Table To CSV

```sql
CREATE TABLE copy_src(id INTEGER, grp VARCHAR, amount DOUBLE);
INSERT INTO copy_src VALUES (1, 'a', 10.5), (2, 'b', 20.0);
COPY copy_src TO '/tmp/duckdb_copy_src.csv' (HEADER, DELIMITER ',');
```

### Read CSV Auto

```sql
SELECT grp, count(*), sum(amount)
FROM read_csv_auto('/tmp/duckdb_copy_src.csv', HEADER=true)
GROUP BY grp;
```

### COPY Query Output

```sql
COPY (
  SELECT grp, sum(amount) AS total_amount
  FROM copy_src
  GROUP BY grp
) TO '/tmp/duckdb_copy_query.csv' (HEADER);
```

## Prepared Statements And Parameters

Prepared statements exercise binder parameter replacement and execution reuse.

### PREPARE And EXECUTE

```sql
PREPARE stmt AS
  SELECT id, amount
  FROM t1
  WHERE amount > $1
  ORDER BY amount DESC;
EXECUTE stmt(10);
DEALLOCATE stmt;
```

### Prepared Statement With CASE

```sql
PREPARE bucket_stmt AS
  SELECT id,
         CASE WHEN amount >= $1 THEN 'large' ELSE 'small' END AS bucket
  FROM t1
  ORDER BY id;
EXECUTE bucket_stmt(20);
```

## Transactions And Constraints

Transactions and constraints exercise catalog updates, check validation, default values, and write paths.

### Transactional DML

```sql
BEGIN TRANSACTION;
INSERT INTO t1 VALUES (10, 'x', 42.0);
UPDATE t1 SET amount = amount + 1 WHERE id = 10;
COMMIT;
```

### CHECK And DEFAULT

```sql
CREATE TABLE constrained_items(
  id INTEGER NOT NULL,
  amount DOUBLE DEFAULT 0,
  CHECK (amount >= 0)
);
INSERT INTO constrained_items(id, amount) VALUES (1, 10.0);
```

### Rollback Path

```sql
BEGIN TRANSACTION;
INSERT INTO constrained_items(id, amount) VALUES (2, 20.0);
ROLLBACK;
SELECT count(*) FROM constrained_items;
```

## ATTACH DETACH And Multi Database Catalog

ATTACH and DETACH exercise catalog resolution and cross-database name binding.

### ATTACH In Memory Database

```sql
ATTACH ':memory:' AS auxdb;
CREATE TABLE auxdb.aux_items(id INTEGER, name VARCHAR);
INSERT INTO auxdb.aux_items VALUES (1, 'attached');
SELECT * FROM auxdb.aux_items;
DETACH auxdb;
```

### Cross Database Query

```sql
ATTACH ':memory:' AS auxdb2;
CREATE TABLE auxdb2.metrics(id INTEGER, value DOUBLE);
INSERT INTO auxdb2.metrics VALUES (1, 0.5), (2, 0.7);
SELECT avg(value) FROM auxdb2.metrics;
DETACH auxdb2;
```

## EXPORT And IMPORT Database

Export and import statements reach serialization and catalog restoration paths.

### EXPORT DATABASE

```sql
CREATE TABLE export_items(id INTEGER, name VARCHAR);
INSERT INTO export_items VALUES (1, 'a'), (2, 'b');
EXPORT DATABASE '/tmp/duckdb_export_dir' (FORMAT PARQUET);
```

### IMPORT DATABASE

```sql
IMPORT DATABASE '/tmp/duckdb_export_dir';
SELECT count(*) FROM export_items;
```

## PRAGMA And Configuration

PRAGMA statements exercise optimizer, metadata, storage, and configuration code paths.

### PRAGMA Table Info

```sql
PRAGMA table_info('t1');
```

### PRAGMA Storage Info

```sql
PRAGMA storage_info('t1');
```

### PRAGMA Version And Database Size

```sql
PRAGMA version;
PRAGMA database_size;
```

## Utility Statements And Catalog Introspection

Utility statements are lightweight but reach planner, binder, and catalog inspection paths.

### DESCRIBE Query

```sql
DESCRIBE SELECT id, amount, amount * 2 AS doubled
FROM t1;
```

### SUMMARIZE Query

```sql
SUMMARIZE SELECT id, amount
FROM t1;
```

### EXPLAIN Query

```sql
EXPLAIN SELECT grp, count(*)
FROM t1
GROUP BY grp;
```

### Information Schema

```sql
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_name LIKE 't%';
```

## Date Time And Interval Functions

Date/time expressions exercise scalar function dispatch and temporal casts.

### Date Trunc And Extract

```sql
SELECT date_trunc('month', ts) AS month_bucket,
       extract(year FROM ts) AS event_year,
       count(*)
FROM t1
GROUP BY month_bucket, event_year;
```

### Interval Arithmetic

```sql
SELECT id, ts, ts + INTERVAL 3 DAY AS shifted_ts
FROM t1
WHERE ts BETWEEN TIMESTAMP '2024-01-01' AND TIMESTAMP '2024-12-31';
```

## Text Regex And Pattern Functions

Text and regex functions cover string operations, pattern matching, and scalar execution.

### Regex Extract

```sql
SELECT regexp_extract(name, '([a-z]+)-([0-9]+)', 1) AS prefix
FROM t1;
```

### Regex Match And LIKE

```sql
SELECT id, name
FROM t1
WHERE regexp_matches(name, 'a|e') OR name LIKE '%sql%';
```

## Set Operations And Correlated Subqueries

Set operations and correlated subqueries exercise distinct, hash, and nested execution paths.

### INTERSECT And EXCEPT

```sql
SELECT id, grp FROM t1
INTERSECT
SELECT id, grp FROM t2;
```

```sql
SELECT id, grp FROM t1
EXCEPT
SELECT id, grp FROM t2;
```

### Correlated EXISTS

```sql
SELECT t1.id, t1.grp
FROM t1
WHERE EXISTS (
  SELECT 1
  FROM t2
  WHERE t2.grp = t1.grp AND t2.amount >= t1.amount
);
```

## Relational API Friendly SQL

DuckDB's friendly SQL additions reach binder rewrites and projection expansion.

### COLUMNS Expression

```sql
SELECT COLUMNS('.*amount.*')
FROM t1;
```

### SELECT Star EXCLUDE REPLACE

```sql
SELECT * EXCLUDE(payload)
       REPLACE(amount * 2 AS amount)
FROM t1;
```

### FROM First Query

```sql
FROM t1
SELECT id, grp, amount
WHERE amount > 0
ORDER BY ALL;
```
