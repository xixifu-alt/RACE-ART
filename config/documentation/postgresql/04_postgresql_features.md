# PostgreSQL Specific Features

This document is based on [PostgreSQL Tutorial](https://www.runoob.com/postgresql/postgresql-tutorial.html), covering PostgreSQL unique features.

## Array

PostgreSQL native array support

### Create Array

```sql
CREATE TABLE products (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100),
    tags TEXT[]
);
```

### Insert Array Data

```sql
INSERT INTO products (name, tags) VALUES
    ('Product A', ARRAY['tag1', 'tag2', 'tag3']),
    ('Product B', '{"tag2","tag4"}');
```

### Query Array

```sql
-- Access array elements (index starts from 1)
SELECT tags[1], tags[2] FROM products;

-- Array slice
SELECT tags[1:2] FROM products;

-- Find rows containing specific element
SELECT * FROM products WHERE 'tag1' = ANY(tags);
SELECT * FROM products WHERE tags @> ARRAY['tag1'];
```

### Array Functions

```sql
SELECT array_length(tags, 1) FROM products;
SELECT array_append(tags, 'new_tag') FROM products;
SELECT array_cat(tags, ARRAY['tag5', 'tag6']) FROM products;
SELECT unnest(tags) as tag FROM products;
```

## JSON and JSONB

PostgreSQL native JSON support

### Create JSON Column

```sql
CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    data JSON,
    metadata JSONB
);
```

### Insert JSON Data

```sql
INSERT INTO users (data, metadata) VALUES
    ('{"name": "Alice", "age": 25}', '{"city": "Beijing", "hobbies": ["reading", "coding"]}');
```

### Query JSON

```sql
-- Extract JSON fields
SELECT data->'name' as name FROM users;
SELECT data->>'name' as name_text FROM users;

-- Nested extraction
SELECT metadata->'hobbies'->0 FROM users;

-- JSON path
SELECT metadata#>'{hobbies,0}' FROM users;
SELECT metadata#>>'{hobbies,0}' as hobby_text FROM users;
```

### JSON Functions

```sql
SELECT jsonb_array_length(metadata->'hobbies') FROM users;
SELECT jsonb_typeof(data->'age') FROM users;
SELECT jsonb_object_keys(metadata) FROM users;
```

### JSON Index

```sql
CREATE INDEX idx_metadata ON users USING GIN (metadata);
```


## Full Text Search

PostgreSQL powerful full text search

### Create Text Search Vector

```sql
CREATE TABLE articles (
    id SERIAL PRIMARY KEY,
    title TEXT,
    content TEXT,
    tsv TSVECTOR
);

UPDATE articles SET tsv = 
    to_tsvector('english', title || ' ' || content);
```

### Full Text Search Query

```sql
SELECT * FROM articles
WHERE tsv @@ to_tsquery('english', 'postgresql & database');

SELECT * FROM articles
WHERE to_tsvector('english', content) @@ plainto_tsquery('database');
```

### Full Text Search Index

```sql
CREATE INDEX idx_tsv ON articles USING GIN (tsv);
```

### Search Ranking

```sql
SELECT title, 
    ts_rank(tsv, to_tsquery('postgresql')) as rank
FROM articles
WHERE tsv @@ to_tsquery('postgresql')
ORDER BY rank DESC;
```

## Range Types

PostgreSQL specific range types

### Create Range Column

```sql
CREATE TABLE events (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100),
    duration INT4RANGE,
    price_range NUMRANGE,
    valid_period TSRANGE
);
```

### Insert Range Data

```sql
INSERT INTO events (name, duration, price_range) VALUES
    ('Event A', '[1,10)', '[100,500]');
```

### Range Query

```sql
SELECT * FROM events WHERE duration @> 5;  -- Contains 5
SELECT * FROM events WHERE duration && '[5,15)';  -- Overlaps
SELECT * FROM events WHERE duration <@ '[0,20)';  -- Contained in
```

### Range Functions

```sql
SELECT lower(duration), upper(duration) FROM events;
SELECT isempty(duration) FROM events;
SELECT duration * '[5,15)' as intersection FROM events;
```

## Window Functions

Powerful analytical functions

### ROW_NUMBER

```sql
SELECT username, age,
    ROW_NUMBER() OVER (ORDER BY age DESC) as row_num
FROM users;
```

### RANK and DENSE_RANK

```sql
SELECT username, score,
    RANK() OVER (ORDER BY score DESC) as rank,
    DENSE_RANK() OVER (ORDER BY score DESC) as dense_rank
FROM users;
```

### LAG and LEAD

```sql
SELECT username, salary,
    LAG(salary) OVER (ORDER BY hire_date) as prev_salary,
    LEAD(salary) OVER (ORDER BY hire_date) as next_salary
FROM employees;
```

### PARTITION BY

```sql
SELECT city, username, age,
    AVG(age) OVER (PARTITION BY city) as city_avg_age,
    RANK() OVER (PARTITION BY city ORDER BY age DESC) as city_rank
FROM users;
```

### Window Frame

```sql
SELECT username, salary,
    AVG(salary) OVER (
        ORDER BY hire_date
        ROWS BETWEEN 2 PRECEDING AND 2 FOLLOWING
    ) as moving_avg
FROM employees;
```

## Common Functions

PostgreSQL built-in functions

### String Functions

```sql
SELECT concat('Hello', ' ', 'World');
SELECT length('PostgreSQL');
SELECT substring('PostgreSQL' from 1 for 6);
SELECT position('SQL' in 'PostgreSQL');
SELECT replace('Hello World', 'World', 'PostgreSQL');
SELECT upper('hello'), lower('WORLD');
SELECT trim('  hello  ');
SELECT split_part('a,b,c', ',', 2);
SELECT regexp_replace('hello123world', '[0-9]', '', 'g');
```

### Math Functions

```sql
SELECT abs(-15);
SELECT ceil(3.2), floor(3.8);
SELECT round(3.14159, 2);
SELECT power(2, 10);
SELECT sqrt(16);
SELECT random();
SELECT greatest(10, 20, 5), least(10, 20, 5);
```

### Date Time Functions

```sql
SELECT now(), current_date, current_time;
SELECT age(timestamp '2024-01-01');
SELECT extract(year from now());
SELECT date_part('month', now());
SELECT date_trunc('month', now());
SELECT now() + interval '1 day';
SELECT now() - interval '1 week';
```

### Aggregate Functions

```sql
SELECT count(*), count(DISTINCT city) FROM users;
SELECT sum(amount), avg(amount) FROM orders;
SELECT max(age), min(age) FROM users;
SELECT stddev(age), variance(age) FROM users;
SELECT string_agg(username, ', ' ORDER BY username) FROM users;
SELECT array_agg(username ORDER BY id) FROM users;
```

### Conditional Functions

```sql
SELECT COALESCE(email, phone, 'No contact') FROM users;
SELECT NULLIF(value, 0) FROM data;
SELECT GREATEST(a, b, c), LEAST(a, b, c) FROM numbers;
```

## Indexes

PostgreSQL rich index types

### B-Tree Index

```sql
CREATE INDEX idx_username ON users(username);
CREATE UNIQUE INDEX idx_email ON users(email);
```

### Hash Index

```sql
CREATE INDEX idx_email_hash ON users USING HASH (email);
```

### GiST Index

```sql
CREATE INDEX idx_location ON places USING GIST (location);
```

### GIN Index

For arrays, JSON, full text search

```sql
CREATE INDEX idx_tags ON products USING GIN (tags);
CREATE INDEX idx_jsonb ON users USING GIN (metadata);
```

### BRIN Index

For large tables

```sql
CREATE INDEX idx_created_at ON logs USING BRIN (created_at);
```

### Partial Index

```sql
CREATE INDEX idx_active_users ON users(username) 
WHERE is_active = true;
```

### Expression Index

```sql
CREATE INDEX idx_lower_email ON users(lower(email));
```

## Permission Management

PostgreSQL permission system

### Create User

```sql
CREATE USER alice WITH PASSWORD 'password123';
CREATE ROLE readonly;
```

### Grant Permissions

```sql
GRANT SELECT ON users TO alice;
GRANT ALL PRIVILEGES ON users TO alice;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO alice;
```

### Revoke Permissions

```sql
REVOKE SELECT ON users FROM alice;
```

### Role Management

```sql
CREATE ROLE developers;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO developers;
GRANT developers TO alice;
```

## NoSQL Features

PostgreSQL NoSQL capabilities

### JSON Query

```sql
SELECT * FROM users WHERE metadata @> '{"city": "Beijing"}';
SELECT * FROM users WHERE metadata ? 'hobbies';
```

### Array Operations

```sql
SELECT * FROM products WHERE tags && ARRAY['tag1', 'tag2'];
```
