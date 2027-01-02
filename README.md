# DutyCheck

An AI agent that checks a proposed import tariff code against past
U.S. Customs rulings, then recommends: agree, disagree, need
information, or escalate. A person approves every decision.

**Status:** in development. Data preparation and two search baselines are
done; there is no agent yet.

- **Done:** rulings database, the 2027 tariff schedule with general duty
  rates, a reviewed test set of 200 cases, and two search baselines to
  compare the agent against: keyword search (BM25) and embedding search.
- **Not started:** the agent, verification, API and demo.

For how the project works, see [docs/PROJECT_GUIDE.md](docs/PROJECT_GUIDE.md).

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```
uv sync                                # install dependencies
uv run python -m dutycheck.rulings     # download rulings, build data/dutycheck.duckdb
uv run python -m dutycheck.hts         # download the 2027 tariff schedule into the same database
uv run python -m dutycheck.test_set    # build the test set files in data/test_set/
uv run python -m dutycheck.baseline    # search baseline predictions
uv run python -m dutycheck.evaluate    # score them -> eval/results/bm25_baseline.md
uv run pytest                          # run the tests
```

Embedding search is a separate step that needs Ollama; see the project
guide, section 7.

The first step downloads about 300 MB and takes about a minute to
build. Data files stay in `data/`, which is not in git.

## Roadmap
- [x] Rulings data pipeline
- [x] Tariff schedule and general duty rates (2027)
- [x] Test set (200 reviewed cases)
- [x] Search baseline (BM25)
- [x] Embedding search comparison
- [ ] Agent loop
- [ ] Mandatory verification
- [ ] API and demo

## Limits
Compares general duty rates only. Trade-agreement rates, chapter 99
additional duties (such as Section 301) and footnotes are not included, so
the rate shown is not necessarily the total duty owed. Not legal or customs
advice.

The MIT license covers this code, not the source datasets.
