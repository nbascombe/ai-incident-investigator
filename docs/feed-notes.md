# What we learned about the TfL feed

These notes come from two recordings made on 31 December 2026. All times are UTC. They cover about an hour of one afternoon, so treat the numbers as a first look, not as limits TfL guarantees.

| | Trial | One hour |
| --- | --- | --- |
| Recording | `20261231T152141Z` | `20261231T152856Z` |
| Polls, 30 seconds apart | 10 | 120 |
| Requests | 120 | 1,440 |
| Failed requests | 0 | 5 (0.3%) |
| Arrival rows | 35,021 | 425,102 |
| Repeated arrivals responses | 27 of 99 (27%) | 365 of 1,299 (28%) |
| Typical data age (median) | 34 s | 34 s |
| Oldest data received | 93.6 s | 93.8 s |
| Folder size | 2.1 MB | 24.6 MB |

"Repeated" means byte-for-byte the same as that line's previous response. "Data age" is the time between TfL's own timestamp and our receiving the response.

## Requests sometimes time out

Five requests failed in the hour. Each was a single 8-second timeout, and each line succeeded on the next poll. None were skipped by back-off.

| Line | Poll that timed out | Next good poll | Time between good responses |
| --- | --- | --- | --- |
| Hammersmith & City | 15:37:26 | 15:37:56 | 60 s |
| Metropolitan | 16:03:26 | 16:03:56 | 61 s |
| Piccadilly | 16:04:56 | 16:05:26 | 61 s |
| Victoria | 16:15:26 | 16:15:56 | 60 s |
| Victoria | 16:25:26 | 16:25:56 | 59 s |

**For the checks:** one missed poll is normal. A missing-line check should need several missed polls in a row, not one.

## Repeated and slightly old data is normal

TfL caches responses for up to 60 seconds, so polling every 30 seconds often returns the same copy again. Even a fresh copy is usually about 34 seconds old. The two together explain the oldest data, at about 94 seconds.

The repeat rate and data ages were almost the same in both recordings. Apart from empty Waterloo & City responses, no line returned the same copy more than twice after the first.

**For the checks:** a frozen-feed check needs a limit above 94 seconds, and one or two repeated responses don't mean the feed is frozen.

## A closed line can still show arrivals

Waterloo & City was closed for the whole of both recordings, but 106 of 130 polls returned one arrival: a train at Bank, always seconds away. The other 24 returned a valid but empty list.

The Piccadilly line was closed between Rayners Lane and Uxbridge. In the trial, it had no arrivals at the closed stations beyond Rayners Lane.

**For the checks:** "closed" doesn't always mean zero rows. An empty response also isn't a failed one, so the poll log records them differently.

## Line statuses

| Line | Status | Reason |
| --- | --- | --- |
| Waterloo & City | Planned Closure | No service, 31 December to 3 January |
| Piccadilly | Part Closure | No service between Rayners Lane and Uxbridge, 26 December to 3 January |
| Hammersmith & City | Minor Delays | Train cancellations |
| Victoria | Minor Delays, then Good Service from the 16:16:56 poll | Train cancellations |

The other seven lines had Good Service throughout. No line was suspended, so these recordings don't include a sudden disruption.

- **`is_now` is unreliable for closures.** It was `false` for both closures, although their dates covered the recordings. Use `valid_from` and `valid_to`.
- **A line can have more than one status.** Waterloo & City had two throughout.

## Details that affect cleaning

- **Prediction ids aren't unique within a response.** About 9% of rows repeat an id already used in the same response. In the sample we checked, these were the same train listed on two platforms, so removing duplicates by id alone would lose real rows.
- **Destinations can be missing.** In the hour, this affected 30% of Hammersmith & City rows, 28% of Metropolitan and 15% of District.
- **Unset times arrive as `0001-01-01`.** We store them as empty.
