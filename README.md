# AI Incident Investigator

An AI agent that works out why a live London Underground dashboard has gone wrong, then drafts a fix for a person to approve.

> **Status: in development.** The project structure is in place, and dbt can build and test a small table on Databricks. The feed collector works, and has made a 5-minute and a one-hour recording. Loading them into Databricks comes next. The agent isn't built, so there are no results yet. This page will only report what has been built and measured.

**Problem:** when a line disappears from a live dashboard, the cause could be a broken source feed, a broken pipeline, or trains that really have stopped. All three can look the same on screen, and a wrong guess wastes time.

**Approach:** ordinary code detects that something looks off. An agent then gathers evidence with read-only tools, names a cause or says it isn't sure, and drafts a fix. It can't change anything itself.

**How it will be judged:** on recorded incidents with a known cause, next to a simple checklist written in code. Some incidents have nothing broken at all, so an agent that always blames the pipeline fails.

## How it works

```mermaid
flowchart TD
    A[TfL open data] --> B[Collector]
    B --> C[Databricks + dbt<br/>raw, cleaned and summary tables]
    C --> D[Recorded incidents<br/>known cause stored separately]
    D --> E[Agent<br/>five read-only tools]
    E --> F[Evidence check<br/>every cited fact must match a tool result]
    F --> G[Person approves or rejects the fix]
```

The reasoning, failure modes and evaluation plan are in the [design](docs/design.md).

## Progress

- [x] Project structure and dependencies
- [x] dbt connected to Databricks
- [x] Collect and record live arrivals
- [ ] Load, clean and check the data with dbt on Databricks
- [ ] Live arrivals page
- [ ] Recorded incidents with planted faults
- [ ] Investigation agent and approval step
- [ ] Evaluation results
- [ ] Public demo

## Stack

**Set up so far:** Python 3.13, dbt, Databricks

**Planned:** FastAPI, React, TypeScript, Redis, Chroma, Gemini, Cloud Run

## Setup

You need Python 3.13 (dbt's Databricks adapter doesn't list 3.14 support yet), a [TfL API key](https://api-portal.tfl.gov.uk/) and a Databricks Free Edition account.

```sh
git clone https://github.com/nbascombe/ai-incident-investigator.git
cd ai-incident-investigator
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --group collect --group warehouse --group dev
cp .env.example .env
cp dbt/profiles.example.yml dbt/profiles.yml
```

Then fill in `.env`, which git ignores. Never commit it. dbt needs `DATABRICKS_HOST` (without `https://`), `DATABRICKS_HTTP_PATH` and `DATABRICKS_TOKEN`, a Databricks access token.

To check the connection, then build and test one small table:

```sh
cd dbt
dbt debug
dbt build
```

**If you see `CERTIFICATE_VERIFY_FAILED` on a Mac:** Python from python.org may have no trusted certificates yet. Open the Python 3.13 folder in Applications, run `Install Certificates.command`, then try again.

## Recording the feed

With `TFL_APP_KEY` set in `.env`, run this from the project folder:

```sh
PYTHONPATH=src python -m investigator.collector --minutes 5
```

It asks TfL for each Tube line and the line status every 30 seconds. Each recording gets its own folder in `recordings/`, which git ignores, holding the raw responses and three Parquet files: `arrivals`, `line_status` and `poll_log`. Ctrl+C stops early and keeps what was recorded. One hour takes about 25 MB.

What the first recordings showed about the feed is in the [feed notes](docs/feed-notes.md).

To rebuild the Parquet files from the raw responses:

```sh
PYTHONPATH=src python -m investigator.tidy recordings/<folder>
```

## Tests

The tests use saved responses and block network access.

```sh
pytest
ruff check .
ruff format --check .
```

## Related project

[TennisRulesBot](https://github.com/nbascombe/ai-engineering-projects) is my live question-answering app over the official tennis rulebook, with evaluation, fallbacks and automatic deploys.

## Data and licence

Powered by TfL Open Data. Contains OS data © Crown copyright and database rights 2016 and Geomni UK Map data © and database rights [2019]. This is a personal, non-commercial project. It is not affiliated with or endorsed by Transport for London.

The code is released under the [MIT License](LICENSE). TfL's data is covered by [its own terms](https://tfl.gov.uk/corporate/terms-and-conditions/transport-data-service).
