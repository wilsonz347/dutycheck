# DutyCheck

AI agent that checks a proposed U.S. import tariff code against past
Customs rulings and recommends: agree, disagree, need information, or
escalate. A person approves every decision. See README.md for roadmap.

## Working together
- Claude writes boilerplate and routine code: setup, wiring, tests, refactors.
- I make the decisions. Ask me before:
  - choosing or changing the data source or schema
  - changing how the agent decides agree / disagree / need info / escalate
  - adding a dependency
  - anything that changes what users see in the API
- When a choice comes up, give me the options with a recommendation. Don't pick silently.
- Keep replies short and in plain English. Lead with the answer, use a few short
  bullets, and skip detail I didn't ask for. If there's more, offer it in one line.

## Commands
- Install: `uv sync`
- Test: `uv run pytest`
- Lint: `uv run ruff check .` / format: `uv run ruff format .`
- Pipeline steps, in order: see the Quickstart in `README.md`.

## Code readability
Readability is a priority. Write for a data science student reviewing code they
didn't write.
- Comments and docstrings in plain, straightforward English. No unnecessary jargon.
- Explain important decisions and why they were made. Skip comments that just
  repeat the code, and don't over-document.
- Use descriptive variable and function names.
- Each file should make its purpose and main logic clear on its own.
- `docs/PROJECT_GUIDE.md` explains how DutyCheck works. Update it whenever a major
  component is built or changes. Focus on the overall system, not every function.
- Docs follow the same standard as code comments. Write plainly and directly,
  like a person documenting their own project. No filler, slogans, or
  self-descriptions like "a plain-English guide" or "a living document".

## Data rules
Rulings come from an unofficial Hugging Face copy of Customs' CROSS site
(`orlandowhite/hts-cross-rulings`). CROSS blocks scripted downloads.
- Never commit or re-upload the rulings file. The pipeline script downloads it into `data/`.
- Don't trust the `hts_code` column. Extract codes from `original_ruling_text`.
- Drop rows that have no ruling text.
- Treat pre-2022 ruling numbers as unreliable. Don't cite them without checking.
- Only give the model fields that can't reveal the answer code. Check each field
  before using it as the product description.
- Use the latest HTS edition. Check for a newer edition or revision before relying on one.
- The tariff schedule is the USITC HTS, pinned per edition (URL and SHA-256) in `hts.py`.
  Add each new revision as a new edition; never replace an existing one.
- Keep published description and rate text unchanged. Convert a rate to a number only
  when it is certain ("Free", a plain percentage). Don't guess inherited or complex rates.
- General duty rates only: trade-agreement rates, column 2, chapter 99 additional
  duties and footnotes are out of scope.
- The frozen test answers are historical codes. Report results on all 200 cases and on
  the cases whose answer still exists in the current schedule.

## Local model
- Embedding model: `qwen3-embedding:0.6b` through Ollama.
- Agent model (planned): Qwen3.5-9B through Ollama (`qwen3.5:9b-q4_K_M`).
- Keep model names in config (`pyproject.toml`, under `[tool.dutycheck]`), never
  hardcoded.
- Run Ollama as the Mac app, not in Docker, because Docker on a Mac can't use the
  Apple GPU. Only the API goes in Docker, and it calls Ollama on the host.
- Context window: 8K tokens. Try 16K only if memory allows (16 GB Mac).
- Send the agent 3 to 5 relevant passages, never full rulings.

## Layout
- `src/dutycheck/`: package code
- `tests/`: pytest tests
- `docs/PROJECT_GUIDE.md`: how the system works
- `eval/`: the frozen test set definition and summary results (no answers)
- `data/`: local datasets and `*.duckdb` files, gitignored. Never commit data.
