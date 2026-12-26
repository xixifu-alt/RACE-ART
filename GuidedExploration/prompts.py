"""prompt templates for guided exploration (generation + mutation)."""

from __future__ import annotations

import re

DBMS_EXECUTION_REQUIREMENTS = {
    "postgresql": """### PostgreSQL Execution Requirements (MANDATORY)
- The script runs in a **fresh empty `public` schema** via `psql` with `ON_ERROR_STOP=1` (any error aborts the whole file).
- **Never** reference tables like `departments`, `employees`, `orders` unless you `CREATE` them in this same script.
- **Required script shape** (use this structure; adapt columns to the guided feature):
```
SET search_path TO public;
DROP TABLE IF EXISTS fuzz_t1 CASCADE;
CREATE TABLE fuzz_t1 (
  id integer PRIMARY KEY,
  name text,
  payload jsonb
);
INSERT INTO fuzz_t1 (id, name, payload) VALUES
  (1, 'a', '{"k":1}'::jsonb);
-- guided feature statement(s) here, e.g. SELECT/UPDATE/CREATE INDEX
```
- **Always follow**: `CREATE TABLE` → `INSERT` → then guided `SELECT`/`UPDATE`/`DELETE`/`TRUNCATE`/DDL.
- Output SQL statements only. Do not emit `\\set`, `\\connect`, Markdown fences, headings, or prose.
- Use `SET search_path TO public;` exactly; never invent `public_path`, `SEARCH_PATH`, or session-parameter syntax.
- Avoid PostgreSQL keywords as unquoted identifiers. Never name a column `on`, `user`, `key`, or `value`; prefer `event_ts`, `username`, `item_key`, and `item_value`.
- Keep one canonical scaffold. Do not repeat `CREATE TABLE`, duplicate parentheses/commas, or copy the same token many times.
- For **JSON/JSONB** features: use `jsonb` type and valid literals like `'{"a":1}'::jsonb`.
- Do **not** use `CREATE SCHEMA` unless necessary; use `public` only.
- Use valid PostgreSQL syntax only; end each statement with `;`.""",
    "duckdb": """### DuckDB Execution Requirements
- The script runs via DuckDB CLI `.read` on an empty in-memory database.
- Include `CREATE TABLE` and `INSERT` before `SELECT`/`DELETE`/`UPDATE` that need data.
- Never reference documentation example tables such as `employees`, `products`, `orders`, or `departments` unless this script creates them first.
- For mutation-friendly DuckDB seeds, prefer reusable tables named `t1` and `t2` with columns: `id`, `grp`, `amount`, `score`, `ts`, `tags`.
- Do not use `INSTALL`, `LOAD`, or extension-backed JSON features. This coverage build uses a dummy `v0.0.1` extension folder, so extension downloads fail. Prefer `STRUCT`, `MAP`, `LIST`, and `VARCHAR[]` over `JSON`.
- For bitwise operations, use DuckDB-supported operators only: `&`, `|`, `^`, `~`, `<<`, `>>`. Do **not** use `#` as an XOR operator.
- For lambda expressions, use the modern DuckDB syntax `lambda x, i: x + i` or `list_transform(list_col, lambda x: ...)`. Do **not** use the deprecated `->` arrow syntax.
- For `STRUCT` construction, use `STRUCT_PACK(a := expr, b := expr)` or `MAP([...], [...])`; do **not** use `STRUCT('k': v)` or other literal-key struct syntax.
- For `PIVOT`, keep the source subquery output simple and unqualified; refer only to exposed column names in the pivot clause.
- Avoid `POSITIONAL JOIN` unless the selected region explicitly asks for it.
- Use DuckDB-compatible types and functions only; end statements with `;`.""",
    "sqlite": """### SQLite Execution Requirements (MANDATORY)
- The script runs via `sqlite3 <fresh_db> .read <file>` on an **empty new database** each time (`ON_ERROR_STOP` behavior — any error aborts).
- **Always follow this order** when the target feature needs existing data:
  1. `CREATE TABLE` (use unique names like `fuzz_t1`, `fuzz_items`; never reference example tables unless you create them here)
  2. `INSERT` at least one row
  3. Then the guided statement (`SELECT` / `UPDATE` / `DELETE` / etc.)
- For mutation-friendly SQLite seeds, prefer reusable tables named `t1` and `t2` with these columns when possible: `id`, `parent_id`, `grp`, `name`, `code`, `amount`, `score`, `flag`, `created_at`, `data`.
- Do not reference aliases or columns that are not introduced in the same SQL statement. Avoid invented aliases such as `dd` unless the `FROM` clause defines them.
- If you use JSON traversal, store JSON text in `data` and call `json_each(t1.data)` or `json_tree(t1.data)`.
- For **DELETE**, **UPDATE**, or **SELECT**: you **must** `CREATE TABLE` and `INSERT` first in the same script.
- SQLite has no `TRUNCATE`; use `DELETE FROM` instead if testing data removal.
- Do **not** assume any pre-existing tables or views.
- Use valid SQLite syntax and types only; end each statement with `;`.
- Prefer `DROP TABLE IF EXISTS ...` before `CREATE` when reusing a table name.""",
}

DEFAULT_EXECUTION_REQUIREMENTS = (
    "- Include necessary DDL (`CREATE`) and DML (`INSERT`) before statements that require existing objects.\n"
    "- The script must be executable as-is without pre-existing schema objects."
)


DBMS_SQL_STYLE_GUIDANCE = {
    "postgresql": """### PostgreSQL SQL Style Guidance
- Prefer PostgreSQL-specific structures that can reach planner and executor branches: `LATERAL`, `DISTINCT ON`, `WITH RECURSIVE`, `RETURNING`, `GROUPING SETS`, `ROLLUP`, `CUBE`, `FILTER`, arrays, and `jsonb`.
- Also consider range types, full text search, JSONB construction, array slicing/containment, and window ranking variants when they fit the selected feature.
- Prefer deeper compositions such as `LATERAL` + correlated subquery, `DISTINCT ON` + window ordering, `WITH RECURSIVE` + jsonb predicate, or `GROUPING SETS` + `FILTER`.
- Favor composite queries with nested subqueries, set operations, correlated predicates, and window functions rather than shallow scan-only templates.
- If the feature allows it, use PostgreSQL-native types and casts such as `jsonb`, `text[]`, `TIMESTAMP WITH TIME ZONE`, and `::type` syntax.
- Aim for queries that are syntactically valid but structurally rich rather than minimal one-line statements.""",
    "duckdb": """### DuckDB SQL Style Guidance
- Prefer DuckDB-specific constructs that exercise transformation-heavy execution paths: `QUALIFY`, `PIVOT`, `UNPIVOT`, `UNNEST`, `LIST_*`, `STRUCT`, `MAP`, and complex window queries.
- Also consider `MACRO`, `SUMMARIZE`, `DESCRIBE`, `RANGE`, `GENERATE_SERIES`, bitwise expressions, and parallel-friendly aggregation shapes.
- Prefer deeper compositions such as `QUALIFY` after window output, `PIVOT` with a subquery, recursive CTEs over `LIST`/`STRUCT`, or `MACRO` combined with `range`/`generate_series`.
- Favor queries that combine analytic windows, CTEs, nested projections, and complex type expressions instead of a single transformation only.
- When useful, include DuckDB-native data types such as `VARCHAR[]`, `STRUCT`, and `MAP` to force deeper binder and executor behavior.
- When using bitwise logic, write it explicitly as `a & b`, `a | b`, `a ^ b`, `~a`, `a << 1`, or `a >> 1`; never invent `#`-based XOR syntax.
- When using lambdas, always write the new DuckDB form `lambda x: ...` or `lambda x, i: ...`; never use `->`.
- When using `STRUCT`, prefer `STRUCT_PACK(a := expr, b := expr)`; do not emit `STRUCT('k': v)`-style syntax.
- When using `PIVOT`, keep the source subquery unqualified and use only simple exposed column names in the pivot clause.
- Do not use `POSITIONAL JOIN` in generic prompt output.
- Do not use `INSTALL`, `LOAD`, `JSON`, `json_object`, `json_extract`, or other extension-backed JSON symbols. Use `STRUCT`, `MAP`, `LIST`, and `VARCHAR[]` instead.
- Aim for structurally rich SQL that is valid for DuckDB rather than generic ANSI-only templates.""",
    "sqlite": """### SQLite SQL Style Guidance
- Prefer SQLite-specific structures that drive deeper planner and executor paths: `WITH RECURSIVE`, `json_each`, `json_tree`, correlated subqueries, joins, compound selects, and `EXPLAIN QUERY PLAN`.
- Also consider `EXPLAIN`, `EXPLAIN QUERY PLAN`, `VACUUM`, date/time expressions, and expression-index-friendly predicates, but treat them as secondary choices unless the selected region is clearly about planner or maintenance behavior.
- Prefer deeper compositions such as `WITH RECURSIVE` + `JOIN`, `json_each`/`json_tree` + `EXISTS`, `UNION`/`INTERSECT`/`EXCEPT` + `ORDER BY`, or `EXPLAIN QUERY PLAN` around a correlated predicate.
- Favor queries that combine recursive CTEs, JSON traversal, join chains, correlated predicates, aggregation, and nested filtering conditions rather than shallow single-clause templates.
- Use SQLite-specific functions and syntax such as `strftime`, `substr`, `json_extract`, `json_each`, and `json_tree` when relevant.
- Aim for compact but structurally varied SQL that can walk deeper parser, planner, and virtual-table branches.""",
}


DBMS_REGION_GUIDANCE = {
    "postgresql": """### PostgreSQL Region Guidance
- High-depth query regions: JOIN, GROUP BY, HAVING, WITH / WITH RECURSIVE, Subquery, Window Functions, JSON / JSONB, Array, Range Types, Full Text Search.
- Preferred deep-shape regions: `LATERAL`, `DISTINCT ON`, `GROUPING SETS`, `ROLLUP`, `CUBE`, `RETURNING`, recursive `jsonb` processing, and range predicates.
- Conservative structural regions: CREATE VIEW, DROP/ALTER TABLE, schema-like setup, maintenance-style statements.
- Preferred strategy: make query regions structurally richer; keep DDL regions executable and compact.""",
    "duckdb": """### DuckDB Region Guidance
- High-depth query regions: JOINs, Aggregations, Window Functions, CTEs, MACRO, LIST/STRUCT/MAP operations, PIVOT/UNPIVOT, RANGE/GENERATE_SERIES.
- Preferred deep-shape regions: `QUALIFY`, `PIVOT`/`UNPIVOT`, `LATERAL`-style correlation, recursive CTEs, `LIST`/`STRUCT`/`MAP`, `MACRO`, `range`, and `generate_series`.
- Conservative structural regions: CREATE VIEW, table setup, simple DDL, metadata-style statements.
- Preferred strategy: use rich analytic/container queries for exploration; keep DDL as a stable executable scaffold.""",
    "sqlite": """### SQLite Region Guidance
- High-depth query regions: JOINs, Subqueries, WITH RECURSIVE, JSON traversal, GROUP BY, HAVING, DISTINCT, EXPLAIN QUERY PLAN, and correlated predicates.
- Preferred deep-shape regions: recursive join ladders, json_each/json_tree with EXISTS, compound-select trees, window frames, and EXPLAIN QUERY PLAN around filtered predicates.
- Medium-depth query regions: WHERE / AND-OR logic, date/time expressions, string functions, CAST, and compound selects.
- Conservative structural regions: CREATE VIEW, AUTOINCREMENT, ALTER TABLE, VACUUM, PRAGMA-like maintenance areas, and other syntax-sensitive DDL/maintenance areas.
- Preferred strategy: strongly prefer the high-depth query regions first; keep DDL-like regions conservative and use them mainly as scaffolds.""",
}


DBMS_MUTATION_GUIDANCE = {
    "postgresql": """### PostgreSQL Mutation Guidance
- Prefer rules that can combine set operations, correlated subqueries, windowing, arrays, jsonb, range predicates, and grouping extensions.
- If a rule is DDL/maintenance-oriented, keep the mutation small and executable; if it is query-oriented, allow deeper nesting or a second structural layer.
- When the rule is `LATERAL`, `DISTINCT ON`, `WITH RECURSIVE`, `GROUPING SETS`, or `jsonb`, prefer a paired structure such as a correlated filter, an ordering clause, or a second nesting layer.
- Prefer PostgreSQL-native syntax such as `DISTINCT ON`, `WITH RECURSIVE`, `LATERAL`, `RETURNING`, and `FILTER` when they fit the original seed.""",
    "duckdb": """### DuckDB Mutation Guidance
- Prefer rules that can combine analytic windows, `QUALIFY`, `PIVOT`/`UNPIVOT`, `RANGE`, `GENERATE_SERIES`, `MACRO`, and container types (`LIST`, `STRUCT`, `MAP`).
- If a rule is metadata-like or DDL-like, keep the mutation small and safe; if it is query-oriented, let the mutation add one more structure layer.
- When the rule is `QUALIFY`, `PIVOT`/`UNPIVOT`, `MACRO`, `range`, or `generate_series`, prefer to attach a window, a filter, or a recursive wrapper instead of a flat rewrite.
- Prefer DuckDB-native syntax and avoid flattening the query into a generic ANSI shape.""",
    "sqlite": """### SQLite Mutation Guidance
- Prefer rules that can combine `WITH RECURSIVE`, subqueries, join variants, `GLOB`/`LIKE`, date/time expressions, `EXPLAIN`, JSON traversal, and compound-select nesting.
- Prefer mutations that add a second structure layer: e.g. recursive CTE + JSON, join chain + correlated subquery, or aggregate + HAVING + ORDER BY.
- When the rule is `WITH RECURSIVE`, `json_each`/`json_tree`, `UNION`/`INTERSECT`/`EXCEPT`, `WINDOW`, or `EXPLAIN QUERY PLAN`, prefer a multi-part query with one recursive or correlated branch and one filtering branch.
- Keep transaction / VACUUM / PRAGMA / AUTOINCREMENT / view-heavy mutations conservative; use them mainly as stable scaffolds rather than aggressive combinations.
- For query regions, add depth through nested predicates, an extra subquery, or a recursive wrapper instead of rewriting the whole script.""",
}


DBMS_SEED_TEMPLATES = {
    "postgresql": """### PostgreSQL Seed Template (General)
- Keep the script self-contained with `CREATE TABLE` + `INSERT` + one rich query block.
- Favor `LATERAL`, `DISTINCT ON`, `WITH RECURSIVE`, `GROUPING SETS`, `ROLLUP`, `CUBE`, `jsonb`, and range predicates when they naturally fit the selected feature.
- Prefer a query that is valid on first run and already carries planner-visible structure.""",
    "duckdb": """### DuckDB Seed Template (General)
- Keep the script self-contained with `CREATE TABLE` + `INSERT` + one rich analytic/container query block.
- Favor `QUALIFY`, `PIVOT`/`UNPIVOT`, `WITH RECURSIVE`, `UNNEST`, `LIST`, `STRUCT`, `MAP`, `MACRO`, `range`, and `generate_series` when they naturally fit the selected feature.
- Prefer a query that is valid on first run and already carries transformation-heavy structure.""",
    "sqlite": """### SQLite Seed Template (General)
- Keep the script self-contained with `CREATE TABLE` + `INSERT` + one rich query block.
- Favor `WITH RECURSIVE`, `json_each`, `json_tree`, `EXPLAIN QUERY PLAN`, `UNION`/`INTERSECT`/`EXCEPT`, join chains, and correlated predicates when they naturally fit the selected feature.
- Prefer a query that is valid on first run and already exposes planner or virtual-table branches.""",
}

DBMS_GENERATION_SEED_TEMPLATES = {
    "postgresql": """### PostgreSQL Generation Seed Template
- Use a single starter shape that is easy to execute but still deep enough to matter:
  1. `CREATE TABLE` + `INSERT` + `SELECT DISTINCT ON (...) ... ORDER BY ...`
  2. `CREATE TABLE` + `INSERT` + `WITH RECURSIVE ...` + `JOIN`/`LATERAL`
  3. `CREATE TABLE` + `INSERT` + `GROUPING SETS`/`ROLLUP`/`CUBE` + `FILTER`
  4. `CREATE TABLE` + `INSERT` + `jsonb` predicate or `jsonb_array_elements(...)`
- If the selected feature or composite hint mentions a correlated join, use `LATERAL` or a correlated subquery instead of a flat `JOIN`.
- If the selected feature mentions grouping, prefer `GROUPING SETS`, `ROLLUP`, or `CUBE` rather than only `GROUP BY`.
- If the selected feature mentions recursion or JSON, prefer `WITH RECURSIVE` plus `jsonb` filtering in the same seed.
- Keep the seed compact, executable, and planner-visible; avoid over-stacking unrelated constructs.""",
    "duckdb": """### DuckDB Generation Seed Template
- Use a single starter shape that is easy to execute but still deep enough to matter:
  1. `CREATE TABLE` + `INSERT` + `QUALIFY` after a window function
  2. `CREATE TABLE` + `INSERT` + `PIVOT`/`UNPIVOT` around a subquery
  3. `CREATE TABLE` + `INSERT` + `WITH RECURSIVE` + `JOIN` or `UNNEST`
  4. `CREATE TABLE` + `INSERT` + `MACRO` or `range`/`generate_series`
- If the selected feature or composite hint mentions analytic ranking, prefer `QUALIFY` after a windowed subquery.
- If the selected feature mentions transformation or reshaping, prefer `PIVOT`/`UNPIVOT` around a derived table.
- If the selected feature mentions recursion or container types, prefer `WITH RECURSIVE` plus `UNNEST`, `LIST`, or `STRUCT`.
- Always create the data tables used by the query. Do not use `employees`, `products`, or other documentation table names unless created in the same script.
- For JSON-oriented DuckDB regions, do not use JSON functions or extensions; reinterpret them as `STRUCT`, `MAP`, `LIST`, or `VARCHAR` payload exercises.
- For bitwise-region seeds, use only `&`, `|`, `^`, `~`, `<<`, `>>`; do not generate `#` anywhere.
- For lambda-region seeds, use only `lambda x: ...` or `lambda x, i: ...` and keep the lambda inside a DuckDB list function or derived expression.
- For STRUCT outputs, use `STRUCT_PACK(a := expr, b := expr)`; do not emit literal-key struct syntax.
- For PIVOT outputs, keep the source subquery simple and unqualified; do not qualify columns inside the pivot clause.
- Avoid `POSITIONAL JOIN` in default generation seeds.
- Keep the seed compact, executable, and transformation-visible; avoid flattening it into a generic projection.""",
    "sqlite": """### SQLite Generation Seed Template
- Use a single starter shape that is easy to execute but still deep enough to matter:
  1. `CREATE TABLE` + `INSERT` + `WITH RECURSIVE` + `JOIN`
  2. `CREATE TABLE` + `INSERT` + `json_each`/`json_tree` + `EXISTS`
  3. `CREATE TABLE` + `INSERT` + compound select tree (`UNION`/`INTERSECT`/`EXCEPT`) + `ORDER BY`
  4. `CREATE TABLE` + `INSERT` + `EXPLAIN QUERY PLAN` around a correlated predicate
- If the selected feature or composite hint mentions recursion, use a recursive CTE and attach a join or filter branch.
- If the selected feature mentions JSON, use `json_each` or `json_tree` with an `EXISTS` or `IN` predicate.
- If the selected feature mentions compound queries, prefer a nested `UNION`/`INTERSECT`/`EXCEPT` tree with `ORDER BY` or `LIMIT`.
- Keep the seed compact, executable, and planner-visible; avoid shallow single-clause statements.""",
}

DBMS_MUTATION_SEED_TEMPLATES = {
    "postgresql": """### PostgreSQL Mutation Seed Template
- Start from an already executable seed and expand one existing structure rather than rewriting everything.
- Best mutation shapes:
  1. add `LATERAL` or correlated filtering to an existing query
  2. add `DISTINCT ON` or window ordering to a seeded `SELECT`
  3. wrap the seed in `WITH RECURSIVE` or a `GROUPING SETS`/`ROLLUP`/`CUBE` clause
  4. attach a `jsonb` predicate, containment check, or `RETURNING` tail
- If mutating a rule named `Lateral Join Ladder`, preserve the join skeleton and add one correlated subquery or one extra `LATERAL` branch.
- If mutating a rule named `Distinct On And Window`, keep the `DISTINCT ON` prefix and add an `ORDER BY` + window expression.
- If mutating a rule named `Recursive Jsonb Walk`, keep the recursive CTE and add one jsonb predicate or array expansion.
- If mutating a rule named `Grouping Sets Tree`, keep the grouped shape and expand with one more grouping set or a `FILTER` clause.
- Prefer preserving the original seed shape while making it deeper.""",
    "duckdb": """### DuckDB Mutation Seed Template
- Start from an already executable seed and expand one existing structure rather than rewriting everything.
- Best mutation shapes:
  1. attach `QUALIFY` to a windowed query
  2. wrap a subquery with `PIVOT`/`UNPIVOT`
  3. add `LATERAL`-style correlation, `UNNEST`, or `WITH RECURSIVE`
  4. extend with `MACRO`, `range`, or `generate_series`
- If mutating a rule named `Lateral Correlated Pipeline`, keep the correlation and add a second derived table or one `JOIN`.
- If mutating a rule named `Recursive Container Query`, keep the recursive spine and expand with `LIST`/`STRUCT` or `UNNEST`.
- If mutating a rule named `Pivot Window Chain`, keep the pivot shape and add a window output or `QUALIFY` filter.
- If mutating a rule named `Macro And Series Expansion`, keep the macro or series generator and add a filter or ordering clause.
- If the mutation touches bitwise logic, rewrite it with DuckDB-safe operators `&`, `|`, `^`, `~`, `<<`, `>>` only.
- If the mutation touches lambdas, rewrite it with the new `lambda x: ...` or `lambda x, i: ...` form only.
- If the mutation touches STRUCT output, rewrite it as `STRUCT_PACK` with named fields.
- If the mutation touches PIVOT, keep the source subquery unqualified and only widen the projected columns or filter branch.
- Prefer preserving the original seed shape while making it more transformation-heavy.""",
    "sqlite": """### SQLite Mutation Seed Template
- Start from an already executable seed and expand one existing structure rather than rewriting everything.
- Best mutation shapes:
  1. add a correlated subquery or `EXISTS` filter to an existing query
  2. wrap the seed in `WITH RECURSIVE` plus a join/filter branch
  3. expand with `json_each`/`json_tree` and a predicate branch
  4. convert a simple query into a compound select with `ORDER BY` or `EXPLAIN QUERY PLAN`
- If mutating a rule named `Recursive Join Ladder`, preserve the recursive CTE and add one join hop or one depth filter.
- If mutating a rule named `JSON Recursive Filter`, keep the JSON traversal and add `EXISTS`, `IN`, or one recursive wrapper.
- If mutating a rule named `Compound Select With Window`, keep the compound query and add a window frame or ordering clause.
- If mutating a rule named `Correlated Aggregate Ladder`, preserve the correlation and add one `HAVING` or `ORDER BY` branch.
- If mutating a rule named `Explain And Predicate Chain`, keep `EXPLAIN QUERY PLAN` and widen the predicate chain with `AND`/`EXISTS`/subquery nesting.
- Prefer preserving the original seed shape while making it deeper and more branch-visible.""",
}


def model_tier_for(model_name: str) -> str:
    """Map an LLM name to the project model tier used by prompts and heuristics."""

    name = (model_name or "").lower()
    normalized = re.sub(r"[^a-z0-9]+", "", name)

    # Explicitly support the four open-source models selected for the project.
    if "qwen257b" in normalized or "llama318b" in normalized:
        return "compact"
    if "qwen2514b" in normalized:
        return "balanced"
    if "qwen2532b" in normalized:
        return "strong"

    # Backward-compatible fallback for other model families.
    if any(k in name for k in ("7b", "8b", "mini", "small", "lite")):
        return "compact"
    if any(k in name for k in ("14b",)):
        return "balanced"
    if any(k in name for k in ("32b", "qwen-max", "gpt-4", "gpt-4o", "claude", "gemini")):
        return "strong"
    return "balanced"


def llm_model_guidance_for(dbms_type: str, model_name: str) -> str:
    dbms = (dbms_type or "").lower()
    tier = model_tier_for(model_name)

    if tier == "compact":
        intro = (
            "### Model Guidance (Compact Model)\n"
            "- This profile is intended for Qwen2.5-7B and Llama3.1-8B.\n"
            "- Keep the SQL concise, executable, and structurally focused.\n"
            "- Prefer one clear structural expansion at a time; avoid stacking too many nested constructs."
        )
    elif tier == "strong":
        intro = (
            "### Model Guidance (Strong Model)\n"
            "- This profile is intended for Qwen2.5-32B and similarly capable models.\n"
            "- You can safely compose two complementary structures in query-style regions.\n"
            "- Prefer DBMS-native constructs that deepen planner/binder/executor coverage without sacrificing executability."
        )
    else:
        intro = (
            "### Model Guidance (Balanced Model)\n"
            "- This profile is intended for Qwen2.5-14B.\n"
            "- Keep the script executable first, but add at least one meaningful structural expansion in query-style regions.\n"
            "- Avoid turning the seed into a flat template."
        )

    if dbms == "postgresql":
        detail = "- For PostgreSQL, favor `LATERAL`, `DISTINCT ON`, `WITH RECURSIVE`, `RETURNING`, `FILTER`, arrays, `jsonb`, and range/full-text paths when they fit the selected region."
    elif dbms == "duckdb":
        detail = "- For DuckDB, favor `QUALIFY`, `PIVOT`/`UNPIVOT`, `MACRO`, `RANGE`/`GENERATE_SERIES`, and `LIST`/`STRUCT`/`MAP` paths when they fit the selected region."
    elif dbms == "sqlite":
        detail = (
            "- For SQLite, favor `WITH RECURSIVE`, `EXPLAIN`, `EXPLAIN QUERY PLAN`, "
            "`json_each`/`json_tree`, joins, `UNION`/`INTERSECT`/`EXCEPT`, window functions, "
            "`GLOB`, `LIKE`, and date/time expressions when they fit the selected region."
        )
    else:
        detail = "- Prefer DBMS-native syntax that increases branch diversity while keeping the statement executable."

    return f"{intro}\n{detail}"


GUIDED_GENERATION_PROMPT = """### Role Definition
You are a senior Database Management System (DBMS) fuzzing expert and SQL syntax specialist. Your core task is to generate high-quality, syntactically correct, and semantically rich SQL test cases based on given functional partitions and syntactic features to uncover potential defects in the target database and improve code coverage.

### Context & Constraints
- **Target DBMS**: {target_dbms}
- **Strict Compliance**: You must strictly adhere to the SQL dialect, syntax rules, and built-in function specifications unique to {target_dbms}.
- **Output Format**: Output ONLY the raw SQL statement text. Markdown formatting (e.g., ```sql), additional explanations, or irrelevant text are strictly prohibited to ensure the output can be directly parsed and executed by automated scripts.

{execution_requirements}

{dbms_style_guidance}

{dbms_region_guidance}

{model_guidance}

{seed_template_guidance}

### Feature Guidance (Current Target Partition)
Ensure the generated SQL statement clearly covers the following selected functional and syntactic feature paths:
- **Functional Region**: {functional_region}
- **Syntactic Subregion**: {syntactic_subregion}
- **Composite Features**: {composite_features}

- If composite features are provided, prioritize incorporating them into the core query structure.
- Prefer a structurally rich, self-contained seed that can reach deeper planner/executor paths while still executing successfully.
- Avoid generating only a shallow one-clause template when a deeper combination remains valid.
- Prefer DBMS-native constructs that are both executable and capable of reaching non-trivial planner, binder, or executor paths.
- For DDL-style regions, stay conservative and keep the seed executable; for query-style regions, allow richer compositions such as joins, recursion, windowing, and JSON/container operations.

### Historical Error Feedback (Negative Constraints)
Below are historical syntax errors and invalid patterns captured from previous executions and stored in the memory module. You **must** learn from these lessons and strictly avoid repeating these errors in the current generation:
{error_memory_list}

### Generation Task
Based on the positive requirements from [Feature Guidance] and strictly avoiding the negative constraints from [Historical Error Feedback], please generate one logically valid SQL test case that complies with the target DBMS specifications and is ready for immediate execution.

The SQL must be self-contained: include all DDL/DML needed so the script succeeds on first run without missing relations or schemas.

If composite hints are present, fold them into the seed so the initial test case is closer to a high-quality, mutation-ready input rather than a shallow syntax sample.
If the selected region is DDL-like (create/view/index/alter/maintenance), keep the structure simple and correct; if it is query-like, prefer a deeper composition that still remains executable.

Your SQL statement:
"""


SIMPLE_GENERATION_PROMPT = """### Role Definition
You are a senior Database Management System (DBMS) fuzzing expert and SQL syntax specialist.

### Context & Constraints
- **Target DBMS**: {target_dbms}
- **Strict Compliance**: You must strictly adhere to the SQL dialect, syntax rules, and built-in function specifications unique to {target_dbms}.
- **Output Format**: Output ONLY the raw SQL statement text. Markdown formatting (e.g., ```sql), additional explanations, or irrelevant text are strictly prohibited.

{execution_requirements}

{dbms_style_guidance}

{dbms_region_guidance}

{model_guidance}

{seed_template_guidance}

### Historical Error Feedback (Negative Constraints)
Avoid the following previously observed failure patterns:
{error_memory_list}

### Generation Task
Generate one logically valid SQL test case that is self-contained and executable on a fresh database.

Your SQL statement:
"""


def execution_requirements_for(dbms_type: str) -> str:
    return DBMS_EXECUTION_REQUIREMENTS.get(
        (dbms_type or "").lower(),
        DEFAULT_EXECUTION_REQUIREMENTS,
    )


def dbms_style_guidance_for(dbms_type: str) -> str:
    return DBMS_SQL_STYLE_GUIDANCE.get((dbms_type or "").lower(), "")


def dbms_region_guidance_for(dbms_type: str) -> str:
    return DBMS_REGION_GUIDANCE.get((dbms_type or "").lower(), "")


def dbms_mutation_guidance_for(dbms_type: str) -> str:
    return DBMS_MUTATION_GUIDANCE.get((dbms_type or "").lower(), "")


def dbms_seed_template_for(dbms_type: str) -> str:
    return DBMS_SEED_TEMPLATES.get((dbms_type or "").lower(), "")


def dbms_generation_seed_template_for(dbms_type: str) -> str:
    return DBMS_GENERATION_SEED_TEMPLATES.get((dbms_type or "").lower(), "")


def dbms_mutation_seed_template_for(dbms_type: str) -> str:
    return DBMS_MUTATION_SEED_TEMPLATES.get((dbms_type or "").lower(), "")


MUTATION_PROMPT = """You are a senior DBMS fuzzing expert. Mutate the given SQL to explore new execution paths in {target_dbms}.

### Mutation rule to apply (exactly one rule from the project rule library)
{mutation_direction}

{execution_requirements}

{dbms_style_guidance}

{dbms_region_guidance}

{model_guidance}

{dbms_mutation_guidance}

{seed_template_guidance}

### Historical Error Feedback (avoid these patterns)
{error_memory_list}

### Output rules
- Output ONLY raw SQL. No markdown, no comments outside SQL, no preamble or postamble.
- If the original SQL is incomplete or previously failed, **repair it** into a complete executable script first, then apply the mutation rule.
- Preserve {target_dbms} dialect and executable structure (DDL → DML → DQL as appropriate).
- Keep the script self-contained: do not reference tables/objects that are not created in the same script.
- Before using a column, make sure it exists in the script's `CREATE TABLE` statements; if needed, repair the table schema first.
- Prefer stable table names `t1`, `t2`, and `t3` for mutation output so rule examples can be applied without missing-column errors.
- Apply every listed mutation rule with concrete syntax changes; do not skip rules.

### Original SQL
{original_sql}

Your mutated SQL:
"""


SIMPLE_MUTATION_PROMPT = """You are a senior DBMS fuzzing expert.

Mutate the given SQL in a small, executable way to explore new execution paths in {target_dbms}.

### Requirements
{execution_requirements}

{dbms_style_guidance}

{dbms_region_guidance}

{model_guidance}

{dbms_mutation_guidance}

{seed_template_guidance}

### Historical Error Feedback (avoid these patterns)
{error_memory_list}

### Output rules
- Output ONLY raw SQL. No markdown, no comments outside SQL, no preamble or postamble.
- Keep the script self-contained and executable.
- Prefer a small but meaningful syntactic variation over a rewrite.

### Original SQL
{original_sql}

Your mutated SQL:
"""
