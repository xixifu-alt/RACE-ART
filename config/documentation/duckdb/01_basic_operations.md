# DuckDB Basic Operations

This document is based on [DuckDB Official Documentation](https://duckdb.org/docs/stable/sql/introduction).

## Create Table

Use CREATE TABLE statement to create a new table

### Basic Syntax

```sql
CREATE TABLE table_name (
    column_name data_type [constraints],
    ...
);
```

### Example

```sql
CREATE TABLE weather (
    city VARCHAR,
    temp_lo INTEGER,
    temp_hi INTEGER,
    prcp REAL,
    date DATE
);
```

### Table with Constraints

```sql
CREATE TABLE cities (
    name VARCHAR PRIMARY KEY,
    lat DECIMAL,
    lon DECIMAL
);
```

## Insert Data

Use INSERT statement to insert data into a table

### Single Row Insert

```sql
INSERT INTO weather 
VALUES ('San Francisco', 46, 50, 0.25, '1994-11-27');
```

### Multiple Row Insert

```sql
INSERT INTO weather VALUES
    ('San Francisco', 46, 50, 0.25, '1994-11-27'),
    ('San Francisco', 43, 57, 0.0, '1994-11-29'),
    ('Hayward', 37, 54, NULL, '1994-11-29');
```

### Insert with Specified Columns

```sql
INSERT INTO weather (city, temp_lo, temp_hi, date)
VALUES ('Berkeley', 45, 53, '1994-11-28');
```

## Query Data

Use SELECT statement to query data

### Query All Columns

```sql
SELECT * FROM weather;
```

### Query Specified Columns

```sql
SELECT city, temp_lo, temp_hi, prcp, date 
FROM weather;
```

### Expression Query

```sql
SELECT city, (temp_hi + temp_lo) / 2 AS temp_avg, date 
FROM weather;
```

## WHERE Condition Filtering

Use WHERE clause to filter query results

### Simple Condition

```sql
SELECT * FROM weather
WHERE city = 'San Francisco';
```

### Numeric Comparison

```sql
SELECT * FROM weather
WHERE prcp > 0.0;
```

### Date Condition

```sql
SELECT * FROM weather
WHERE date > '1994-11-27';
```

### Compound Condition

```sql
SELECT * FROM weather
WHERE city = 'San Francisco'
  AND temp_lo >= 40;
```

### NULL Value Handling

```sql
SELECT * FROM weather
WHERE prcp IS NULL;

SELECT * FROM weather
WHERE prcp IS NOT NULL;
```

## ORDER BY Sorting

Sort query results

### Single Column Sort

```sql
SELECT * FROM weather
ORDER BY city;
```

### Multiple Column Sort

```sql
SELECT * FROM weather
ORDER BY city, temp_lo DESC;
```

### Ascending and Descending

```sql
SELECT * FROM weather
ORDER BY date ASC, temp_hi DESC;
```

## LIMIT Restrict Results

Limit the number of returned rows

### Basic LIMIT

```sql
SELECT * FROM weather
LIMIT 5;
```

### LIMIT with OFFSET

```sql
SELECT * FROM weather
ORDER BY date
LIMIT 10 OFFSET 5;
```

## Update Data

Use UPDATE statement to modify existing data

### Basic UPDATE

```sql
UPDATE weather
SET temp_hi = temp_hi - 2, temp_lo = temp_lo - 2
WHERE date > '1994-11-28';
```

### UPDATE with Condition

```sql
UPDATE weather
SET prcp = 0.0
WHERE prcp IS NULL;
```

## Delete Data

Use DELETE statement to delete data

### Conditional Delete

```sql
DELETE FROM weather
WHERE city = 'Hayward';
```

### Delete All Data

```sql
DELETE FROM weather;
```

**Warning**: Without WHERE clause, all records will be deleted!

## DISTINCT Remove Duplicates

Remove duplicate results

### Basic DISTINCT

```sql
SELECT DISTINCT city 
FROM weather;
```

### Multiple Column DISTINCT

```sql
SELECT DISTINCT city, temp_hi 
FROM weather;
```

## Arithmetic Operations

DuckDB supports standard arithmetic operations

### Basic Operators

- `+` Addition
- `-` Subtraction
- `*` Multiplication
- `/` Division
- `%` Modulo

### Example

```sql
SELECT 
    city,
    temp_hi,
    temp_lo,
    (temp_hi + temp_lo) / 2 AS avg_temp,
    temp_hi - temp_lo AS temp_range
FROM weather;
```

## Comparison Operators

For comparisons in WHERE and HAVING clauses

### Operator List

- `=` Equal
- `!=` or `<>` Not equal
- `<` Less than
- `>` Greater than
- `<=` Less than or equal
- `>=` Greater than or equal

### Example

```sql
SELECT * FROM weather
WHERE temp_lo >= 40 
  AND temp_hi <= 60;
```

## Logical Operators

Combine multiple conditions

### AND Operator

```sql
SELECT * FROM weather
WHERE city = 'San Francisco' AND prcp > 0;
```

### OR Operator

```sql
SELECT * FROM weather
WHERE city = 'San Francisco' OR city = 'Berkeley';
```

### NOT Operator

```sql
SELECT * FROM weather
WHERE NOT (prcp IS NULL);
```

## BETWEEN Range Query

Check if value is within range

### Numeric Range

```sql
SELECT * FROM weather
WHERE temp_lo BETWEEN 40 AND 50;
```

### Date Range

```sql
SELECT * FROM weather
WHERE date BETWEEN '1994-11-27' AND '1994-11-30';
```

## IN Set Query

Check if value is in a set

### Basic IN

```sql
SELECT * FROM weather
WHERE city IN ('San Francisco', 'Berkeley', 'Oakland');
```

### NOT IN

```sql
SELECT * FROM weather
WHERE city NOT IN ('Hayward');
```
