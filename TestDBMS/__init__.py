"""TestDBMS - DBMS fuzzing framework based on LLM and MCTS

This framework tests DBMS through:
1. SQL query generator based on external knowledge - uses DBMS documentation and few-shot prompting
2. SQL mutator based on MCTS - achieves deep code path exploration through 5 mutation rules

Supported DBMS: SQLite, MySQL, PostgreSQL, DuckDB
"""

__version__ = "1.0.0"
__author__ = "TestDBMS Team"

__all__ = ["__version__"]

