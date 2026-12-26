# PostgreSQL Official Feature Rules

Source set: PostgreSQL official documentation (`current`, which currently points to PostgreSQL 18 docs and also links to PostgreSQL 19 development docs).

Inference note: your server reports `PostgreSQL 19devel`, so the features below are chosen from the official current documentation as a conservative subset that should also remain valid on your build.

Official URLs:

- MERGE: https://www.postgresql.org/docs/current/sql-merge.html
- WITH RECURSIVE / SEARCH / CYCLE: https://www.postgresql.org/docs/current/queries-with.html
- XML functions (`xpath_exists`, `XMLTABLE`): https://www.postgresql.org/docs/current/functions-xml.html
- Range and multirange types: https://www.postgresql.org/docs/current/rangetypes.html
- SELECT (`TABLESAMPLE`, window frame grammar): https://www.postgresql.org/docs/current/sql-select.html
- COPY: https://www.postgresql.org/docs/current/sql-copy.html
- Indexes and index-only scans: https://www.postgresql.org/docs/current/indexes.html
- Generated columns: https://www.postgresql.org/docs/current/ddl-generated-columns.html
- JSON functions and SQL/JSON path: https://www.postgresql.org/docs/current/functions-json.html
- Aggregate functions (`WITHIN GROUP`, ordered-set aggregates): https://www.postgresql.org/docs/current/functions-aggregate.html

## MERGE

PostgreSQL supports `MERGE` with `WHEN MATCHED`, `WHEN NOT MATCHED`, and `WHEN NOT MATCHED BY SOURCE` branches. This is a strong DML target because it routes execution through update/insert/delete logic in one statement.

```sql
MERGE INTO t1 AS dst
USING t2 AS src
ON dst.id = src.id
WHEN MATCHED THEN
  UPDATE SET name = src.name
WHEN NOT MATCHED THEN
  INSERT (id, name) VALUES (src.id, src.name);
```

```sql
MERGE INTO inventory AS i
USING incoming AS s
ON i.sku = s.sku
WHEN MATCHED AND s.qty = 0 THEN
  DELETE
WHEN MATCHED THEN
  UPDATE SET qty = i.qty + s.qty
WHEN NOT MATCHED THEN
  INSERT (sku, qty) VALUES (s.sku, s.qty);
```

## Recursive SEARCH Ordering

Official recursive-query syntax supports `SEARCH DEPTH FIRST` and `SEARCH BREADTH FIRST`, which add an ordering column to the recursive result.

```sql
WITH RECURSIVE search_tree(id, link, data) AS (
  SELECT t.id, t.link, t.data
  FROM tree t
  UNION ALL
  SELECT t.id, t.link, t.data
  FROM tree t, search_tree st
  WHERE t.id = st.link
) SEARCH DEPTH FIRST BY id SET ordercol
SELECT * FROM search_tree
ORDER BY ordercol;
```

```sql
WITH RECURSIVE search_tree(id, link, data) AS (
  SELECT t.id, t.link, t.data
  FROM tree t
  UNION ALL
  SELECT t.id, t.link, t.data
  FROM tree t, search_tree st
  WHERE t.id = st.link
) SEARCH BREADTH FIRST BY id SET ordercol
SELECT * FROM search_tree
ORDER BY ordercol;
```

## Recursive CYCLE Detection

Official recursive-query syntax also supports `CYCLE`, which annotates recursive walks when a repeated key is detected.

```sql
WITH RECURSIVE search_graph(id, link, data, depth) AS (
  SELECT g.id, g.link, g.data, 1
  FROM graph g
  UNION ALL
  SELECT g.id, g.link, g.data, sg.depth + 1
  FROM graph g, search_graph sg
  WHERE g.id = sg.link
) CYCLE id SET is_cycle USING path
SELECT * FROM search_graph;
```

## XMLTABLE And XPath Predicates

PostgreSQL supports `xpath_exists()` and `XMLTABLE(...)` for XML-aware predicates and row expansion.

```sql
SELECT xpath_exists(
  '/my:a/text()',
  '<my:a xmlns:my="http://example.com">test</my:a>',
  ARRAY[ARRAY['my', 'http://example.com']]
);
```

```sql
SELECT xt.*
FROM XMLTABLE(
  '/rows/row'
  PASSING XMLPARSE(DOCUMENT '<rows><row id="1"><name>a</name></row><row id="2"><name>b</name></row></rows>')
  COLUMNS
    id int PATH '@id',
    name text PATH 'name'
) AS xt;
```

## Multirange Construction

Official range documentation includes constructors for ranges and multiranges. These are good targets because they hit range normalization, containment, and overlap logic.

```sql
SELECT int4multirange(int4range(1, 5), int4range(8, 12));
SELECT nummultirange(numrange(1.5, 3.0), numrange(10.0, 12.5));
```

```sql
SELECT *
FROM t1
WHERE int4multirange(int4range(1, 5), int4range(8, 12)) @> 3;
```

## TABLESAMPLE

Official `SELECT` grammar supports `TABLESAMPLE ... REPEATABLE`, which can drive scan and sampling branches.

```sql
SELECT * FROM t1 TABLESAMPLE SYSTEM (25) REPEATABLE (7);
SELECT * FROM t1 TABLESAMPLE BERNOULLI (10) REPEATABLE (42);
```

## GROUPS / EXCLUDE Window Frames

Official `SELECT` grammar allows `GROUPS` frames and `EXCLUDE CURRENT ROW / GROUP / TIES`. These are useful for deeper window executor coverage than plain `ROWS` or `RANGE`.

```sql
SELECT id,
       sum(score) OVER (
         ORDER BY id
         GROUPS BETWEEN 1 PRECEDING AND CURRENT ROW
         EXCLUDE CURRENT ROW
       )
FROM t1;
```

```sql
SELECT id,
       avg(amount) OVER (
         PARTITION BY grp
         ORDER BY ts
         RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
         EXCLUDE TIES
       )
FROM t1;
```

## Identity Columns

PostgreSQL officially supports `GENERATED ALWAYS AS IDENTITY` and `GENERATED BY DEFAULT AS IDENTITY`. These hit metadata and sequence-backed DDL paths differently from `SERIAL`.

```sql
CREATE TABLE t_identity(
  id INTEGER GENERATED ALWAYS AS IDENTITY,
  name TEXT
);
```

```sql
ALTER TABLE t1
ADD COLUMN audit_id BIGINT GENERATED BY DEFAULT AS IDENTITY;
```

## COPY Query Output

Official `COPY` syntax can serialize query output without reading external files. Prefer `COPY (SELECT ...) TO STDOUT` in this project so mutation remains self-contained.

```sql
COPY (
  SELECT id, name
  FROM t1
  ORDER BY id
) TO STDOUT WITH (FORMAT CSV, HEADER);
```

## Expression / Partial / Covering Indexes

Indexes are useful mutation targets because they affect planner choices without requiring large data sets.

```sql
CREATE INDEX idx_t1_lower_name
ON t1 (lower(name))
WHERE active;
```

```sql
CREATE INDEX idx_t1_grp_score_include
ON t1 (grp, score DESC)
INCLUDE (name, payload);
```

## Partitioned Tables

Official partitioning syntax can exercise tuple routing and partition pruning.

```sql
CREATE TABLE p_t(
  id int,
  created_at date,
  amount int
) PARTITION BY RANGE (created_at);

CREATE TABLE p_t_2024
PARTITION OF p_t
FOR VALUES FROM ('2024-01-01') TO ('2025-01-01');

SELECT *
FROM p_t
WHERE created_at >= DATE '2024-02-01'
  AND created_at < DATE '2024-03-01';
```

## SQL/JSON Path

JSON path predicates and recordset expansion are strong targets for expression evaluation and function scan coverage.

```sql
SELECT jsonb_path_exists(payload, '$.items[*] ? (@.qty > 2)')
FROM t1;
```

```sql
SELECT x.id, x.qty
FROM t1
CROSS JOIN LATERAL jsonb_to_recordset(payload->'items') AS x(id int, qty int);
```

## Ordered-Set Aggregates

Ordered-set and hypothetical-set aggregates add paths beyond regular `COUNT/SUM/AVG`.

```sql
SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY amount)
FROM t1;
```

```sql
SELECT rank(42) WITHIN GROUP (ORDER BY score)
FROM t1;
```
