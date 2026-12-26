# DuckDB Specific Features

This document is based on [DuckDB Official Documentation](https://duckdb.org/docs/stable/), covering DuckDB unique or enhanced features.

## JSON Support

DuckDB native JSON support

### Create JSON

```sql
SELECT to_json({
    'city': city,
    'temperature': {
        'high': temp_hi,
        'low': temp_lo
    },
    'date': date
}) as weather_json
FROM weather;
```

### Parse JSON

```sql
SELECT 
    json_extract('{"name": "John", "age": 30}', '$.name') as name,
    json_extract('{"name": "John", "age": 30}', '$.age') as age;
```

### JSON Path Query

```sql
WITH json_data AS (
    SELECT '{"city": "SF", "temps": [50, 55, 52]}' as data
)
SELECT 
    json_extract(data, '$.city') as city,
    json_extract(data, '$.temps[0]') as first_temp
FROM json_data;
```

### JSON Type

```sql
CREATE TABLE events (
    id INTEGER,
    data JSON
);

INSERT INTO events VALUES 
    (1, '{"type": "click", "count": 5}'),
    (2, '{"type": "view", "count": 10}');

SELECT 
    id,
    json_extract(data, '$.type') as event_type,
    json_extract(data, '$.count')::INTEGER as count
FROM events;
```

### JSON Array Operations

```sql
SELECT 
    json_array_length('[1, 2, 3, 4, 5]') as length,
    json_array_elements('[10, 20, 30]') as elements;
```

## ASOF JOIN Time Series Join

DuckDB specific, for time series data

### Basic ASOF JOIN

```sql
-- Find closest match that is not later than
SELECT *
FROM trades
ASOF JOIN quotes
ON trades.symbol = quotes.symbol
AND trades.trade_time >= quotes.quote_time;
```

### ASOF JOIN with USING

```sql
SELECT *
FROM trades
ASOF JOIN quotes
USING (symbol, timestamp);
```

### Forward Lookup

```sql
SELECT *
FROM trades
ASOF LEFT JOIN quotes
ON trades.symbol = quotes.symbol
AND trades.trade_time >= quotes.quote_time;
```


## Parallel Queries

DuckDB automatically parallelizes queries

### Set Thread Count

```sql
SET threads TO 4;

SELECT COUNT(*) FROM large_table;
```

### View Parallel Execution Plan

```sql
EXPLAIN SELECT COUNT(*) FROM large_table;
```




## Sequence Generation

Quickly generate test data

### RANGE Function

```sql
SELECT * FROM range(10);  -- 0 to 9

SELECT * FROM range(5, 15);  -- 5 to 14

SELECT * FROM range(0, 100, 10);  -- 0, 10, 20, ..., 90
```

### GENERATE_SERIES

```sql
SELECT * FROM generate_series(1, 10);

SELECT * FROM generate_series(
    DATE '2024-01-01',
    DATE '2024-01-31',
    INTERVAL '1 day'
);
```

## Column Statistics

Quick data overview

### SUMMARIZE

```sql
SUMMARIZE weather;
```

Returns statistics for each column:
- Column name
- Type
- Minimum value
- Maximum value
- Number of unique values
- Number of NULLs

### DESCRIBE

```sql
DESCRIBE weather;
```

Returns table structure information

## MACRO Macros

Custom reusable functions

### Create Scalar MACRO

```sql
CREATE MACRO celsius_to_fahrenheit(c) AS ((c * 9.0 / 5.0) + 32);

SELECT celsius_to_fahrenheit(temp_lo) as temp_lo_f
FROM weather;
```

### Create Table MACRO

```sql
CREATE MACRO high_temp_cities(threshold) AS TABLE
    SELECT city, AVG(temp_hi) as avg_high
    FROM weather
    GROUP BY city
    HAVING AVG(temp_hi) > threshold;

SELECT * FROM high_temp_cities(55);
```

### MACRO with Multiple Parameters

```sql
CREATE MACRO temp_range(min_temp, max_temp) AS TABLE
    SELECT *
    FROM weather
    WHERE temp_hi BETWEEN min_temp AND max_temp;

SELECT * FROM temp_range(40, 60);
```

## Bitwise Operations

DuckDB supports bit operations

### Bitwise Operators

```sql
SELECT 
    5 & 3 as bitwise_and,      -- 1
    5 | 3 as bitwise_or,       -- 7
    5 # 3 as bitwise_xor,      -- 6
    ~5 as bitwise_not,         -- -6
    5 << 1 as left_shift,      -- 10
    5 >> 1 as right_shift;     -- 2
```

### Bit Functions

```sql
SELECT 
    bit_count(15) as count_ones,  -- 4
    bit_position(8, 1) as position;
```

## ENUM Enumeration Type

Create restricted value sets

### Create ENUM

```sql
CREATE TYPE weather_condition AS ENUM (
    'sunny', 'cloudy', 'rainy', 'snowy'
);

CREATE TABLE weather_with_condition (
    city VARCHAR,
    condition weather_condition,
    temp INTEGER
);
```

### Use ENUM

```sql
INSERT INTO weather_with_condition VALUES
    ('San Francisco', 'sunny', 70),
    ('Seattle', 'rainy', 55);

SELECT * FROM weather_with_condition
WHERE condition = 'sunny';
```

## UNION Type

Multi-type value support

### Create UNION Column

```sql
CREATE TABLE mixed_data (
    id INTEGER,
    value UNION(num INTEGER, str VARCHAR, bool BOOLEAN)
);

INSERT INTO mixed_data VALUES
    (1, 42),
    (2, 'hello'),
    (3, true);
```

### Query UNION Type

```sql
SELECT 
    id,
    union_tag(value) as value_type,
    union_extract(value, 'num') as num_value,
    union_extract(value, 'str') as str_value
FROM mixed_data;
```

## Regular Expressions

Powerful pattern matching

### REGEXP_MATCHES

```sql
SELECT city
FROM weather
WHERE REGEXP_MATCHES(city, '^S.*');  -- Starts with S
```

### REGEXP_REPLACE

```sql
SELECT 
    city,
    REGEXP_REPLACE(city, '[aeiou]', '*', 'g') as masked
FROM weather;
```

### REGEXP_EXTRACT

```sql
SELECT 
    REGEXP_EXTRACT('Price: $99.99', '\$([0-9.]+)') as price;
```

### REGEXP_SPLIT_TO_ARRAY

```sql
SELECT 
    REGEXP_SPLIT_TO_ARRAY('one,two,three', ',') as parts;
```

## Column Name Wildcards

Flexible column selection

### SELECT * EXCLUDE

Exclude certain columns

```sql
SELECT * EXCLUDE (prcp, date)
FROM weather;
```

### SELECT * REPLACE

Replace column values

```sql
SELECT * REPLACE (temp_hi * 1.8 + 32 AS temp_hi)
FROM weather;
```

### COLUMNS Expression

Select columns matching pattern

```sql
SELECT COLUMNS('temp_.*')
FROM weather;

SELECT COLUMNS(c -> c LIKE 'temp%')
FROM weather;
```

## List Comprehension

Python-like list generation

```sql
SELECT [x * 2 FOR x IN [1, 2, 3, 4, 5]] as doubled;

SELECT [x FOR x IN [1, 2, 3, 4, 5] IF x > 2] as filtered;
```

## Lambda Expressions

Inline functions

```sql
SELECT 
    list_transform([1, 2, 3], x -> x * 2) as doubled,
    list_filter([1, 2, 3, 4, 5], x -> x > 2) as filtered,
    list_reduce([1, 2, 3, 4], (x, y) -> x + y) as sum;
```

## Named Parameters

Use named parameters in function calls

```sql
SELECT read_csv(
    filename := 'data.csv',
    delim := ',',
    header := true,
    auto_detect := true
);
```

