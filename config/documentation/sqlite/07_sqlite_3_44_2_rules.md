# SQLite 3.44.2 Official Release Rules

Source: SQLite official release log, `SQLite Release 3.44.2 On 2023-11-24`.
Official URL: https://www3.sqlite.org/releaselog/3_44_2.html

This project currently tests `sqlite-amalgamation-3440200`, which corresponds to SQLite 3.44.x. The SQL generator and mutator should prefer features that are valid for SQLite 3.44.2 and avoid rules that are deprecated or unsupported in this version.

## Aggregate Ordering

Aggregate functions may include an `ORDER BY` clause after the last parameter. This is especially useful for order-sensitive aggregates.

```sql
SELECT group_concat(name ORDER BY created_at DESC) FROM t1;
SELECT string_agg(name, ',' ORDER BY id) FROM t1;
SELECT json_group_array(value ORDER BY value) FROM t1;
```

## String Functions

SQLite 3.44 adds PostgreSQL/MySQL-style concatenation helpers.

```sql
SELECT concat(first_name, ' ', last_name) FROM t1;
SELECT concat_ws('|', category, name, status) FROM t1;
```

`concat()` skips NULL arguments. `concat_ws()` uses the first argument as the separator and skips NULL values after the separator.

## string_agg Aggregate

`string_agg(X, Y)` is available as an alias compatible with PostgreSQL and SQL Server.

```sql
SELECT category, string_agg(name, ',') FROM t1 GROUP BY category;
SELECT category, string_agg(name, ',' ORDER BY name) FROM t1 GROUP BY category;
```

## strftime Conversion Letters

SQLite 3.44 adds these `strftime()` conversion letters: `%e`, `%F`, `%I`, `%k`, `%l`, `%p`, `%P`, `%R`, `%T`, `%u`.

```sql
SELECT strftime('%F %T', 'now');
SELECT strftime('%I:%M %p', 'now');
SELECT strftime('%u', 'now');
```

## CREATE TABLE Error Timing

Many `CREATE TABLE` errors are raised when the statement runs, instead of being deferred until the table is first used. Mutation rules can deliberately vary constraints and generated columns, but should expect invalid definitions to fail immediately.

```sql
CREATE TABLE t_bad(a INTEGER, b INTEGER GENERATED ALWAYS AS (missing_col + 1));
```

## PRAGMA integrity_check and Virtual Tables

`PRAGMA integrity_check` verifies built-in virtual-table consistency for FTS3, FTS4, FTS5, RTREE, and GEOPOLY when those extensions are available in the tested build.

```sql
CREATE VIRTUAL TABLE ft USING fts5(content);
INSERT INTO ft(content) VALUES ('alpha beta'), ('gamma');
PRAGMA integrity_check;
```

## Defensive Mode and Deprecated PRAGMA

`PRAGMA case_sensitive_like` is deprecated and should not be a preferred mutation rule. It can interact badly with schemas containing `LIKE` expressions and may cause `PRAGMA integrity_check` to report corruption-like results.

When `SQLITE_DBCONFIG_DEFENSIVE` is enabled, `PRAGMA writable_schema` cannot be turned on.

## Planner-Oriented Rules

SQLite 3.44 changes planner behavior around partial indexes and DISTINCT subqueries. Prefer rules that combine partial indexes, implied constants, DISTINCT subqueries, and covering-index-friendly predicates.

```sql
CREATE INDEX idx_t1_active_name ON t1(name) WHERE active = 1;
SELECT name FROM t1 WHERE active = 1 AND name LIKE 'A%';
SELECT * FROM (SELECT DISTINCT category FROM t1) AS d WHERE category IS NOT NULL;
```
