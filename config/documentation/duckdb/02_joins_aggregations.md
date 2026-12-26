# DuckDB Joins and Aggregations

This document is based on [DuckDB Official Documentation](https://duckdb.org/docs/stable/sql/introduction).

## Table Joins

Join data from multiple tables

### CROSS JOIN

Cartesian product, returns all combinations of rows from both tables

```sql
SELECT *
FROM weather, cities
WHERE weather.city = cities.name;
```

Equivalent to:

```sql
SELECT *
FROM weather
CROSS JOIN cities
WHERE weather.city = cities.name;
```

### INNER JOIN

Returns matching rows from both tables

```sql
SELECT *
FROM weather
INNER JOIN cities ON weather.city = cities.name;
```

### Explicit Column Names Query

Avoid column name conflicts, explicitly specify columns

```sql
SELECT weather.city, weather.temp_lo, weather.temp_hi,
       weather.prcp, weather.date, cities.lon, cities.lat
FROM weather
INNER JOIN cities ON weather.city = cities.name;
```

### Table Aliases

Simplify long table names

```sql
SELECT w.city, w.temp_lo, w.temp_hi, c.lat, c.lon
FROM weather AS w
INNER JOIN cities AS c ON w.city = c.name;
```

Or more concise:

```sql
SELECT w.city, w.temp_lo, w.temp_hi, c.lat, c.lon
FROM weather w
JOIN cities c ON w.city = c.name;
```

### LEFT OUTER JOIN

Returns all rows from left table, fills NULL when no match in right table

```sql
SELECT *
FROM weather
LEFT OUTER JOIN cities ON weather.city = cities.name;
```

Result example:

| city          | temp_lo | temp_hi | prcp | date       | name          | lat       | lon    |
|---------------|---------|---------|------|------------|---------------|-----------|--------|
| San Francisco | 46      | 50      | 0.25 | 1994-11-27 | San Francisco | -194.000  | 53.000 |
| San Francisco | 43      | 57      | 0.0  | 1994-11-29 | San Francisco | -194.000  | 53.000 |
| Hayward       | 37      | 54      | NULL | 1994-11-29 | NULL          | NULL      | NULL   |

### RIGHT OUTER JOIN

Returns all rows from right table, fills NULL when no match in left table

```sql
SELECT *
FROM weather
RIGHT OUTER JOIN cities ON weather.city = cities.name;
```

### FULL OUTER JOIN

Returns all rows from both tables, fills NULL when no match

```sql
SELECT *
FROM weather
FULL OUTER JOIN cities ON weather.city = cities.name;
```

### Multiple Table Joins

Join three or more tables

```sql
SELECT w.city, w.date, w.temp_hi, c.lat, c.lon, r.region
FROM weather w
JOIN cities c ON w.city = c.name
JOIN regions r ON c.region_id = r.id;
```

## Aggregate Functions

Perform calculations on multiple rows of data

### COUNT

```sql
SELECT COUNT(*) 
FROM weather;

SELECT COUNT(prcp) 
FROM weather;  -- Does not count NULL values

SELECT COUNT(DISTINCT city) 
FROM weather;
```

### SUM

```sql
SELECT SUM(prcp) 
FROM weather;
```

### AVG Average

```sql
SELECT AVG(temp_hi) 
FROM weather;
```

### MAX and MIN

```sql
SELECT MAX(temp_lo) 
FROM weather;

SELECT MIN(temp_lo) 
FROM weather;
```

### Aggregate Function Limitations

Aggregate functions cannot be used in WHERE clause

```sql
-- Error!
SELECT city 
FROM weather
WHERE temp_lo = MAX(temp_lo);
```

Binder Error: WHERE clause cannot contain aggregates!

### Using Subquery to Solve

```sql
-- Correct way
SELECT city 
FROM weather
WHERE temp_lo = (SELECT MAX(temp_lo) FROM weather);
```

## GROUP BY Grouping

Group and aggregate data

### Basic Grouping

```sql
SELECT city, MAX(temp_lo)
FROM weather
GROUP BY city;
```

Result:

| city          | max(temp_lo) |
|---------------|--------------|
| San Francisco | 46           |
| Hayward       | 37           |

### Multiple Column Grouping

```sql
SELECT city, date, AVG(temp_hi) as avg_high
FROM weather
GROUP BY city, date;
```

### Grouping with Multiple Aggregates

```sql
SELECT 
    city,
    COUNT(*) as record_count,
    AVG(temp_hi) as avg_high,
    AVG(temp_lo) as avg_low,
    MAX(prcp) as max_precipitation
FROM weather
GROUP BY city;
```

## HAVING Group Filtering

Filter results after grouping

### Basic HAVING

```sql
SELECT city, MAX(temp_lo)
FROM weather
GROUP BY city
HAVING MAX(temp_lo) < 40;
```

Result:

| city    | max(temp_lo) |
|---------|--------------|
| Hayward | 37           |

### WHERE vs HAVING

- **WHERE**: Filter before grouping, cannot use aggregate functions
- **HAVING**: Filter after grouping, can use aggregate functions

```sql
SELECT city, MAX(temp_lo)
FROM weather
WHERE city LIKE 'S%'           -- Filter cities first
GROUP BY city
HAVING MAX(temp_lo) < 40;      -- Then filter aggregate results
```

### Complex HAVING Conditions

```sql
SELECT 
    city,
    COUNT(*) as cnt,
    AVG(temp_hi) as avg_high
FROM weather
GROUP BY city
HAVING COUNT(*) >= 2 
   AND AVG(temp_hi) > 50;
```

## LIKE Pattern Matching

String pattern matching

### Wildcards

- `%` - Matches zero or more characters
- `_` - Matches a single character

### Basic LIKE

```sql
SELECT city 
FROM weather
WHERE city LIKE 'S%';           -- Starts with S

SELECT city 
FROM weather
WHERE city LIKE '%cisco';        -- Ends with cisco

SELECT city 
FROM weather
WHERE city LIKE '%ran%';         -- Contains ran
```

### ILIKE Case Insensitive

DuckDB specific, case-insensitive LIKE

```sql
SELECT city 
FROM weather
WHERE city ILIKE 's%';  -- Matches S or s at start
```

### NOT LIKE

```sql
SELECT city 
FROM weather
WHERE city NOT LIKE 'H%';
```

## Subqueries

Queries nested within other queries

### Subquery in WHERE

```sql
SELECT city, temp_lo
FROM weather
WHERE temp_lo = (
    SELECT MAX(temp_lo) FROM weather
);
```

### Subquery in FROM

```sql
SELECT avg_city.city, avg_city.avg_temp
FROM (
    SELECT city, AVG(temp_hi) as avg_temp
    FROM weather
    GROUP BY city
) AS avg_city
WHERE avg_city.avg_temp > 50;
```

### IN Subquery

```sql
SELECT * FROM cities
WHERE name IN (
    SELECT DISTINCT city FROM weather
);
```

### EXISTS Subquery

```sql
SELECT * FROM cities c
WHERE EXISTS (
    SELECT 1 FROM weather w
    WHERE w.city = c.name
);
```

### Correlated Subquery

Subquery references columns from outer query

```sql
SELECT c.name, c.lat, c.lon
FROM cities c
WHERE c.lat > (
    SELECT AVG(lat) FROM cities
);
```

## UNION Combine Results

Combine results from multiple SELECT statements

### UNION Remove Duplicates

```sql
SELECT city FROM weather
UNION
SELECT name AS city FROM cities;
```

### UNION ALL Keep Duplicates

```sql
SELECT city FROM weather
UNION ALL
SELECT name AS city FROM cities;
```

### Multiple UNION

```sql
SELECT city, 'weather' as source FROM weather
UNION
SELECT name as city, 'cities' as source FROM cities
UNION
SELECT location as city, 'stores' as source FROM stores;
```

## INTERSECT Intersection

Returns results common to both queries

```sql
SELECT city FROM weather
INTERSECT
SELECT name AS city FROM cities;
```

## EXCEPT Difference

Returns results from first query that are not in second query

```sql
SELECT city FROM weather
EXCEPT
SELECT name AS city FROM cities;
```
