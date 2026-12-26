# SQLite Advanced Queries

This document is based on [SQLite Tutorial](https://www.runoob.com/sqlite/sqlite-tutorial.html).

## GROUP BY Clause

Group identical data

```sql
SELECT column-list
FROM table_name
WHERE [ conditions ]
GROUP BY column1, column2....columnN
ORDER BY column1, column2....columnN;
```

## HAVING Clause

Used with GROUP BY to specify grouping conditions

```sql
SELECT column1, column2
FROM table_name
WHERE [ conditions ]
GROUP BY column1, column2
HAVING [ conditions ]
ORDER BY column1, column2;
```

## DISTINCT Keyword

Remove duplicate records

```sql
SELECT DISTINCT column1, column2,.....columnN 
FROM table_name
WHERE [condition];
```

## LIKE Clause

Pattern matching

```sql
SELECT FROM table_name
WHERE column LIKE 'pattern';
```

Wildcards:
- `%` - Matches zero or more characters
- `_` - Matches a single character

Examples:
- `'a%'` - Starts with a
- `'%a'` - Ends with a
- `'%a%'` - Contains a
- `'_a%'` - Second character is a

## GLOB Clause

Similar to LIKE, but case sensitive, uses Unix file matching syntax

```sql
SELECT FROM table_name
WHERE column GLOB 'pattern';
```

Wildcards:
- `*` - Matches zero or more characters
- `?` - Matches a single character

## AND/OR Operators

Combine multiple conditions

```sql
SELECT column1, column2, columnN 
FROM table_name
WHERE [condition1] AND [condition2]...AND [conditionN];

SELECT column1, column2, columnN 
FROM table_name
WHERE [condition1] OR [condition2]...OR [conditionN];
```

## Expressions

### Boolean Expression

```sql
SELECT column1, column2, columnN 
FROM table_name 
WHERE SINGLE VALUE MATCHING EXPRESSION;
```

### Numeric Expression

```sql
SELECT numerical_expression as OPERATION_NAME
[FROM table_name WHERE CONDITION];
```

Examples:

```sql
SELECT (15 + 6) AS ADDITION;
SELECT COUNT(*) AS "RECORDS" FROM COMPANY;
```

### Date Expression

```sql
SELECT CURRENT_TIMESTAMP;
SELECT CURRENT_DATE;
SELECT CURRENT_TIME;
```

## Subqueries

Queries nested within another query

### Subquery in SELECT Statement

```sql
SELECT column_name [, column_name ]
FROM   table1 [, table2 ]
WHERE  column_name OPERATOR
   (SELECT column_name [, column_name ]
   FROM table1 [, table2 ]
   [WHERE]);
```

### Subquery in INSERT Statement

```sql
INSERT INTO table_name [ (column1 [, column2 ]) ]
   SELECT [ *|column1 [, column2 ] ]
   FROM table1 [, table2 ]
   [ WHERE VALUE OPERATOR ];
```

### Subquery in UPDATE Statement

```sql
UPDATE table
SET column_name = new_value
WHERE OPERATOR [ VALUE ]
   (SELECT COLUMN_NAME
   FROM TABLE_NAME)
   [ WHERE) ];
```

### Subquery in DELETE Statement

```sql
DELETE FROM TABLE_NAME
WHERE OPERATOR [ VALUE ]
   (SELECT COLUMN_NAME
   FROM TABLE_NAME)
   [ WHERE) ];
```
