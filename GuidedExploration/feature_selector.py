"""Region-locked exploration: pick one functional partition, then walk syntactic subregions."""
from __future__ import annotations

import random
from dataclasses import dataclass
from math import log1p
from typing import Dict, List, Optional, Tuple

from .feature_extractor import (
    build_taxonomy_from_documentation,
    resolve_doc_folder,
    split_taxonomy_by_kind,
    taxonomy_stats,
)
from .feature_taxonomy import (
    COMPOSITE_HINTS_AGG,
    COMPOSITE_HINTS_CTE,
    COMPOSITE_HINTS_DML,
    COMPOSITE_HINTS_JOIN,
    COMPOSITE_HINTS_JSON,
    COMPOSITE_HINTS_SUBQUERY,
    FunctionalRegion,
    SyntacticSubregion,
)


@dataclass
class GuidedSelection:
    functional_region: str
    functional_name: str
    document_chapter: str
    syntactic_subregion: str
    syntax_path_example: str
    reference_sql: str
    composite_features: List[str]
    partition_kind: str = "common"


class GuidedFeatureSelector:
    """Step 1–2: random functional region at phase start, then explore its syntactic subregions."""

    def __init__(
        self,
        dbms_type: str,
        doc_folder: Optional[str] = None,
        taxonomy: Optional[List[FunctionalRegion]] = None,
        selection_mode: str = "guided",
        composite_probability: float = 0.8,
        specific_partition_probability: float = 0.5,
        rotate_region_after_cycle: bool = True,
    ):
        self.dbms_type = dbms_type.lower()
        self.selection_mode = (selection_mode or "guided").lower()
        self.composite_probability = composite_probability
        self.specific_partition_probability = specific_partition_probability
        self.rotate_region_after_cycle = rotate_region_after_cycle

        if taxonomy is not None:
            self.taxonomy = taxonomy
            self.doc_folder = doc_folder or ""
        else:
            if not doc_folder:
                raise ValueError(
                    "doc_folder is required. Set target.documentation_folder in config."
                )
            self.doc_folder = resolve_doc_folder(doc_folder)
            self.taxonomy = build_taxonomy_from_documentation(self.doc_folder, self.dbms_type)

        if not self.taxonomy:
            raise ValueError(f"Empty taxonomy for DBMS: {dbms_type}")

        self.common_regions, self.specific_regions = split_taxonomy_by_kind(self.taxonomy)
        if not self.common_regions:
            self.common_regions = list(self.taxonomy)

        self.current_region: Optional[FunctionalRegion] = None
        self.current_kind: str = "common"
        self._subregion_order: List[int] = []
        self._cycle_count = 0
        self._feedback: Dict[Tuple[str, str], Dict[str, float]] = {}
        self._region_round_robin: List[FunctionalRegion] = []
        self._region_rr_index: int = 0

        stats = taxonomy_stats(self.taxonomy)
        print(
            f"GuidedExploration [{self.dbms_type}]: "
            f"{stats['functional_regions']} functional regions, "
            f"{stats['syntactic_subregions']} syntactic patterns "
            f"({stats['subregions_with_doc_sql']} with doc SQL) | "
            f"common={stats['common_regions']} specific={stats['specific_regions']} | "
            f"docs={self.doc_folder}"
        )

    def begin_generation_phase(self) -> FunctionalRegion:
        """Randomly pick the initial functional partition for this run (step 2)."""
        if self.selection_mode == "random":
            self.current_region = None
            self.current_kind = "common"
            self._subregion_order = []
            self._cycle_count = 0
            return random.choice(self.taxonomy)
        if self.selection_mode == "interleaved":
            self._prepare_round_robin_regions()
            self.current_region = None
            self.current_kind = "common"
            self._subregion_order = []
            self._cycle_count = 0
            return self._region_round_robin[0] if self._region_round_robin else random.choice(self.taxonomy)
        return self._enter_new_region()

    def select(self) -> GuidedSelection:
        if self.selection_mode == "simple":
            region = random.choice(self.taxonomy)
            sub = random.choice(region.subregions)
            return GuidedSelection(
                functional_region=region.name,
                functional_name=region.functional_name,
                document_chapter=region.document_chapter,
                syntactic_subregion=sub.name,
                syntax_path_example=sub.syntax_path_example,
                reference_sql=sub.reference_sql,
                composite_features=[],
                partition_kind=region.partition_kind,
            )

        if self.selection_mode == "random":
            region = random.choice(self.taxonomy)
            sub = random.choice(region.subregions)
            composite = self._maybe_composite_hints(region, sub)
            return GuidedSelection(
                functional_region=region.name,
                functional_name=region.functional_name,
                document_chapter=region.document_chapter,
                syntactic_subregion=sub.name,
                syntax_path_example=sub.syntax_path_example,
                reference_sql=sub.reference_sql,
                composite_features=composite,
                partition_kind=region.partition_kind,
            )

        if self.selection_mode == "interleaved":
            region = self._next_round_robin_region()
            sub = self._next_subregion_for_region(region)
            composite = self._maybe_composite_hints(region, sub)
            return GuidedSelection(
                functional_region=region.name,
                functional_name=region.functional_name,
                document_chapter=region.document_chapter,
                syntactic_subregion=sub.name,
                syntax_path_example=sub.syntax_path_example,
                reference_sql=sub.reference_sql,
                composite_features=composite,
                partition_kind=region.partition_kind,
            )

        if self.current_region is None:
            self._enter_new_region()

        if not self._subregion_order:
            if self.rotate_region_after_cycle and self._cycle_count > 0:
                self._enter_new_region()
            else:
                self._reshuffle_subregions()

        idx = self._subregion_order.pop(0)
        sub: SyntacticSubregion = self.current_region.subregions[idx]
        composite = self._maybe_composite_hints(self.current_region, sub)

        if not self._subregion_order:
            self._cycle_count += 1

        return GuidedSelection(
            functional_region=self.current_region.name,
            functional_name=self.current_region.functional_name,
            document_chapter=self.current_region.document_chapter,
            syntactic_subregion=sub.name,
            syntax_path_example=sub.syntax_path_example,
            reference_sql=sub.reference_sql,
            composite_features=composite,
            partition_kind=self.current_kind,
        )

    def record_feedback(
        self,
        selection: GuidedSelection,
        *,
        is_safe: bool,
        coverage_delta: float = 0.0,
        error_msg: str = "",
    ) -> None:
        """Feed execution and coverage results back into future partition choices."""
        if not selection:
            return
        key = (selection.functional_region, selection.syntactic_subregion)
        stats = self._feedback.setdefault(
            key,
            {"attempts": 0.0, "safe": 0.0, "gain": 0.0, "penalty": 1.0},
        )
        stats["attempts"] += 1.0
        if is_safe:
            stats["safe"] += 1.0
            stats["gain"] += max(0.0, float(coverage_delta))
            stats["penalty"] = min(1.35, stats["penalty"] * 1.04)
            return

        msg = (error_msg or "").lower()
        if any(term in msg for term in ("syntax", "parse", "parser", "near ")):
            stats["penalty"] *= 0.82
        else:
            stats["penalty"] *= 0.92
        stats["penalty"] = max(0.12, stats["penalty"])

    def _pick_region_pool(self) -> tuple[List[FunctionalRegion], str]:
        if (
            self.specific_regions
            and random.random() < self.specific_partition_probability
        ):
            return self.specific_regions, "specific"
        return self.common_regions, "common"

    def _enter_new_region(self) -> FunctionalRegion:
        pool, kind = self._pick_region_pool()
        self.current_kind = kind
        self.current_region = self._weighted_region_choice(pool)
        self._reshuffle_subregions()
        self._cycle_count = 0
        print(
            f"  → Active functional region: [{kind}] "
            f"{self.current_region.functional_name} "
            f"({len(self.current_region.subregions)} syntactic patterns)"
        )
        return self.current_region

    def _reshuffle_subregions(self) -> None:
        n = len(self.current_region.subregions)
        remaining = list(range(n))
        self._subregion_order = []
        while remaining:
            weights = [self._subregion_weight(self.current_region, idx) for idx in remaining]
            idx = random.choices(remaining, weights=weights, k=1)[0]
            self._subregion_order.append(idx)
            remaining.remove(idx)

    def _weighted_region_choice(self, pool: List[FunctionalRegion]) -> FunctionalRegion:
        if not pool:
            raise ValueError("Region pool is empty")
        weights = [self._region_weight(region) for region in pool]
        return random.choices(pool, weights=weights, k=1)[0]

    def _region_weight(self, region: FunctionalRegion) -> float:
        text = (
            region.name
            + " "
            + region.functional_name
            + " "
            + region.document_chapter
            + " "
            + " ".join(sub.name + " " + sub.syntax_path_example for sub in region.subregions)
        ).lower()

        weight = 1.0
        if self.dbms_type == "sqlite":
            if any(
                k in text
                for k in (
                    "join",
                    "group by",
                    "having",
                    "subquery",
                    "with",
                    "recursive",
                    "json",
                    "explain",
                    "explain query plan",
                    "exists",
                    "order by",
                    "union",
                    "intersect",
                    "except",
                    "window",
                    "partition by",
                )
            ):
                weight += 3.8
            if any(
                k in text
                for k in (
                    "where",
                    "date",
                    "time",
                    "glob",
                    "like",
                    "substr",
                    "strftime",
                    "cast",
                )
            ):
                weight += 0.3
            if any(
                k in text
                for k in (
                    "vacuum",
                    "pragma",
                    "transaction",
                    "autoincrement",
                    "view",
                    "alter table",
                    "create database",
                )
            ):
                weight -= 2.0
        elif self.dbms_type == "postgresql":
            if any(
                k in text
                for k in (
                    "join",
                    "group by",
                    "having",
                    "subquery",
                    "with",
                    "recursive",
                    "window",
                    "json",
                    "jsonb",
                    "array",
                    "range",
                    "full text",
                )
            ):
                weight += 2.3
            if any(k in text for k in ("create view", "drop", "alter table", "sequence", "maintenance")):
                weight -= 0.8
        elif self.dbms_type == "duckdb":
            if any(
                k in text
                for k in (
                    "join",
                    "aggregate",
                    "window",
                    "cte",
                    "macro",
                    "json",
                    "list",
                    "struct",
                    "map",
                    "asof",
                    "pivot",
                    "unpivot",
                    "range",
                    "generate_series",
                )
            ):
                weight += 2.3
            if any(k in text for k in ("create view", "alter table", "drop", "maintenance", "table setup")):
                weight -= 0.8
        else:
            if any(k in text for k in ("join", "group", "where", "subquery", "window", "cte", "json")):
                weight += 1.5

        if region.partition_kind == "specific":
            weight += 0.5

        weight += min(0.6, len(region.subregions) / 50.0)
        weight *= self._region_feedback_factor(region)
        return max(0.1, weight)

    def _region_feedback_factor(self, region: FunctionalRegion) -> float:
        stats = [
            value
            for (region_name, _sub_name), value in self._feedback.items()
            if region_name == region.name
        ]
        if not stats:
            return 1.0
        attempts = sum(s["attempts"] for s in stats)
        safe = sum(s["safe"] for s in stats)
        gain = sum(s["gain"] for s in stats)
        penalty = sum(s["penalty"] for s in stats) / max(1, len(stats))
        success_rate = (safe + 1.0) / (attempts + 2.0)
        avg_gain = gain / max(1.0, safe)
        return max(0.15, penalty * (0.70 + success_rate + min(1.2, log1p(avg_gain))))

    def _subregion_weight(self, region: FunctionalRegion, idx: int) -> float:
        sub = region.subregions[idx]
        base = 1.0
        if sub.reference_sql:
            base += 0.2
        stats = self._feedback.get((region.name, sub.name))
        if not stats:
            return base
        success_rate = (stats["safe"] + 1.0) / (stats["attempts"] + 2.0)
        avg_gain = stats["gain"] / max(1.0, stats["safe"])
        feedback = stats["penalty"] * (0.65 + success_rate + min(1.0, log1p(avg_gain)))
        return max(0.08, base * feedback)

    def _prepare_round_robin_regions(self) -> None:
        pool = list(self.taxonomy)
        if not pool:
            self._region_round_robin = []
            self._region_rr_index = 0
            return
        weights = [self._region_weight(region) for region in pool]
        ordered: List[FunctionalRegion] = []
        remaining = list(range(len(pool)))
        while remaining:
            idx = random.choices(remaining, weights=[weights[i] for i in remaining], k=1)[0]
            ordered.append(pool[idx])
            remaining.remove(idx)
        self._region_round_robin = ordered
        self._region_rr_index = 0

    def _next_round_robin_region(self) -> FunctionalRegion:
        if not self._region_round_robin:
            self._prepare_round_robin_regions()
        if not self._region_round_robin:
            return random.choice(self.taxonomy)
        region = self._region_round_robin[self._region_rr_index % len(self._region_round_robin)]
        self._region_rr_index += 1
        return region

    def _next_subregion_for_region(self, region: FunctionalRegion) -> SyntacticSubregion:
        n = len(region.subregions)
        if n <= 1:
            return region.subregions[0]
        weighted: List[Tuple[int, float]] = [
            (idx, self._subregion_weight(region, idx))
            for idx in range(n)
        ]
        weighted.sort(key=lambda item: item[1], reverse=True)
        top_k = min(3, len(weighted))
        idx = random.choice([item[0] for item in weighted[:top_k]])
        return region.subregions[idx]

    def _maybe_composite_hints(
        self, region: FunctionalRegion, sub: SyntacticSubregion
    ) -> List[str]:
        hints: List[str] = []
        text = (
            region.functional_name
            + " "
            + sub.name
            + " "
            + sub.syntax_path_example
            + " "
            + (sub.reference_sql or "")
        ).lower()

        composite_probability = self._composite_probability_for(region, sub, text)
        if random.random() > composite_probability:
            return hints

        if any(k in text for k in ("json", "jsonb", "list", "struct", "map")):
            hints.append(random.choice(COMPOSITE_HINTS_JSON))
            hints.append(random.choice(COMPOSITE_HINTS_AGG))
        elif any(k in text for k in ("string", "like", "glob", "regexp", "regex", "case")):
            hints.append(random.choice(COMPOSITE_HINTS_AGG))
            hints.append(random.choice(COMPOSITE_HINTS_JOIN))
        elif "join" in text:
            hints.append(random.choice(COMPOSITE_HINTS_SUBQUERY))
            hints.append(random.choice(COMPOSITE_HINTS_AGG))
        elif any(k in text for k in ("group", "aggregat", "window", "over (")):
            hints.append(random.choice(COMPOSITE_HINTS_JOIN))
            hints.append(random.choice(COMPOSITE_HINTS_SUBQUERY))
        elif any(k in text for k in ("with ", "recursive", "cte")):
            hints.append(random.choice(COMPOSITE_HINTS_JOIN))
            hints.append(random.choice(COMPOSITE_HINTS_DML))
        elif any(k in text for k in ("insert", "update", "delete", "upsert", "returning")):
            hints.append(random.choice(COMPOSITE_HINTS_CTE))
            hints.append(random.choice(COMPOSITE_HINTS_SUBQUERY))
        elif any(k in text for k in ("create", "alter", "index", "view", "table")):
            hints.append(random.choice(COMPOSITE_HINTS_DML))
            hints.append(random.choice(COMPOSITE_HINTS_SUBQUERY))
        else:
            hints.append(random.choice(COMPOSITE_HINTS_SUBQUERY))
            hints.append(random.choice(COMPOSITE_HINTS_CTE))

        # Encourage one extra structural layer so initial seeds are less likely to stay shallow.
        if len(hints) < 3:
            if any(k in text for k in ("join", "group", "window", "over (", "cte", "recursive")):
                hints.append(random.choice(COMPOSITE_HINTS_AGG))
            elif any(k in text for k in ("json", "jsonb", "list", "struct", "map")):
                hints.append(random.choice(COMPOSITE_HINTS_CTE))
            else:
                hints.append(random.choice(COMPOSITE_HINTS_JOIN))
        return hints

    def _composite_probability_for(
        self, region: FunctionalRegion, sub: SyntacticSubregion, text: str
    ) -> float:
        base = self.composite_probability
        region_name = (region.functional_name or region.name or "").lower()
        sub_name = (sub.name or "").lower()

        query_markers = (
            "select",
            "query",
            "where",
            "join",
            "group by",
            "having",
            "window",
            "cte",
            "with",
            "json",
            "subquery",
        )
        ddl_markers = (
            "create",
            "alter",
            "drop",
            "view",
            "table",
            "index",
            "schema",
            "column",
            "constraint",
            "autoincrement",
        )

        if any(k in region_name or k in sub_name or k in text for k in query_markers):
            if any(k in region_name or k in sub_name or k in text for k in ("json", "cte", "with", "join", "window")):
                return min(0.95, base + 0.15)
            return min(0.9, base + 0.08)

        if any(k in region_name or k in sub_name or k in text for k in ddl_markers):
            if self.dbms_type == "sqlite":
                return max(0.12, base * 0.35)
            return max(0.18, base * 0.55)

        if any(k in region_name or k in sub_name or k in text for k in ("view", "autoincrement", "pragma", "trigger")):
            if self.dbms_type == "sqlite":
                return max(0.10, base * 0.22)
            return max(0.12, base * 0.4)

        return base
