# Collecting The New Maitland Hospital

25 December 2026. Approved before building.

## Why

The collector asks for Westmead's report (`GetHospitalDetails/209`), which
lists 59 of the 60 hospitals on the public site. The New Maitland Hospital
(ID 120) is never in it, so the data, and any forecast built on it, is
missing one hospital. `check.py` treated that one absence as normal
(`KNOWN_ABSENT = 1`).

## What the source gives

One request for `GetHospitalDetails/120`, made on 25 December 2026 at 01:26
UTC, returned HTTP 200 with the same JSON shape as Westmead's report. The
requested hospital, New Maitland, came with its own `waitCount` and an exact
`lastUpdatedDate`. Its `reportingHospitalDetails` list held only 6 other
nearby hospitals, all of them already in Westmead's report. The two reports
together cover all 60. That response is kept as
`tests/fixtures/GetHospitalDetails-120.json`.

## Approaches

1. **Chosen: two files per slot, one snapshot.** Save both responses untouched
   under the same timestamp, `<stamp>.json` and `<stamp>-120.json`. The loader
   adds New Maitland's own row to the slot's snapshot.
2. Each request as its own snapshot. Rejected: `check.py` judges the latest
   snapshot, and every New Maitland snapshot would read as 59 hospitals
   missing. A forecast model would also have to rejoin two times per slot.
3. Merge both responses into one file. Rejected: it breaks the rule that each
   response is stored exactly as it arrived, so that a later parsing mistake
   never costs data.

## Design

- **collect.py** asks for Westmead's report, then New Maitland's. Each request
  keeps the existing retry rule. New Maitland's file gets the same timestamp
  as Westmead's, so both belong to one slot. A failure on New Maitland's
  request never loses Westmead's file. The exit status is still 1 only when
  Westmead's snapshot was not saved, because on the server a failed
  `collect.py` stops `load.py` from running in that slot.
- **load.py** reads the timestamp from the part of the file name before `-`.
  From a `-120` file it loads only the requested hospital's row. A slot's
  snapshot row is created by whichever of its files loads first, and
  `hospitals_found` is recounted after each file. Westmead's file loads first
  when both are there.
- **schema.sql** adds a `raw_file` table, one row per loaded file, because a
  snapshot can now come from two files. Existing databases are carried over
  from `snapshot.file_name`.
- **check.py** no longer allows one hospital to be missing. A slot without
  New Maitland is reported as missing it, but that does not send an alert.
- **README** and the docstrings say all 60 hospitals are collected, with two
  requests every 15 minutes.

## Builder's calls

- **New Maitland is only asked for after Westmead's file is saved.** This
  condition was not in the approved design. When Westmead's request fails,
  the server is either unreachable or answering with errors, and the
  existing rule is not to ask the same server again seconds later. A slot
  with only New Maitland's file can then only come from a Westmead file that
  failed to load. The loader still loads New Maitland into it. The check
  counts a slot as collected only once its Westmead report is loaded, so such
  a slot is reported as a gap, and an hour of them raises the "stopped" alert
  (found in the final review: counting any snapshot would have hidden both).
- **The cost:** two requests to NSW Health every 15 minutes instead of one.
