# SQLite Transactions and Triggers

This document is based on [SQLite Tutorial](https://www.runoob.com/sqlite/sqlite-tutorial.html).

## Transactions

Transactions are execution units of database operations with ACID properties.

### BEGIN TRANSACTION

Start transaction

```sql
BEGIN;
-- or
BEGIN TRANSACTION;
```

### COMMIT

Commit transaction, permanently save changes

```sql
COMMIT;
-- or
END TRANSACTION;
```

### ROLLBACK

Rollback transaction, undo changes

```sql
ROLLBACK;
```

### Transaction Example

```sql
BEGIN;
DELETE FROM COMPANY WHERE AGE = 25;
ROLLBACK;  -- Undo delete operation
```

```sql
BEGIN;
DELETE FROM COMPANY WHERE AGE = 25;
COMMIT;  -- Confirm delete operation
```

### SAVEPOINT

Set savepoint within a transaction

```sql
SAVEPOINT savepoint_name;
```

Rollback to savepoint:

```sql
ROLLBACK TO SAVEPOINT savepoint_name;
```

Release savepoint:

```sql
RELEASE SAVEPOINT savepoint_name;
```

### Transaction Example

```sql
BEGIN;
DELETE FROM COMPANY WHERE AGE = 25;
SAVEPOINT my_savepoint;
DELETE FROM COMPANY WHERE AGE = 30;
ROLLBACK TO SAVEPOINT my_savepoint;  -- Only rollback second delete
COMMIT;
```


### View Triggers

```sql
SELECT name FROM sqlite_master 
WHERE type = 'trigger';
```

View triggers for specific table:

```sql
SELECT name FROM sqlite_master 
WHERE type = 'trigger' AND tbl_name = 'table_name';
```

## Views

Views are virtual tables based on SQL query results

### CREATE VIEW

Create view

```sql
CREATE VIEW view_name AS
SELECT column1, column2.....
FROM table_name
WHERE [condition];
```

### Use View

```sql
SELECT * FROM view_name;
```

### DROP VIEW

Delete view

```sql
DROP VIEW view_name;
```

### View Example

```sql
CREATE VIEW COMPANY_VIEW AS
SELECT ID, NAME, AGE
FROM COMPANY;

SELECT * FROM COMPANY_VIEW;
```
