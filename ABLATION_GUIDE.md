# Ablation guide

The ablation study in the paper uses six configurations. They differ only in
command-line switches on the shared configuration file, so no separate
configuration file is needed.

| Exp. | Generation | Feature selection | Mutation | Command (`--dbms` = duckdb / postgresql / sqlite) |
|------|------------|-------------------|----------|--------------------------------------------------|
| A1 | Simple instruction | none | none | `--generation-mode simple --skip-mutation` |
| A2 | Guided prompt | random document feature | none | `--selection-mode random --skip-mutation` |
| A3 | Guided prompt | hierarchical selection | none | `--skip-mutation` |
| A4 | Guided prompt | hierarchical selection | simple instruction | `--mutation-mode simple_prompt` |
| A5 | Guided prompt | hierarchical selection | random rule | `--mutation-mode random_rule` |
| A6 | Guided prompt | hierarchical selection | RACE rule sampling | *(no flag)* |

Full commands:

```bash
export RACE_API_KEY=sk-...

# A1 - A6 for DuckDB
python -m GuidedExploration.run --config config/config.yaml --dbms duckdb --generation-mode simple --skip-mutation
python -m GuidedExploration.run --config config/config.yaml --dbms duckdb --selection-mode random   --skip-mutation
python -m GuidedExploration.run --config config/config.yaml --dbms duckdb                            --skip-mutation
python -m GuidedExploration.run --config config/config.yaml --dbms duckdb --mutation-mode simple_prompt
python -m GuidedExploration.run --config config/config.yaml --dbms duckdb --mutation-mode random_rule
python -m GuidedExploration.run --config config/config.yaml --dbms duckdb
```

The same six commands are used for PostgreSQL and SQLite by changing `--dbms`.

## Budgets

A1–A3 execute only Phase I (900 generation attempts by default). A4–A6 keep the
same nominal generation budget and add at most 600 mutation attempts. Both
budgets are set in `config/config.yaml` (`fuzzing.num_initial_sqls`,
`guided_exploration.mutation_max_attempts`) and are intentionally identical for
all three targets so that the rows of the ablation table are comparable.

## Coverage

Each configuration reports line, function and branch coverage collected once, at
the end of the run, over the whole instrumented tree. The per-window history in
`coverage_history.json` is the same signal the search consumes, so it can be used
to inspect how quickly a configuration saturates.

## Batch runner

`GuidedExploration/run_ablation.py` runs a scenario matrix (Phase I only, Phase II
only, both phases) across targets and writes `ablation_matrix.csv/json`:

```bash
python -m GuidedExploration.run_ablation --dbms duckdb sqlite postgresql \
    --output-root outputs/ablation --model-name Qwen/Qwen2.5-7B-Instruct
```
