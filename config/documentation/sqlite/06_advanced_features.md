# SQLite Advanced Features

This document is based on [SQLite Tutorial](https://www.runoob.com/sqlite/sqlite-tutorial.html).

## ALTER TABLE Command

Modify existing table structure

### Rename Table

```sql
ALTER TABLE table_name RENAME TO new_table_name;
```

### Add Column

```sql
ALTER TABLE table_name ADD COLUMN column_def;
```

Note: SQLite's ALTER TABLE support is limited, does not support:
- DROP COLUMN
- ALTER COLUMN
- ADD CONSTRAINT

## TRUNCATE TABLE

SQLite does not directly support TRUNCATE, use DELETE instead

```sql
DELETE FROM table_name;
```

Or completely delete and recreate:

```sql
DROP TABLE table_name;
CREATE TABLE table_name(...);
```

## VACUUM

Clean database, reclaim space

```sql
VACUUM;
```

Clean specific database:

```sql
VACUUM database_name;
```

VACUUM effects:
- Reclaim space occupied by deleted data
- Reduce database file size
- Reorganize database structure
- Optimize query performance

## Date and Time Functions

### CURRENT_DATE

Return current date

```sql
SELECT date('now');
SELECT CURRENT_DATE;
```

### CURRENT_TIME

Return current time

```sql
SELECT time('now');
SELECT CURRENT_TIME;
```

### CURRENT_TIMESTAMP

Return current date and time

```sql
SELECT datetime('now');
SELECT CURRENT_TIMESTAMP;
```

### Date Calculation

```sql
-- Add/subtract days
SELECT date('now', '+1 day');
SELECT date('now', '-7 days');

-- Add/subtract months
SELECT date('now', '+1 month');
SELECT date('now', '-1 month');

-- Add/subtract years
SELECT date('now', '+1 year');
SELECT date('now', 'start of year');

-- Start/end of month
SELECT date('now', 'start of month');
SELECT date('now', 'start of month', '+1 month', '-1 day');
```

### Date Formatting

```sql
SELECT strftime('%Y-%m-%d', 'now');
SELECT strftime('%H:%M:%S', 'now');
SELECT strftime('%Y-%m-%d %H:%M:%S', 'now');
```

Format symbols:
- `%Y` - Four-digit year
- `%m` - Month (01-12)
- `%d` - Day (01-31)
- `%H` - Hour (00-23)
- `%M` - Minute (00-59)
- `%S` - Second (00-59)
- `%w` - Weekday (0-6, 0 is Sunday)

## Common Functions

### Aggregate Functions

```sql
-- Count
SELECT COUNT(*) FROM table_name;

-- Sum
SELECT SUM(column_name) FROM table_name;

-- Average
SELECT AVG(column_name) FROM table_name;

-- Maximum
SELECT MAX(column_name) FROM table_name;

-- Minimum
SELECT MIN(column_name) FROM table_name;
```

### String Functions

```sql
-- Convert to uppercase
SELECT upper('hello');

-- Convert to lowercase
SELECT lower('HELLO');

-- String length
SELECT length('hello');

-- Substring
SELECT substr('hello', 1, 3);

-- Replace string
SELECT replace('hello world', 'world', 'sqlite');

-- Trim spaces
SELECT trim('  hello  ');
SELECT ltrim('  hello');
SELECT rtrim('hello  ');
```

### Numeric Functions

```sql
-- Absolute value
SELECT abs(-15);

-- Random number
SELECT random();

-- Round
SELECT round(152.456, 2);

-- Ceiling
SELECT ceil(152.456);

-- Floor
SELECT floor(152.456);
```

### Type Conversion

```sql
SELECT CAST(column_name AS type_name);

-- Examples
SELECT CAST('123' AS INTEGER);
SELECT CAST(123.45 AS INTEGER);
SELECT CAST(123 AS TEXT);
```

## EXPLAIN

Analyze query execution plan

```sql
EXPLAIN SELECT * FROM table_name WHERE condition;
```

More detailed execution plan:

```sql
EXPLAIN QUERY PLAN SELECT * FROM table_name WHERE condition;
```


## SQL Injection Prevention

Use parameterized queries to prevent SQL injection

### Unsafe Way

```sql
-- Dangerous! Vulnerable to SQL injection attacks
query = "SELECT * FROM users WHERE name = '" + user_input + "'";
```

### Safe Way

```python
# Python example
cursor.execute("SELECT * FROM users WHERE name = ?", (user_input,))
```

```java
// Java example
PreparedStatement pstmt = conn.prepareStatement(
    "SELECT * FROM users WHERE name = ?"
);
pstmt.setString(1, userInput);
```
