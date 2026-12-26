"""Adaptive rule-guided mutation helpers."""
from __future__ import annotations

import random
from dataclasses import dataclass
from math import log1p
from typing import Dict, List, Sequence

from TestDBMS.mutator.mutation_rules import get_rules_for_dbms


@dataclass(frozen=True)
class MutationDirection:
    """One mutation step built from one or more DBMS mutation rules."""

    key: str
    instruction: str
    category: str = ""
    rule_names: tuple = ()


def format_rule_block(rule: Dict, max_examples: int = 3) -> str:
    """Format a single rule (name, description, examples) for the LLM prompt."""
    lines = [
        f"Rule [{rule.get('category', '?')}] {rule['name']} (id: {rule['id']})",
        f"Description: {rule['description']}",
    ]
    for ex in (rule.get("examples") or [])[:max_examples]:
        lines.append(f"  Example: {ex}")
    return "\n".join(lines)


def direction_from_rules(
    rules: Sequence[Dict],
    *,
    max_examples: int = 3,
) -> MutationDirection:
    """Build a MutationDirection from one or more rule dicts."""
    if not rules:
        return MutationDirection(
            key="none",
            instruction="Apply a small syntactic mutation that keeps the SQL executable.",
            category="",
            rule_names=(),
        )

    blocks = [format_rule_block(r, max_examples=max_examples) for r in rules]
    categories = {r.get("category", "") for r in rules}
    category = categories.pop() if len(categories) == 1 else "MIXED"

    if len(rules) == 1:
        header = (
            "Apply the following mutation rule to the original SQL. "
            "Keep DDL -> DML -> DQL structure and ensure the result is executable.\n\n"
        )
        key = rules[0]["id"]
        names = (rules[0]["name"],)
    else:
        header = (
            f"Apply ALL {len(rules)} mutation rules below to the original SQL. "
            "Each rule must be reflected with concrete syntax changes. "
            "Keep the script executable end-to-end.\n\n"
        )
        key = "+".join(r["id"] for r in rules)
        names = tuple(r["name"] for r in rules)

    return MutationDirection(
        key=key,
        instruction=header + "\n\n".join(blocks),
        category=category,
        rule_names=names,
    )


def build_directions_from_rules(
    dbms_type: str,
    *,
    max_examples: int = 3,
    shuffle: bool = True,
) -> List[MutationDirection]:
    """One direction per rule in the DBMS rule set."""
    _, _, _, all_rules, _ = get_rules_for_dbms(dbms_type)
    rules = list(all_rules.values())
    if shuffle:
        random.shuffle(rules)
    return [direction_from_rules([r], max_examples=max_examples) for r in rules]


@dataclass
class MutationSeed:
    """A SQL seed in phase-2 mutation (initial or derived mutant)."""

    seed_id: str
    sql: str
    source_path: str
    last_safe_sql: str
    generation: int = 0
    avg_gain: float = 0.0


@dataclass
class RuleStats:
    """Online performance estimate for one mutation rule."""

    rule_id: str
    attempts: int = 0
    safe_count: int = 0
    total_coverage_gain: float = 0.0
    penalty: float = 1.0

    def update(self, *, is_safe: bool, coverage_gain: float = 0.0, new_branches: float = 0.0) -> None:
        self.attempts += 1
        if is_safe:
            self.safe_count += 1
            gain = coverage_gain if coverage_gain else new_branches
            self.total_coverage_gain += max(0.0, float(gain))

    def credit_coverage_gain(self, gain: float) -> None:
        self.total_coverage_gain += max(0.0, float(gain))

    @property
    def success_rate(self) -> float:
        # Beta(1, 1) smoothing prevents new rules from being over-penalized.
        return (self.safe_count + 1.0) / (self.attempts + 2.0)

    @property
    def avg_coverage_gain(self) -> float:
        if self.safe_count <= 0:
            return 0.0
        return self.total_coverage_gain / self.safe_count

    def score(self, *, max_branch_bonus: float = 2.0) -> float:
        coverage_bonus = min(max_branch_bonus, log1p(self.avg_coverage_gain))
        return max(0.05, (0.5 + self.success_rate + coverage_bonus) * self.penalty)

    def penalize_for_error(
        self,
        error_msg: str = "",
        *,
        syntax_decay: float = 0.85,
        other_decay: float = 0.95,
        infrastructure_decay: float = 0.98,
        semantic_decay: float = 0.82,
        unsupported_decay: float = 0.72,
        penalty_floor: float = 0.05,
    ) -> None:
        msg = (error_msg or "").lower()
        if any(term in msg for term in ("connection refused", "could not connect", "timeout")):
            self.penalty *= infrastructure_decay
        elif any(
            term in msg
            for term in (
                "unsupported xml feature",
                "requires the server to be built with libxml support",
                "no default operator class",
                "permission denied",
                "must be superuser",
            )
        ):
            self.penalty *= unsupported_decay
        elif any(term in msg for term in ("syntax", "parser", "parse error")):
            self.penalty *= syntax_decay
        elif any(
            term in msg
            for term in (
                "must appear in the group by clause",
                "window functions are not allowed in having",
                "aggregate function calls cannot be nested",
                "operator does not exist",
                "column reference",
                "does not exist",
                "ambiguous",
                "invalid input syntax",
            )
        ):
            self.penalty *= semantic_decay
        else:
            self.penalty *= other_decay
        self.penalty = max(penalty_floor, self.penalty)


class MutationRulePool:
    """All DBMS mutation rules; one rule is sampled per LLM call in phase 2."""

    def __init__(self, dbms_type: str, *, shuffle: bool = True):
        _, _, _, all_rules, _ = get_rules_for_dbms(dbms_type)
        self.rules_by_id: Dict[str, Dict] = dict(all_rules)
        self.rule_ids: List[str] = list(all_rules.keys())
        if shuffle:
            random.shuffle(self.rule_ids)

    def _static_rule_weight(self, rule_id: str) -> float:
        rule = self.rules_by_id.get(rule_id, {})
        text = " ".join(
            str(rule.get(k, "")) for k in ("id", "name", "description", "category")
        ).lower()
        weight = 1.0
        if any(
            term in text
            for term in (
                "recursive",
                "json",
                "jsonb",
                "lateral",
                "window",
                "full text",
                "tsquery",
                "tsvector",
                "headline",
                "partition",
                "merge",
                "multirange",
                "range",
                "pivot",
                "unpivot",
                "qualify",
                "grouping sets",
                "compound",
                "correlated",
                "explain query plan",
                "macro",
                "series",
                "container",
                "list",
                "struct",
                "map",
                "unnest",
                "lambda",
                "union by name",
                "from first",
                "recursive unnest",
                "explain analyze",
                "semi",
                "anti",
                "enum",
                "prepare",
                "execute",
                "deallocate",
                "positional",
                "view",
                "columns",
                "exists",
                "case",
                "when",
                "union",
                "intersect",
                "except",
                "having",
                "cte",
                "subquery",
                "join",
                "outer join",
            )
        ):
            weight *= 2.8
        if any(term in text for term in ("xmltable", "xpath", " xml ", "permission", "revoke", "grant", "create database", "drop database")):
            weight *= 0.35
        if any(term in text for term in ("vacuum", "default keyword", "add column")):
            weight *= 0.55
        if rule_id.rsplit("_", 1)[-1].isdigit() and int(rule_id.rsplit("_", 1)[-1]) >= 51:
            weight *= 2.0
        return weight

    def initial_stats(self) -> Dict[str, RuleStats]:
        return {rule_id: RuleStats(rule_id=rule_id) for rule_id in self.rule_ids}

    def weighted_choice(
        self,
        rule_stats: Dict[str, RuleStats],
        *,
        candidate_rule_ids: Sequence[str] | None = None,
        exploration_probability: float = 0.15,
        max_branch_bonus: float = 2.0,
    ) -> str:
        pool_source = list(candidate_rule_ids) if candidate_rule_ids is not None else list(self.rule_ids)
        pool_source = [rule_id for rule_id in pool_source if rule_id in rule_stats]
        if not pool_source:
            pool_source = [rule_id for rule_id in self.rule_ids if rule_id in rule_stats]
        if not pool_source:
            raise ValueError("Mutation rule pool is empty")
        if random.random() < exploration_probability:
            return random.choice(pool_source)
        weights = [
            rule_stats[rule_id].score(max_branch_bonus=max_branch_bonus)
            * self._static_rule_weight(rule_id)
            for rule_id in pool_source
        ]
        return random.choices(pool_source, weights=weights, k=1)[0]

    def weighted_choice_group(
        self,
        rule_stats: Dict[str, RuleStats],
        *,
        candidate_rule_ids: Sequence[str] | None = None,
        k: int = 2,
        exploration_probability: float = 0.15,
        max_branch_bonus: float = 2.0,
    ) -> List[str]:
        pool_source = list(candidate_rule_ids) if candidate_rule_ids is not None else list(self.rule_ids)
        pool_source = [rule_id for rule_id in pool_source if rule_id in rule_stats]
        if not pool_source:
            pool_source = [rule_id for rule_id in self.rule_ids if rule_id in rule_stats]
        if not pool_source:
            raise ValueError("Mutation rule pool is empty")
        k = max(1, min(k, len(pool_source)))
        pool = list(pool_source)
        chosen: List[str] = []
        for _ in range(k):
            if not pool:
                break
            if random.random() < exploration_probability:
                rid = random.choice(pool)
            else:
                weights = [
                    rule_stats[rule_id].score(max_branch_bonus=max_branch_bonus)
                    * self._static_rule_weight(rule_id)
                    for rule_id in pool
                ]
                rid = random.choices(pool, weights=weights, k=1)[0]
            chosen.append(rid)
            pool.remove(rid)
        return chosen

    def random_choice(self) -> str:
        if not self.rule_ids:
            raise ValueError("Mutation rule pool is empty")
        return random.choice(self.rule_ids)

    def get_rule(self, rule_id: str) -> Dict:
        return self.rules_by_id[rule_id]

    def matching_rule_ids(self, keywords: Sequence[str]) -> List[str]:
        lowered = [k.lower() for k in keywords if k]
        if not lowered:
            return list(self.rule_ids)
        matches = []
        for rule_id in self.rule_ids:
            rule = self.rules_by_id.get(rule_id, {})
            text = " ".join(
                str(rule.get(k, "")) for k in ("id", "name", "description", "category")
            ).lower()
            if any(keyword in text for keyword in lowered):
                matches.append(rule_id)
        return matches

    def direction_for_rule(self, rule_id: str, *, max_examples: int = 3) -> MutationDirection:
        return direction_from_rules(
            [self.rules_by_id[rule_id]], max_examples=max_examples
        )

    def direction_for_rules(self, rule_ids: Sequence[str], *, max_examples: int = 3) -> MutationDirection:
        rules = [self.rules_by_id[rule_id] for rule_id in rule_ids]
        return direction_from_rules(rules, max_examples=max_examples)
