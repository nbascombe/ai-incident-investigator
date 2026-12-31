# Design: AI Incident Investigator

This describes the intended design. The [README](../README.md) says what has been built so far.

## Problem

A live dashboard shows London Underground arrivals. When something looks wrong, there are three very different explanations:

1. The source feed is broken.
2. Our own pipeline is broken.
3. The trains really have stopped.

The agent's job is to tell these apart, show its evidence, and draft a fix for a person to approve.

## Goals

- Name the right cause, or say "not sure", with evidence a person can check.
- Recognise when nothing is broken.
- Measure whether the agent does better than a simple checklist written in code.

**Not goals:** changing data or code automatically, predicting delays, or planning journeys.

## Data source

Transport for London (TfL) publishes predicted arrivals and the official status of each line. The status matters because it lets the agent check whether a gap on the dashboard is real.

The collector asks for each of the 11 Tube lines separately, plus line status, every 30 seconds. That is about 24 calls a minute, against a [limit of 500](https://tfl.gov.uk/corporate/terms-and-conditions/transport-data-service).

Two of the planted faults are modelled on problems developers have reported:

- **Frozen times:** a request at 15:16 returned [arrivals predicted for about 10:14](https://techforum.tfl.gov.uk/t/delayed-line-arrivals-times-returned-from-api/1462).
- **Missing data:** [some stations had no predictions, and result counts ranged from 100 to 1,800](https://techforum.tfl.gov.uk/t/issues-with-arrival-data-on-mode-mode-arrivals/1389) minutes apart.

## Incident types

| Case | What the dashboard shows | True cause | Evidence that settles it |
| --- | --- | --- | --- |
| Frozen feed | Arrivals stop changing | The source keeps sending old data | New downloads carry old timestamps |
| Missing line | One line disappears | The collector stopped asking for it | No raw data for that line, but its status is normal |
| Wrong units | Every train is "60 minutes away" | A SQL change mixed up seconds and minutes | Raw values are right and cleaned values are wrong |
| Double load | Twice as many trains as usual | The same batch was loaded twice | Identical rows with two load times |
| Real disruption | One line disappears | The line is suspended | The official status says so |
| Healthy | Quieter than usual | Normal, such as late evening | Every check passes |

"Missing line" and "Real disruption" look the same at first, on purpose.

## How it works

```mermaid
flowchart TD
    subgraph prepared [Prepared in advance]
        A[TfL arrivals and line status] --> B[Collector records chosen periods]
        B --> C[Faults planted in copies]
        C --> D[Databricks and dbt<br/>raw, cleaned and summary tables]
        D --> E[Incident packs<br/>one DuckDB file each]
    end
    subgraph live [When someone investigates]
        F[React dashboard] --> G[API and queue]
        G --> H[Agent, up to 5 rounds]
        H --> I[Evidence check]
        I --> J[Person approves or rejects]
    end
    E --> H
    K[Runbook search] --> H
```

An **incident pack** is one recorded period with one known cause. It holds the data at every stage and a log of recent changes, including harmless ones as distractions. The true cause is stored separately, where the agent's tools can't reach it.

### The agent's tools

All five tools are read-only.

| Tool | What it tells the agent |
| --- | --- |
| `check_feed` | How fresh the data is, how many rows arrived, and any gaps or duplicates |
| `compare_stages` | Whether a problem starts in the raw, cleaned or summary data |
| `get_line_status` | What TfL officially said about a line at that time |
| `list_recent_changes` | What changed in the code or settings, and when |
| `search_runbook` | How to handle a symptom, and similar past incidents |

### An investigation, step by step

1. Ordinary code spots the symptom, such as "no Victoria line data for 10 minutes".
2. The investigation joins a queue, which keeps model calls within the rate limit.
3. The agent chooses tools, and each step streams to the dashboard.
4. The agent names a cause or says it isn't sure. Code checks that every fact it cites came from a tool.
5. A person approves or rejects the drafted fix, and the true cause is revealed.

## Main decisions

| Decision | Why | What it costs |
| --- | --- | --- |
| Code detects, the agent explains | Rules are cheaper and more reliable for spotting that something is wrong | Only symptoms with a rule are picked up |
| Investigate recordings, not the live view | Live faults can't be repeated or scored | Visitors see recordings, so the page must label them clearly |
| "Not sure" is an allowed answer | A wrong cause wastes more time than an honest gap | It counts as a miss in the scores |
| One agent, not several | Easier to test, with fewer model calls | One prompt has to cover every case |
| Collect outside Databricks, then upload | The free edition restricts internet access | An extra loading step |
| Standard SQL in dbt where possible | Keeps the pipeline portable between data platforms | Some platform-specific features go unused |

## Failure modes

| What goes wrong | How it's handled |
| --- | --- |
| The agent blames the pipeline for a real disruption | Test cases with no fault, and a status tool it can check |
| It names a cause without evidence | Code rejects any cited fact that isn't in a tool result |
| It learns the answer from a label or file name | True causes are stored apart, and packs have neutral names |
| It keeps calling tools | A 5-round limit, then its best answer marked "not sure" |
| The model is down or out of quota | A backup model, then a clearly labelled saved run |
| TfL is down | The dashboard switches to a labelled recording |
| Text in the feed tries to steer the agent | Tools only read, and feed text is treated as data |
| One visitor uses up the day's live runs | A limit per visitor as well as per day |

## Evaluation

The test set is 40 incident packs: 20 used while building, and 20 held back until the end.

| Case | Packs |
| --- | --- |
| Each of the four faults | 8 each, 32 in total |
| Real disruption | 4 |
| Healthy | 4 |

Each result is reported next to the score of a checklist written in code:

- **Right cause:** how many of the 32 planted faults it identifies. Target: at least 26.
- **False alarms:** how many of the 8 no-fault cases it wrongly blames on a fault. Target: at most 1.
- **Cost and time:** model calls, tokens and seconds for each investigation.

The targets were set before any results existed. "Not sure" counts as a miss, but is reported separately from a wrong cause.

**Limits of this evaluation:** the faults are planted by the same person who built the agent, and 40 cases is a small set, so counts are reported alongside percentages. If the checklist does better on some faults, the results will say so.
