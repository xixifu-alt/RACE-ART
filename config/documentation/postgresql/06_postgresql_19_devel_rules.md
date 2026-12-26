# PostgreSQL 19 Development Rules

These rules target the PostgreSQL `19devel` server used by this project.
They are separate from the PostgreSQL `current` (18) stable seed floor so
development-only syntax cannot reduce baseline executability.

Official sources:

- https://www.postgresql.org/docs/19/release-19.html
- https://www.postgresql.org/docs/19/sql-select.html
- https://www.postgresql.org/docs/19/sql-insert.html
- https://www.postgresql.org/docs/19/sql-update.html
- https://www.postgresql.org/docs/19/sql-delete.html
- https://www.postgresql.org/docs/19/sql-altertable.html
- https://www.postgresql.org/docs/19/functions-window.html

## GROUP BY ALL

### Preserve Duplicate Grouping Sets

```sql
SELECT grp, active, count(*)
FROM t1
GROUP BY ALL GROUPING SETS ((grp), (grp), (active));
```

## Window Null Treatment

### IGNORE NULLS

```sql
SELECT id,
       first_value(score) IGNORE NULLS
         OVER (PARTITION BY grp ORDER BY id)
FROM t1;
```

## ON CONFLICT DO SELECT

### Return Conflicting Row

```sql
INSERT INTO t1(id, name) VALUES (1, 'new')
ON CONFLICT (id) DO SELECT
RETURNING old.id, old.name;
```

## RETURNING Row Aliases

### OLD and NEW

```sql
UPDATE t1
SET score = score + 1
WHERE id = 1
RETURNING WITH (OLD AS o, NEW AS n) o.score, n.score;
```

## Temporal DML

### FOR PORTION OF

```sql
UPDATE t1
FOR PORTION OF valid_at
FROM DATE '2024-03-01' TO DATE '2024-06-01'
SET score = score + 1
WHERE id = 1;
```

## Partition Maintenance

### Split Partition

```sql
ALTER TABLE p_t
SPLIT PARTITION p_old AT (100)
INTO (PARTITION p_low, PARTITION p_high);
```

### Merge Partitions

```sql
ALTER TABLE p_t
MERGE PARTITIONS (p_low, p_high)
INTO PARTITION p_merged;
```
