# SQLite Basic Syntax

This document is based on [SQLite Tutorial](https://www.runoob.com/sqlite/sqlite-tutorial.html).

## Data Types

SQLite uses a dynamic type system, main storage classes include:

### NULL
Null value

### INTEGER
Integer value, stored as 1, 2, 3, 4, 6, or 8 bytes depending on value size

### REAL
Floating point value, stored as 8-byte IEEE floating point number

### TEXT
Text string, stored using database encoding (UTF-8, UTF-16BE, or UTF-16LE)

### BLOB
Binary Large Object, stored exactly as input

## Basic Commands

### CREATE DATABASE
SQLite uses files as databases, creating a database means creating a file

```sql
sqlite3 database_name.db
```

### CREATE TABLE
Create new table

```sql
CREATE TABLE table_name(
   column1 datatype PRIMARY KEY(one or more columns),
   column2 datatype,
   column3 datatype,
   .....
   columnN datatype
);
```

### DROP TABLE
Delete table

```sql
DROP TABLE table_name;
```

### INSERT INTO
Insert data

```sql
INSERT INTO table_name (column1, column2, column3,...columnN)
VALUES (value1, value2, value3,...valueN);
```

### SELECT
Query data

```sql
SELECT column1, column2, columnN FROM table_name;
```

### UPDATE
Update data

```sql
UPDATE table_name
SET column1 = value1, column2 = value2...., columnN = valueN
WHERE [condition];
```

### DELETE
Delete data

```sql
DELETE FROM table_name
WHERE [condition];
```

## Operators

### Arithmetic Operators
- `+` Addition
- `-` Subtraction
- `*` Multiplication
- `/` Division
- `%` Modulo

### Comparison Operators
- `==` Equal
- `=` Equal
- `!=` Not equal
- `<>` Not equal
- `>` Greater than
- `<` Less than
- `>=` Greater than or equal
- `<=` Less than or equal
- `!<` Not less than
- `!>` Not greater than

### Logical Operators
- `AND` Logical AND
- `OR` Logical OR
- `NOT` Logical NOT
- `BETWEEN` Within range
- `IN` In list
- `EXISTS` Exists
- `LIKE` Pattern matching
- `GLOB` Pattern matching (case sensitive)

## WHERE Clause

Used to specify conditions

```sql
SELECT column1, column2, columnN 
FROM table_name
WHERE [condition];
```

Supported condition operators:
- `=`, `!=`, `<>`, `>`, `<`, `>=`, `<=`
- `LIKE`, `GLOB`
- `IN`, `NOT IN`
- `BETWEEN`, `NOT BETWEEN`

## ORDER BY Clause

Sort query results

```sql
SELECT column-list 
FROM table_name 
[WHERE condition] 
ORDER BY column1, column2, .. columnN [ASC | DESC];
```

## LIMIT Clause

Limit number of returned records

```sql
SELECT column1, column2, columnN 
FROM table_name
LIMIT [no of rows];
```

With OFFSET:

```sql
SELECT column1, column2, columnN 
FROM table_name
LIMIT [no of rows] OFFSET [row num];
```
