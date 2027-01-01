# DutyCheck

An AI agent that checks a proposed import tariff code against past
U.S. Customs rulings, then recommends: agree, disagree, need
information, or escalate. A person approves every decision.

**Status:** in development. Only data preparation is done; there is no
agent yet, so there are no results.

- **Done:** rulings database, and a reviewed test set of 200 cases.
- **Not started:** tariff schedule and duty rates data, search baseline,
  the agent, verification, API and demo.

For how the project works, see [docs/PROJECT_GUIDE.md](docs/PROJECT_GUIDE.md).

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```
uv sync                                # install dependencies
uv run python -m dutycheck.rulings     # download rulings, build data/dutycheck.duckdb
uv run python -m dutycheck.test_set    # build the test set files in data/test_set/
uv run pytest                          # run the tests
```

The first step downloads about 300 MB and takes about a minute to
build. Data files stay in `data/`, which is not in git.

## Roadmap
- [x] Rulings data pipeline
- [ ] Tariff schedule and duty rates data
- [x] Test set (200 reviewed cases)
- [ ] Search baseline
- [ ] Agent loop
- [ ] Mandatory verification
- [ ] API and demo

## Limits
Compares general duty rates only. Not legal or customs advice.

The MIT license covers this code, not the source datasets.
