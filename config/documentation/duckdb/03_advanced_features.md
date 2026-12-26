# DuckDB Advanced Features

This document is based on [DuckDB Official Documentation](https://duckdb.org/docs/stable/sql/introduction).

## WINDOW Window Functions

Window functions perform calculations on a set of related rows

### ROW_NUMBER Row Number

```sql
SELECT 
    city,
    date,
    temp_hi,
    ROW_NUMBER() OVER (PARTITION BY city ORDER BY date) as row_num
FROM weather;
```

### RANK Ranking

```sql
SELECT 
    city,
    temp_hi,
    RANK() OVER (ORDER BY temp_hi DESC) as rank
FROM weather;
```

### DENSE_RANK Dense Ranking

```sql
SELECT 
    city,
    temp_hi,
    DENSE_RANK() OVER (ORDER BY temp_hi DESC) as dense_rank
FROM weather;
```

### LAG and LEAD

Access data from previous or next row

```sql
SELECT 
    city,
    date,
    temp_hi,
    LAG(temp_hi, 1) OVER (PARTITION BY city ORDER BY date) as prev_temp,
    LEAD(temp_hi, 1) OVER (PARTITION BY city ORDER BY date) as next_temp
FROM weather;
```

### Window Aggregation

```sql
SELECT 
    city,
    date,
    temp_hi,
    AVG(temp_hi) OVER (PARTITION BY city) as city_avg,
    SUM(prcp) OVER (PARTITION BY city ORDER BY date) as running_total
FROM weather;
```

### NTILE Bucketing

```sql
SELECT 
    city,
    temp_hi,
    NTILE(4) OVER (ORDER BY temp_hi) as quartile
FROM weather;
```

## WITH Common Table Expression (CTE)

Create temporary named result sets

### Basic CTE

```sql
WITH high_temp_cities AS (
    SELECT city, AVG(temp_hi) as avg_high
    FROM weather
    GROUP BY city
    HAVING AVG(temp_hi) > 50
)
SELECT * FROM high_temp_cities;
```

### Multiple CTEs

```sql
WITH 
weather_summary AS (
    SELECT city, AVG(temp_hi) as avg_high, COUNT(*) as cnt
    FROM weather
    GROUP BY city
),
city_info AS (
    SELECT name, lat, lon
    FROM cities
)
SELECT 
    ws.city,
    ws.avg_high,
    ws.cnt,
    ci.lat,
    ci.lon
FROM weather_summary ws
JOIN city_info ci ON ws.city = ci.name;
```

### Recursive CTE

```sql
WITH RECURSIVE t(n) AS (
    SELECT 1
    UNION ALL
    SELECT n + 1 FROM t WHERE n < 10
)
SELECT * FROM t;
```

## CASE Expression

Conditional logic

### Simple CASE

```sql
SELECT 
    city,
    temp_hi,
    CASE 
        WHEN temp_hi < 40 THEN 'Cold'
        WHEN temp_hi < 60 THEN 'Moderate'
        ELSE 'Hot'
    END as temperature_category
FROM weather;
```

### Searched CASE

```sql
SELECT 
    city,
    CASE city
        WHEN 'San Francisco' THEN 'SF'
        WHEN 'Los Angeles' THEN 'LA'
        ELSE city
    END as city_abbr
FROM weather;
```

### CASE in Aggregation

```sql
SELECT 
    city,
    COUNT(CASE WHEN prcp > 0 THEN 1 END) as rainy_days,
    COUNT(CASE WHEN prcp = 0 THEN 1 END) as dry_days
FROM weather
GROUP BY city;
```

## COALESCE NULL Handling

Returns first non-NULL value

```sql
SELECT 
    city,
    COALESCE(prcp, 0.0) as precipitation
FROM weather;
```

### NULLIF

Returns NULL if two values are equal

```sql
SELECT 
    city,
    NULLIF(temp_hi, temp_lo) as temp_difference
FROM weather;
```

## CAST Type Conversion

Explicit type conversion

### Basic CAST

```sql
SELECT 
    CAST(temp_hi AS VARCHAR) as temp_str,
    CAST('100' AS INTEGER) as num
FROM weather;
```

### Using :: Syntax

DuckDB simplified syntax

```sql
SELECT 
    temp_hi::VARCHAR as temp_str,
    '100'::INTEGER as num
FROM weather;
```

## ARRAY Arrays

DuckDB native array support

### Create Array

```sql
SELECT [1, 2, 3, 4, 5] as numbers;

SELECT ['apple', 'banana', 'cherry'] as fruits;
```

### Array Functions

```sql
SELECT 
    array_length([1, 2, 3]) as len,
    [1, 2, 3][1] as first_element,  -- Index starts from 1
    array_contains([1, 2, 3], 2) as contains_two;
```

### UNNEST Expand Array

```sql
SELECT UNNEST([1, 2, 3, 4, 5]) as number;
```

## STRUCT Structures

Composite data types

### Create STRUCT

```sql
SELECT {
    'city': city,
    'high': temp_hi,
    'low': temp_lo
} as weather_info
FROM weather;
```

### Access STRUCT Fields

```sql
WITH data AS (
    SELECT {'name': 'Alice', 'age': 30} as person
)
SELECT person.name, person.age FROM data;
```

## LIST Lists

Dynamic length arrays

### Create LIST

```sql
SELECT 
    city,
    LIST(temp_hi) as all_highs
FROM weather
GROUP BY city;
```

### LIST Aggregation

```sql
SELECT 
    city,
    LIST(date ORDER BY date) as dates,
    ARRAY_AGG(temp_hi) as temperatures
FROM weather
GROUP BY city;
```

## MAP Maps

Key-value pair collections

### Create MAP

```sql
SELECT MAP(['key1', 'key2'], [100, 200]) as my_map;
```

### MAP Functions

```sql
SELECT 
    MAP(['a', 'b'], [1, 2])['a'] as value_a,
    map_keys(MAP(['a', 'b'], [1, 2])) as keys;
```

## STRING String Functions

### String Concatenation

```sql
SELECT 
    city || ', CA' as full_location,
    CONCAT(city, ' - ', CAST(date AS VARCHAR)) as description
FROM weather;
```

### Case Conversion

```sql
SELECT 
    UPPER(city) as city_upper,
    LOWER(city) as city_lower,
    INITCAP(city) as city_title
FROM weather;
```

### String Substring

```sql
SELECT 
    SUBSTRING(city, 1, 3) as city_prefix,
    LEFT(city, 3) as left_part,
    RIGHT(city, 3) as right_part
FROM weather;
```

### String Replacement

```sql
SELECT 
    REPLACE(city, 'San', 'Santa') as modified_city
FROM weather;
```

### String Splitting

```sql
SELECT 
    STRING_SPLIT(city, ' ') as city_parts,
    STRING_SPLIT_REGEX(city, '[aeiou]') as split_by_vowels
FROM weather;
```

## Date Time Functions

### Current Date Time

```sql
SELECT 
    CURRENT_DATE as today,
    CURRENT_TIME as now,
    CURRENT_TIMESTAMP as timestamp;
```

### Extract Date Parts

```sql
SELECT 
    date,
    EXTRACT(YEAR FROM date) as year,
    EXTRACT(MONTH FROM date) as month,
    EXTRACT(DAY FROM date) as day,
    DATE_PART('dow', date) as day_of_week
FROM weather;
```

### Date Arithmetic

```sql
SELECT 
    date,
    date + INTERVAL '1 day' as tomorrow,
    date + INTERVAL '1 month' as next_month,
    date - INTERVAL '1 week' as last_week
FROM weather;
```

### Date Difference

```sql
SELECT 
    date,
    CURRENT_DATE - date as days_ago,
    DATE_DIFF('day', date, CURRENT_DATE) as days_diff
FROM weather;
```

### Date Formatting

```sql
SELECT 
    date,
    STRFTIME(date, '%Y-%m-%d') as formatted,
    TO_CHAR(date, 'YYYY-MM-DD') as formatted2
FROM weather;
```

## Math Functions

### Basic Math

```sql
SELECT 
    ABS(-5) as absolute,
    CEIL(3.2) as ceiling,
    FLOOR(3.8) as floor,
    ROUND(3.14159, 2) as rounded,
    TRUNC(3.8) as truncated;
```

### Trigonometric Functions

```sql
SELECT 
    SIN(0) as sine,
    COS(0) as cosine,
    TAN(0) as tangent,
    ASIN(0) as arcsine;
```

### Power and Logarithm

```sql
SELECT 
    POWER(2, 10) as power,
    SQRT(16) as square_root,
    LOG(100) as logarithm,
    EXP(1) as exponential;
```

### Random Numbers

```sql
SELECT 
    RANDOM() as random_float,
    FLOOR(RANDOM() * 100)::INTEGER as random_int;
```

## QUALIFY Window Filtering

DuckDB specific, filter window function results

### Basic QUALIFY

```sql
SELECT 
    city,
    date,
    temp_hi,
    ROW_NUMBER() OVER (PARTITION BY city ORDER BY temp_hi DESC) as rn
FROM weather
QUALIFY ROW_NUMBER() OVER (PARTITION BY city ORDER BY temp_hi DESC) <= 2;
```

### Complex QUALIFY

```sql
SELECT 
    city,
    temp_hi,
    RANK() OVER (ORDER BY temp_hi DESC) as rank
FROM weather
QUALIFY RANK() OVER (ORDER BY temp_hi DESC) <= 5;
```

## SAMPLE Sampling

Randomly sample data

### Sample by Percentage

```sql
SELECT * FROM weather
USING SAMPLE 50%;  -- 50% of data
```

### Sample by Row Count

```sql
SELECT * FROM weather
USING SAMPLE 10 ROWS;
```

### Bernoulli Sampling

```sql
SELECT * FROM weather
USING SAMPLE 20% (bernoulli);
```

### System Sampling

```sql
SELECT * FROM weather
USING SAMPLE 20% (system);
```

## PIVOT Rows to Columns

Convert row data to columns

```sql
PIVOT weather
ON city
USING SUM(prcp) as total_prcp;
```

### PIVOT with Aggregation

```sql
PIVOT (
    SELECT city, EXTRACT(MONTH FROM date) as month, prcp
    FROM weather
)
ON month
USING SUM(prcp)
GROUP BY city;
```

## UNPIVOT Columns to Rows

Convert column data to rows

```sql
UNPIVOT weather
ON temp_hi, temp_lo
INTO
    NAME temperature_type
    VALUE temperature_value;
```
