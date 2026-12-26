"""Data types for documentation-derived functional / syntactic partitions."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence, Tuple

SUPPORTED_DBMS = frozenset({"duckdb", "sqlite", "postgresql"})


@dataclass(frozen=True)
class SyntacticSubregion:
    """Syntax pattern under a functional region (documentation ``###`` heading)."""

    name: str
    syntax_path_example: str
    reference_sql: str = ""


@dataclass(frozen=True)
class FunctionalRegion:
    """Functional partition (documentation ``##`` section)."""

    name: str
    functional_name: str
    document_chapter: str
    subregions: Sequence[SyntacticSubregion]
    partition_kind: str = "common"
    source_file: str = ""


COMPOSITE_HINTS_AGG: Tuple[str, ...] = (
    "Also combine at least one aggregate (COUNT/SUM/AVG) or a GROUP BY fragment "
    "that remains consistent with the query.",
    "Add a secondary aggregation or a grouped subquery that feeds the main SELECT.",
)
COMPOSITE_HINTS_JOIN: Tuple[str, ...] = (
    "Also incorporate an additional join (LEFT, INNER, or FULL where supported) to a helper table.",
    "Stress join predicates with range, NULL-safe, and equality comparisons.",
)
COMPOSITE_HINTS_SUBQUERY: Tuple[str, ...] = (
    "Also nest a correlated EXISTS, IN, or scalar subquery tied to the outer FROM list.",
)
COMPOSITE_HINTS_CTE: Tuple[str, ...] = (
    "Also wrap part of the logic in a WITH clause (recursive if appropriate for the DBMS).",
)
COMPOSITE_HINTS_JSON: Tuple[str, ...] = (
    "Also exercise JSON extraction or construction native to the target DBMS.",
)
COMPOSITE_HINTS_DML: Tuple[str, ...] = (
    "Also include INSERT/UPDATE/DELETE (with UPSERT/RETURNING if supported) before the main query.",
)
