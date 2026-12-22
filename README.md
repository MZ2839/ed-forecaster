# ED crowding forecaster: data collection

Collects the number of triaged patients waiting in NSW public hospital
emergency departments every 15 minutes. A later model will use it to forecast
that number 1, 2 and 4 hours ahead. This part only collects and checks the data.

## Where the data comes from

```
GET https://rted-web-external.citc.health.nsw.gov.au/api/GetHospitalDetails/209
```

This is the request the public site (https://www.emergencywait.health.nsw.gov.au)
makes for Westmead Hospital (ID 209). The JSON it returns gives `waitCount`,
which the site labels "the number of patients assessed by a triage nurse and
waiting for treatment", for 59 of the 60 hospitals on the site. The New Maitland
Hospital (ID 120) is not in that list; getting it would take a second request
every 15 minutes.

The site's "Download CSV" link (`GetHospitalsReport`) is only a hospital
directory with addresses and phone numbers. It has no patient numbers.

## How it works

1. `collect.py` downloads one response and saves it untouched as
   `data/raw/YYYY-MM-DD/YYYYMMDDTHHMMSSZ.json`, named by UTC time. If no
   answer arrives (network down, timeout, connection cut), it tries twice
   more, after 10 and 30 seconds. If the server answers with an error (such
   as 429 "too many requests") or with something that is not a hospital
   report, it does not ask again until the next 15-minute slot. A response
   that is not a hospital report is never saved. Exit status 1 means no
   snapshot was saved.
2. `load.py` loads every raw file it has not loaded before into PostgreSQL
   (tables in `schema.sql`). Running it again adds nothing. Exit status 1
   means a file could not be loaded; it is logged and tried again next run.
3. `check.py` reports gaps between snapshots, stale or invalid figures and
   missing hospitals, or "all good". It reads only the database, so run it
   after `load.py`. Exit status 1 means nothing has been loaded for an hour
   (or the check could not run), which is what a server alert should watch.

The two `.csv` files in `data/raw/2026-12-22/` are the hospital directory
from the first test. The loader ignores them.

## Decisions worth knowing

- **Times are stored in UTC** (`timestamptz`) and shown in Sydney time only by
  `check.py`. The API's `lastUpdatedDate` has no time zone but is UTC: the
  site showed `2026-12-22T09:45:01` as 8:45 pm Sydney time.
- **Missing means NULL, never 0.** `raw_wait_count` keeps exactly what was
  published. `wait_count` is NULL when the public site would show "NA" for
  these reasons: a count below 0, above `waitCountThreshold` (100), or more
  than 120 minutes old. The site also shows "NA" during outages it announces
  on a separate page, which this code does not read. A count of 0 is a real
  count (5 hospitals had 0 waiting in the first real snapshot). The rule is
  `is_missing()` in `load.py`.
- **No duplicates.** There is one reading per download time and hospital, and
  the primary key enforces it. A file is loaded in one transaction, so a file
  that fails half way leaves nothing behind and is retried next run.
- **When each figure was updated.** Only the requested hospital comes with an
  exact time. The others say "updated N minutes ago" in whole minutes, so
  they are dated from that exact time and are accurate to about a minute.
- **Timing.** `collect.py --loop` asks at :00, :15, :30 and :45. The source's
  own update times are not regular: on 22 December it updated at 09:45:01,
  10:00:02 and 10:10:02 UTC. The first days of data will show whether a
  different minute would give fresher figures.

## Set up on a Mac

```
brew install postgresql@16
pg_ctl -D /opt/homebrew/var/postgresql@16 start
createdb ed_forecaster
createdb ed_forecaster_test
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Run

```
.venv/bin/python collect.py           # one snapshot
.venv/bin/python collect.py --loop    # every 15 minutes, Ctrl+C to stop
.venv/bin/python load.py              # after collecting
.venv/bin/python check.py             # after loading
.venv/bin/python -m pytest
```

Settings come from environment variables:

- `DATABASE_URL`: the database, for example
  `postgresql://user:password@host/ed_forecaster`. The default is the local
  database `ed_forecaster`.
- `ED_URL`: the address to download. The default is Westmead's report.

Nothing reads a `.env` file by itself. `.env` is in `.gitignore` so that a
file holding a password, for example one the server's scheduler loads, can
never be committed.

The tests use the database `ed_forecaster_test`, dropping and recreating its
tables each run. They refuse to touch a database whose name does not end in
`_test`.
`tests/fixtures/GetHospitalDetails-209.json` is a real response captured on
22 December 2026 at 09:57 UTC.
