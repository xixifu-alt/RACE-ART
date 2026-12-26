# PostgreSQL Advanced Queries

This document is based on [PostgreSQL Tutorial](https://www.runoob.com/postgresql/postgresql-tutorial.html).

## LIKE Pattern Matching

Use LIKE for fuzzy queries

### Wildcards

- `%` - Matches zero or more characters
- `_` - Matches a single character

### Basic LIKE

```sql
SELECT * FROM users WHERE username LIKE 'A%';  -- Starts with A
SELECT * FROM users WHERE username LIKE '%son';  -- Ends with son
SELECT * FROM users WHERE username LIKE '%bob%';  -- Contains bob
SELECT * FROM users WHERE username LIKE '_a%';  -- Second character is a
```

### ILIKE Case Insensitive

```sql
SELECT * FROM users WHERE username ILIKE 'alice';
```

### NOT LIKE

```sql
SELECT * FROM users WHERE username NOT LIKE 'A%';
```

### SIMILAR TO

```sql
SELECT * FROM users WHERE username SIMILAR TO '(A|B)%';
```

## GROUP BY Grouping

Group and aggregate data

### Basic Grouping

```sql
SELECT age, COUNT(*) as count
FROM users
GROUP BY age;
```

### Multiple Column Grouping

```sql
SELECT city, age, COUNT(*) as count
FROM users
GROUP BY city, age;
```

### Grouping with Aggregation

```sql
SELECT 
    city,
    COUNT(*) as user_count,
    AVG(age) as avg_age,
    MAX(age) as max_age,
    MIN(age) as min_age
FROM users
GROUP BY city;
```

### GROUPING SETS

```sql
SELECT city, age, COUNT(*)
FROM users
GROUP BY GROUPING SETS ((city), (age), ());
```

### ROLLUP Summary

```sql
SELECT city, age, COUNT(*)
FROM users
GROUP BY ROLLUP(city, age);
```

### CUBE Multi-dimensional Summary

```sql
SELECT city, age, COUNT(*)
FROM users
GROUP BY CUBE(city, age);
```

## HAVING Group Filtering

Filter grouped results

### Basic HAVING

```sql
SELECT age, COUNT(*) as count
FROM users
GROUP BY age
HAVING COUNT(*) > 5;
```

### Multiple Condition HAVING

```sql
SELECT city, AVG(age) as avg_age
FROM users
GROUP BY city
HAVING AVG(age) > 30 AND COUNT(*) >= 10;
```

## WITH CTE Common Table Expression

Create temporary named result sets

### Basic CTE

```sql
WITH high_earners AS (
    SELECT * FROM employees WHERE salary > 100000
)
SELECT * FROM high_earners;
```

### Multiple CTEs

```sql
WITH 
sales_summary AS (
    SELECT user_id, SUM(amount) as total
    FROM orders
    GROUP BY user_id
),
high_spenders AS (
    SELECT * FROM sales_summary WHERE total > 10000
)
SELECT u.username, hs.total
FROM users u
JOIN high_spenders hs ON u.id = hs.user_id;
```

### Recursive CTE

```sql
WITH RECURSIVE employee_hierarchy AS (
    SELECT id, name, manager_id, 1 as level
    FROM employees
    WHERE manager_id IS NULL
    
    UNION ALL
    
    SELECT e.id, e.name, e.manager_id, eh.level + 1
    FROM employees e
    JOIN employee_hierarchy eh ON e.manager_id = eh.id
)
SELECT * FROM employee_hierarchy;
```

## UNION Combine Results

Combine results from multiple SELECT statements

### UNION Remove Duplicates

```sql
SELECT username FROM users WHERE age < 25
UNION
SELECT username FROM admins WHERE age < 25;
```

### UNION ALL Keep Duplicates

```sql
SELECT username FROM users
UNION ALL
SELECT username FROM admins;
```

### INTERSECT Intersection

```sql
SELECT username FROM users
INTERSECT
SELECT username FROM admins;
```

### EXCEPT Difference

```sql
SELECT username FROM users
EXCEPT
SELECT username FROM admins;
```

## Subqueries

Queries nested within other queries

### WHERE Subquery

```sql
SELECT * FROM users
WHERE age > (SELECT AVG(age) FROM users);

SELECT * FROM orders
WHERE user_id IN (SELECT id FROM users WHERE city = 'Beijing');

SELECT * FROM users u
WHERE EXISTS (SELECT 1 FROM orders o WHERE o.user_id = u.id);
```

### FROM Subquery

```sql
SELECT city, avg_age
FROM (
    SELECT city, AVG(age) as avg_age
    FROM users
    GROUP BY city
) AS city_stats
WHERE avg_age > 30;
```

### SELECT Subquery

```sql
SELECT 
    u.username,
    (SELECT COUNT(*) FROM orders WHERE user_id = u.id) as order_count
FROM users u;
```

## JOIN Joins

Join data from multiple tables

### INNER JOIN

```sql
SELECT u.username, o.order_id, o.amount
FROM users u
INNER JOIN orders o ON u.id = o.user_id;
```

### LEFT JOIN

```sql
SELECT u.username, o.order_id
FROM users u
LEFT JOIN orders o ON u.id = o.user_id;
```

### RIGHT JOIN

```sql
SELECT u.username, o.order_id
FROM users u
RIGHT JOIN orders o ON u.id = o.user_id;
```

### FULL OUTER JOIN

```sql
SELECT u.username, o.order_id
FROM users u
FULL OUTER JOIN orders o ON u.id = o.user_id;
```

### CROSS JOIN

```sql
SELECT u.username, p.product_name
FROM users u
CROSS JOIN products p;
```

### NATURAL JOIN

```sql
SELECT * FROM users
NATURAL JOIN profiles;
```

## NULL Value Handling

Handle special cases of NULL values

### NULL Check

```sql
SELECT * FROM users WHERE email IS NULL;
SELECT * FROM users WHERE email IS NOT NULL;
```

### COALESCE Return First Non-NULL

```sql
SELECT username, COALESCE(email, phone, 'No Contact') as contact
FROM users;
```

### NULLIF

```sql
SELECT username, NULLIF(age, 0) as age FROM users;
```

### IS DISTINCT FROM

```sql
SELECT * FROM users WHERE email IS DISTINCT FROM NULL;
SELECT * FROM users WHERE status IS NOT DISTINCT FROM 'active';
```

## DISTINCT Remove Duplicates

Remove duplicate results

### Basic DISTINCT

```sql
SELECT DISTINCT city FROM users;
```

### DISTINCT ON

PostgreSQL specific, returns first row of each group

```sql
SELECT DISTINCT ON (city) username, city, age
FROM users
ORDER BY city, age DESC;
```

## Expressions

SQL expressions

### CASE Expression

```sql
SELECT 
    username,
    age,
    CASE
        WHEN age < 18 THEN 'Minor'
        WHEN age < 60 THEN 'Adult'
        ELSE 'Senior'
    END as age_group
FROM users;
```

### Arithmetic Expression

```sql
SELECT username, age, age * 365 as age_in_days
FROM users;
```

### String Expression

```sql
SELECT username || ' (' || email || ')' as user_info
FROM users;
```

## Aggregate Functions

Perform calculations on a set of values

### Basic Aggregation

```sql
SELECT COUNT(*) FROM users;
SELECT COUNT(email) FROM users;
SELECT COUNT(DISTINCT city) FROM users;
SELECT SUM(amount) FROM orders;
SELECT AVG(age) FROM users;
SELECT MAX(age), MIN(age) FROM users;
```

### STRING_AGG String Aggregation

```sql
SELECT city, STRING_AGG(username, ', ') as users
FROM users
GROUP BY city;

SELECT city, STRING_AGG(username, ', ' ORDER BY username) as users
FROM users
GROUP BY city;
```

### ARRAY_AGG Array Aggregation

```sql
SELECT city, ARRAY_AGG(username) as user_array
FROM users
GROUP BY city;
```

### JSON Aggregation

```sql
SELECT city, JSON_AGG(username) as users_json
FROM users
GROUP BY city;

SELECT city, JSONB_AGG(ROW_TO_JSON(u)) as users_jsonb
FROM users u
GROUP BY city;
```

## Aliases

Assign temporary names to tables or columns

### Column Alias

```sql
SELECT username AS name, email AS contact
FROM users;
```

### Table Alias

```sql
SELECT u.username, o.order_id
FROM users AS u
JOIN orders AS o ON u.id = o.user_id;
```
