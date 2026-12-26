# SQLite Joins

This document is based on [SQLite Tutorial](https://www.runoob.com/sqlite/sqlite-tutorial.html).

## JOIN Overview

JOIN clause is used to combine records from two or more tables in a database.

## CROSS JOIN

Matches every row of the first table with every row of the second table

```sql
SELECT ... FROM table1 CROSS JOIN table2;
```

## INNER JOIN

Creates a new result table by combining column values of two tables based upon the join-predicate

```sql
SELECT ... FROM table1 [INNER] JOIN table2 ON conditional_expression;
```

Or using WHERE clause:

```sql
SELECT ... FROM table1, table2 WHERE table1.column = table2.column;
```

## LEFT OUTER JOIN

Returns all rows from the left table, even if there are no matches in the right table

```sql
SELECT ... FROM table1 LEFT OUTER JOIN table2 ON conditional_expression;
```

## RIGHT OUTER JOIN

SQLite does not directly support RIGHT JOIN, but can be achieved by swapping table order with LEFT JOIN

## FULL OUTER JOIN

SQLite does not directly support FULL OUTER JOIN, but can be achieved by combining LEFT JOINs with UNION

```sql
SELECT ... FROM table1 LEFT JOIN table2 ON condition
UNION
SELECT ... FROM table1 RIGHT JOIN table2 ON condition;
```

## NATURAL JOIN

Automatically tests for equality between all columns with the same name

```sql
SELECT ... FROM table1 NATURAL JOIN table2;
```

## Aliases

Assign temporary names to tables or columns

### Table Alias

```sql
SELECT C.ID, C.NAME, C.AGE, D.DEPT
FROM COMPANY AS C, DEPARTMENT AS D
WHERE C.ID = D.EMP_ID;
```

### Column Alias

```sql
SELECT C.ID AS COMPANY_ID, C.NAME AS COMPANY_NAME
FROM COMPANY AS C;
```

## UNION Clause

Combine results from two or more SELECT statements

```sql
SELECT column1 [, column2 ]
FROM table1 [, table2 ]
[WHERE condition]

UNION [ALL]

SELECT column1 [, column2 ]
FROM table1 [, table2 ]
[WHERE condition];
```

Notes:
- Each SELECT statement must have the same number of columns
- Columns must have similar data types
- Column order must be the same
- UNION removes duplicates by default, UNION ALL keeps all records

## NULL Value Handling

### Check NULL Values

```sql
SELECT * FROM table_name WHERE column_name IS NULL;
SELECT * FROM table_name WHERE column_name IS NOT NULL;
```

### NULL Value Characteristics

- NULL is not equal to any value, including NULL itself
- NULL in arithmetic operations produces NULL
- NULL in comparison operations produces NULL
- Aggregate functions ignore NULL values (except COUNT(*))
