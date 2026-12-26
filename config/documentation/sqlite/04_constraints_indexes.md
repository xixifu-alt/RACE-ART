# SQLite Constraints and Indexes

This document is based on [SQLite Tutorial](https://www.runoob.com/sqlite/sqlite-tutorial.html).

## Constraints

Constraints are rules enforced on data columns of a table, used to limit the type of data that can be inserted into a table.

### NOT NULL Constraint

Ensures a column cannot have NULL values

```sql
CREATE TABLE COMPANY(
   ID INT PRIMARY KEY NOT NULL,
   NAME TEXT NOT NULL,
   AGE INT NOT NULL
);
```

### DEFAULT Constraint

Provides a default value when no value is specified for a column

```sql
CREATE TABLE COMPANY(
   ID INT PRIMARY KEY NOT NULL,
   NAME TEXT NOT NULL,
   AGE INT NOT NULL,
   SALARY REAL DEFAULT 50000.00
);
```

### UNIQUE Constraint

Ensures all values in a column are different

```sql
CREATE TABLE COMPANY(
   ID INT PRIMARY KEY NOT NULL,
   NAME TEXT NOT NULL,
   AGE INT NOT NULL UNIQUE,
   SALARY REAL
);
```

### PRIMARY KEY Constraint

Uniquely identifies each record in a database table

```sql
CREATE TABLE COMPANY(
   ID INT PRIMARY KEY NOT NULL,
   NAME TEXT NOT NULL
);
```

Or multi-column primary key:

```sql
CREATE TABLE COMPANY(
   ID INT NOT NULL,
   NAME TEXT NOT NULL,
   PRIMARY KEY (ID, NAME)
);
```

### CHECK Constraint

Ensures all values in a column satisfy a certain condition

```sql
CREATE TABLE COMPANY(
   ID INT PRIMARY KEY NOT NULL,
   NAME TEXT NOT NULL,
   AGE INT NOT NULL,
   SALARY REAL CHECK(SALARY > 0)
);
```

### FOREIGN KEY Constraint

Foreign key constraint is used to link two tables

```sql
CREATE TABLE DEPARTMENT(
   ID INT PRIMARY KEY NOT NULL,
   DEPT TEXT NOT NULL
);

CREATE TABLE COMPANY(
   ID INT PRIMARY KEY NOT NULL,
   NAME TEXT NOT NULL,
   DEPT_ID INT NOT NULL,
   FOREIGN KEY (DEPT_ID) REFERENCES DEPARTMENT(ID)
);
```

## Indexes

Indexes are used to speed up database queries

### CREATE INDEX

Create index

```sql
CREATE INDEX index_name ON table_name (column_name);
```

Create unique index:

```sql
CREATE UNIQUE INDEX index_name ON table_name (column_name);
```

Create composite index:

```sql
CREATE INDEX index_name ON table_name (column1, column2);
```

### DROP INDEX

Delete index

```sql
DROP INDEX index_name;
```

### INDEXED BY Clause

Force use of a specific index

```sql
SELECT * FROM table_name INDEXED BY index_name WHERE condition;
```

Not using index:

```sql
SELECT * FROM table_name NOT INDEXED WHERE condition;
```

## AUTOINCREMENT

Auto-increment field

```sql
CREATE TABLE COMPANY(
   ID INTEGER PRIMARY KEY AUTOINCREMENT,
   NAME TEXT NOT NULL,
   AGE INT NOT NULL
);
```

Notes:
- AUTOINCREMENT can only be used with INTEGER PRIMARY KEY
- Ensures values always increment, even if records are deleted, IDs are not reused

## PRAGMA Commands

PRAGMA commands are used to control SQLite environment and query database information

### View Table Information

```sql
PRAGMA table_info(table_name);
```

### View Index Information

```sql
PRAGMA index_list(table_name);
PRAGMA index_info(index_name);
```

### Database Settings

```sql
-- Set journal mode
PRAGMA journal_mode = WAL;

-- Set synchronous mode
PRAGMA synchronous = NORMAL;

-- Set cache size
PRAGMA cache_size = 10000;

-- Foreign key support
PRAGMA foreign_keys = ON;
```
