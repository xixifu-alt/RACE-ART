# RACE-ART

Reference implementation of **RACE** — *Region-Guided and Coverage-Adaptive SQL
Test Case Generation for DBMSs*.

RACE generates SQL test cases for a target DBMS with a large language model (LLM)
in two phases:

1. **Region-guided generation.** The official documentation of the target DBMS is
   parsed into *functional regions* and *syntactic sub-regions*. Regions are
   visited in a fixed, weighted permutation; sub-regions are re-ranked at every
   visit from smoothed success rates and coverage credit, and the top candidates
   are sampled uniformly. A composite-feature prompt adds cross-functional
   combinations, and execution errors are fed back into a per-sub-region penalty.
2. **Seed–rule adaptive mutation.** Executable seeds are kept in a
   value-ordered priority queue whose value is an exponential moving average of
   recent coverage credit. Mutation rules are scored from a static prior, a
   smoothed success rate, coverage credit and an error-type penalty, and are
   sampled with an ε-greedy mixture. Successful children are re-inserted into the
   queue and may be mutated again.

Both phases share one whole-tree gcov/lcov coverage collector, one checkpoint
interval (`W`) and one window-level credit allocation scheme; only the credit
receiver differs (regions/sub-regions in Phase I, rules and parent seeds in
Phase II).

```
                 config/config.yaml  (single configuration, --dbms selects target)
                             |
        +--------------------+---------------------+
        |                                          |
   Phase I: regions -> sub-regions            Phase II: seeds -> rules
   prompt -> execute -> filter                mutate -> execute -> settle
        |                                          |
        +-----------> whole-tree coverage <---------+
                    (gcov/lcov, window W)
```

## Repository layout

```
config/config.yaml            unified configuration (all targets)
config/documentation/<dbms>/  documentation knowledge base per target
GuidedExploration/            Phase I + Phase II engine (pipeline, selectors, prompts)
TestDBMS/target/              thin adapters that execute SQL on DuckDB/PostgreSQL/SQLite
TestDBMS/coverage/            gcov/lcov whole-tree coverage collectors
TestDBMS/mutator/             mutation rule library
TestDBMS/knowledge/           documentation parsing / knowledge access
scripts/                      PostgreSQL start/stop helpers
tests/                        unit tests
check_config.py               pre-flight validation
start_guided_exploration.sh   launcher with pre-flight checks
```

## Requirements

* Python 3.9+
* `pip install -r requirements.txt`
* An instrumented build of the target DBMS (`--coverage` for GCC) plus `lcov`
  and a matching `gcov` (`gcov-12` for DuckDB, `gcov-10` for PostgreSQL/SQLite in
  our setup)
* An OpenAI-compatible endpoint serving the LLM

## Configuration

Everything is configured in one file, `config/config.yaml`:

* `fuzzing` — budgets (`num_initial_sqls`, `num_iterations`) and the checkpoint
  interval `coverage_interval` (`W`).
* `guided_exploration` — the search parameters shared by all targets:
  region priors, `composite_feature_probability`,
  `specific_partition_probability`, the EMA coefficient
  `mutation_seed_gain_alpha`, the queue capacity `mutation_max_queue_size`, the
  exploration rate `mutation_rule_exploration_probability` (ε), stagnation
  thresholds and the keyword pools used by the branch-focus and deep-rule
  policies.
* `target` — the documentation folder plus, under `target.targets.<dbms>`, the
  deployment details that inevitably differ per system (binary and build paths,
  connection parameters, `gcov` version).
* `llm` — model name, endpoint, sampling parameters. The API key is **never**
  stored in the file: export `RACE_API_KEY` (or `OPENAI_API_KEY`).

The `targets` blocks are merged into `target` when a target is selected, so the
engine always sees one flat configuration. Generic settings such as
`recovery_max_cases` or `force_exploration` apply to every target; the loader
maps them onto the internal per-target keys the engine consumes. Optional
per-target overrides live in `guided_exploration.targets.<dbms>` and are only
used to reproduce configurations that intentionally differ (for example the
deterministic probes used for DuckDB).

## Running

```bash
export RACE_API_KEY=sk-...
python check_config.py --dbms duckdb          # pre-flight checks
python -m GuidedExploration.run --config config/config.yaml --dbms duckdb
# or, with the wrapper that performs the checks for you
./start_guided_exploration.sh duckdb
```

The same command with `--dbms postgresql` or `--dbms sqlite` runs the identical
pipeline against another target; no other file has to be edited.

Outputs are written to `outputs/<dbms>/<timestamp>/` and contain the generated
SQL, the mutated SQL, per-attempt execution status, rule-selection records,
coverage history, seed/rule statistics, the error log, the stop reason and
`final_report.txt`.

## Ablations

See [ABLATION_GUIDE.md](ABLATION_GUIDE.md). The six configurations A1–A6 of the
paper are reproduced with command-line switches on the same unified
configuration:

```bash
python -m GuidedExploration.run --dbms duckdb --generation-mode simple --skip-mutation        # A1
python -m GuidedExploration.run --dbms duckdb --selection-mode random  --skip-mutation        # A2
python -m GuidedExploration.run --dbms duckdb --skip-mutation                                 # A3
python -m GuidedExploration.run --dbms duckdb --mutation-mode simple_prompt                   # A4
python -m GuidedExploration.run --dbms duckdb --mutation-mode random_rule                     # A5
python -m GuidedExploration.run --dbms duckdb                                                 # A6
```

## Tests

```bash
python -m pytest tests -q
```

## Notes on coverage comparability

Coverage percentages are only comparable when both methods use the same
instrumented build, the same `gcov`/`lcov` versions and the same collection scope
(whole tree). The collectors therefore take the build directory from the
configuration and capture the full tree; `lines/functions/branches` are reported
against the totals of the instrumented program, not against the subset of files
executed so far.

## License

Released for research and review purposes.
