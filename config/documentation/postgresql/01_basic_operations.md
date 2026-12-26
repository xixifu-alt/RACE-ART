# PostgreSQL Basic Operations

This document is based on [PostgreSQL Tutorial](https://www.runoob.com/postgresql/postgresql-tutorial.html).

## Data Types

PostgreSQL supports rich data types

### Numeric Types

**Integer Types**:
- `SMALLINT` - 2 bytes, range (-32768, 32767)
- `INTEGER` / `INT` - 4 bytes, range (-2147483648, 2147483647)
- `BIGINT` - 8 bytes, very large integers
- `SERIAL` - Auto-increment integer (4 bytes)
- `BIGSERIAL` - Auto-increment large integer (8 bytes)

**Floating Point Types**:
- `REAL` - 4-byte single precision
- `DOUBLE PRECISION` - 8-byte double precision
- `NUMERIC(p,s)` / `DECIMAL(p,s)` - Arbitrary precision

### Character Types

- `CHAR(n)` / `CHARACTER(n)` - Fixed-length string
- `VARCHAR(n)` / `CHARACTER VARYING(n)` - Variable-length string
- `TEXT` - Unlimited length text

### Date Time Types

- `DATE` - Date
- `TIME` - Time (without timezone)
- `TIME WITH TIME ZONE` - Time (with timezone)
- `TIMESTAMP` - Timestamp (without timezone)
- `TIMESTAMP WITH TIME ZONE` - Timestamp (with timezone)
- `INTERVAL` - Time interval

### Boolean Type

- `BOOLEAN` - TRUE, FALSE, NULL

### Special Types

- `UUID` - Universally Unique Identifier
- `JSON` / `JSONB` - JSON data
- `XML` - XML data
- `ARRAY` - Array
- `HSTORE` - Key-value pairs
- `INET` - IP address
- `CIDR` - Network address
- `MACADDR` - MAC address

## Create Database

Create new database

### Basic Syntax

```sql
CREATE DATABASE database_name;
```

### Specify Owner and Encoding

```sql
CREATE DATABASE testdb
OWNER = postgres
ENCODING = 'UTF8'
LC_COLLATE = 'en_US.UTF-8'
LC_CTYPE = 'en_US.UTF-8'
TEMPLATE = template0;
```

### Create Using psql

```bash
createdb database_name
```

## Drop Database

Delete existing database

```sql
DROP DATABASE database_name;

DROP DATABASE IF EXISTS testdb;
```

**Warning**: Dropping a database will permanently delete all data!

### Drop Using psql

```bash
dropdb database_name
```

## Select Database

Switch to specified database

```bash
\c database_name
-- or
\connect database_name
```

### View Current Database

```sql
SELECT current_database();
```

## Schema

PostgreSQL uses schemas to organize tables

### Create Schema

```sql
CREATE SCHEMA schema_name;

CREATE SCHEMA myschema
AUTHORIZATION user_name;
```

### Drop Schema

```sql
DROP SCHEMA schema_name;
DROP SCHEMA schema_name CASCADE;  -- Cascade delete
```

### Use Schema

```sql
-- Create table in specific schema
CREATE TABLE myschema.users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50)
);

-- Query table in specific schema
SELECT * FROM myschema.users;
```

### Set Search Path

```sql
SET search_path TO myschema, public;
SHOW search_path;
```

## Create Table

Create new table

### Basic Syntax

```sql
CREATE TABLE table_name (
    column_name data_type constraints,
    ...
);
```

### Complete Example

```sql
CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50) NOT NULL UNIQUE,
    email VARCHAR(100) NOT NULL,
    age INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active BOOLEAN DEFAULT TRUE
);
```

### Table with Foreign Key

```sql
CREATE TABLE orders (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    amount NUMERIC(10, 2),
    order_date DATE,
    FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE
    ON UPDATE CASCADE
);
```

### Create Temporary Table

```sql
CREATE TEMPORARY TABLE temp_users (
    id INTEGER,
    name VARCHAR(100)
);
```

## Drop Table

Delete table and all its data

```sql
DROP TABLE table_name;

DROP TABLE IF EXISTS users;

DROP TABLE table1, table2, table3;  -- Delete multiple tables
```

### CASCADE Delete

```sql
DROP TABLE users CASCADE;  -- Cascade delete dependent objects
```

## Insert Data

Insert records into table

### Insert Single Row

```sql
INSERT INTO users (username, email, age)
VALUES ('Alice', 'alice@example.com', 25);
```

### Insert Multiple Rows

```sql
INSERT INTO users (username, email, age) VALUES
    ('Bob', 'bob@example.com', 30),
    ('Charlie', 'charlie@example.com', 28),
    ('David', 'david@example.com', 35);
```

### Return Inserted Data

```sql
INSERT INTO users (username, email)
VALUES ('Eve', 'eve@example.com')
RETURNING *;

INSERT INTO users (username, email)
VALUES ('Frank', 'frank@example.com')
RETURNING id, username;
```

### Insert from Query Result

```sql
INSERT INTO users_backup
SELECT * FROM users WHERE age > 30;
```

### ON CONFLICT Handle Conflicts

```sql
-- Do nothing on conflict
INSERT INTO users (id, username, email)
VALUES (1, 'Alice', 'alice@example.com')
ON CONFLICT (id) DO NOTHING;

-- Update on conflict
INSERT INTO users (id, username, email)
VALUES (1, 'Alice', 'newalice@example.com')
ON CONFLICT (id) DO UPDATE
SET email = EXCLUDED.email;
```

## Query Data

Use SELECT statement to query data

### Query All Columns

```sql
SELECT * FROM users;
```

### Query Specified Columns

```sql
SELECT username, email FROM users;
```

### Use Aliases

```sql
SELECT username AS name, email AS contact
FROM users AS u;
```

### Distinct Query

```sql
SELECT DISTINCT age FROM users;

SELECT DISTINCT ON (city) username, city, age
FROM users
ORDER BY city, age DESC;
```

### Limit Results

```sql
SELECT * FROM users LIMIT 10;

SELECT * FROM users LIMIT 10 OFFSET 20;
```

## WHERE Condition Query

Filter query results

### Comparison Operators

```sql
SELECT * FROM users WHERE age > 25;
SELECT * FROM users WHERE age >= 30;
SELECT * FROM users WHERE age = 25;
SELECT * FROM users WHERE age != 30;
SELECT * FROM users WHERE age <> 30;
```

### Logical Operators

```sql
-- AND
SELECT * FROM users WHERE age > 20 AND age < 30;

-- OR  
SELECT * FROM users WHERE age < 20 OR age > 50;

-- NOT
SELECT * FROM users WHERE NOT age = 25;
```

### BETWEEN Range

```sql
SELECT * FROM users WHERE age BETWEEN 20 AND 30;
```

### IN Set

```sql
SELECT * FROM users WHERE age IN (20, 25, 30, 35);
```

### NULL Value Handling

```sql
SELECT * FROM users WHERE email IS NULL;
SELECT * FROM users WHERE email IS NOT NULL;
```

### ANY/ALL

```sql
SELECT * FROM users WHERE age > ANY (SELECT age FROM managers);
SELECT * FROM users WHERE age > ALL (SELECT age FROM interns);
```

## UPDATE Update Data

Modify existing records in table

### Basic UPDATE

```sql
UPDATE users
SET email = 'newemail@example.com'
WHERE id = 1;
```

### Update Multiple Columns

```sql
UPDATE users
SET email = 'updated@example.com',
    age = 26
WHERE username = 'Alice';
```

### Update Using Expression

```sql
UPDATE users
SET age = age + 1
WHERE age < 30;
```

### RETURNING Return Updated Data

```sql
UPDATE users
SET age = age + 1
WHERE id = 1
RETURNING *;
```

## DELETE Delete Data

Delete records from table

### Conditional Delete

```sql
DELETE FROM users WHERE id = 1;

DELETE FROM users WHERE age > 60;
```

### RETURNING Return Deleted Data

```sql
DELETE FROM users
WHERE id = 1
RETURNING *;
```

### TRUNCATE Quick Clear

```sql
TRUNCATE TABLE users;

TRUNCATE TABLE users RESTART IDENTITY;  -- Reset sequence

TRUNCATE TABLE users CASCADE;  -- Cascade delete
```

## ORDER BY Sorting

Sort query results

### Ascending Sort

```sql
SELECT * FROM users ORDER BY age;
SELECT * FROM users ORDER BY age ASC;
```

### Descending Sort

```sql
SELECT * FROM users ORDER BY age DESC;
```

### Multiple Column Sort

```sql
SELECT * FROM users
ORDER BY age DESC, username ASC;
```

### NULL Value Sorting

```sql
SELECT * FROM users ORDER BY email NULLS FIRST;
SELECT * FROM users ORDER BY email NULLS LAST;
```

### Sort by Expression

```sql
SELECT username, age
FROM users
ORDER BY LENGTH(username), age DESC;
```

## LIMIT and OFFSET

Limit number of records returned by query

### LIMIT Restrict Rows

```sql
SELECT * FROM users LIMIT 10;
```

### LIMIT with OFFSET

```sql
SELECT * FROM users LIMIT 10 OFFSET 20;
```

### Pagination Query

```sql
-- Page 1 (10 records per page)
SELECT * FROM users ORDER BY id LIMIT 10 OFFSET 0;

-- Page 2
SELECT * FROM users ORDER BY id LIMIT 10 OFFSET 10;

-- Page 3
SELECT * FROM users ORDER BY id LIMIT 10 OFFSET 20;
```

### FETCH Syntax (SQL Standard)

```sql
SELECT * FROM users
ORDER BY id
OFFSET 10 ROWS
FETCH FIRST 10 ROWS ONLY;
```
