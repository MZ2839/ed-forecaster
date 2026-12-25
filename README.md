# ED crowding forecaster: data collection

[![tests](https://github.com/MZ2839/ed-forecaster/actions/workflows/tests.yml/badge.svg)](https://github.com/MZ2839/ed-forecaster/actions/workflows/tests.yml)

Collects the number of triaged patients waiting in NSW public hospital
emergency departments every 15 minutes. A later model will use it to forecast
that number 1, 2 and 4 hours ahead. This part only collects and checks the data.

## Where the data comes from

```
GET https://rted-web-external.citc.health.nsw.gov.au/api/GetHospitalDetails/209
GET https://rted-web-external.citc.health.nsw.gov.au/api/GetHospitalDetails/120
```

The first is the request the public site (https://www.emergencywait.health.nsw.gov.au)
makes for Westmead Hospital (ID 209). The JSON it returns gives `waitCount`,
which the site labels "the number of patients assessed by a triage nurse and
waiting for treatment", for 59 of the 60 hospitals on the site. The New Maitland
Hospital (ID 120) is never in that list, so the second request asks for its
own report, which has the same shape. Together they cover all 60, with two
requests every 15 minutes.

The site's "Download CSV" link (`GetHospitalsReport`) is only a hospital
directory with addresses and phone numbers. It has no patient numbers.

## How it works

1. `collect.py` downloads Westmead's report and saves it untouched as
   `data/raw/YYYY-MM-DD/YYYYMMDDTHHMMSSZ.json`, named by UTC time. If no
   answer arrives (network down, timeout, connection cut), it tries twice
   more, after 10 and 30 seconds. If the server answers with an error (such
   as 429 "too many requests") or with something that is not a hospital
   report, it does not ask again until the next 15-minute slot. A response
   that is not a hospital report is never saved. Once Westmead's report is
   saved, it asks for New Maitland's the same way and saves it with the same
   time and `-120` added (`YYYYMMDDTHHMMSSZ-120.json`). Exit status 1 means
   Westmead's report was not saved; a failure on New Maitland's alone is
   logged, and the check reports the hospital as missing.
2. `load.py` loads every raw file it has not loaded before into PostgreSQL
   (tables in `schema.sql`). From New Maitland's file it takes only New
   Maitland, into the same snapshot as Westmead's file. Running it again adds
   nothing. Exit status 1 means a file could not be loaded; it is logged and
   tried again next run.
3. `check.py` reports gaps between snapshots, stale or invalid figures and
   missing hospitals, or "all good". It reads only the database, so run it
   after `load.py`. Exit status 1 means Westmead's report has not loaded for
   an hour (or the check could not run), which is what a server alert should
   watch. New Maitland's report on its own does not count, and a slot where
   only it loaded is reported as a gap.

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
- **When each figure was updated.** Only the requested hospital of each
  report (Westmead and New Maitland) comes with an exact time. The others say
  "updated N minutes ago" in whole minutes, so they are dated from Westmead's
  exact time and are accurate to about a minute.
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

Nothing reads a `.env` file by itself. `*.env` (which includes `.env`) is in
`.gitignore`, so a file holding a password is not committed by accident.

The tests use the database `ed_forecaster_test`, dropping and recreating its
tables each run. They refuse to touch a database whose name does not end in
`_test`.
`tests/fixtures/GetHospitalDetails-209.json` is a real response captured on
22 December 2026 at 09:57 UTC, and `tests/fixtures/GetHospitalDetails-120.json`
one for New Maitland captured on 25 December 2026 at 01:26 UTC.

## Deploying to a Linux server

Nothing here has been deployed yet. These steps assume a small Ubuntu 24.04
server that you can `ssh` into as a user with `sudo`. Choosing and paying for
the server is up to you; 1 GB of memory is plenty. `SERVER` below means your
login and its address, for example `ubuntu@203.0.113.10`.

### What runs, and when

| Unit | When | What |
|---|---|---|
| `ed-collect.timer` | :00, :15, :30, :45 | `collect.py`, then `load.py` |
| `ed-check.timer` | 5 minutes later | `check.py`; if it fails, `ed-alert@` emails you |
| `ed-backup.timer` | daily at 00:10 UTC | `backup.sh`; if it fails, `ed-alert@` emails you |

**Automatic restart.** Every run is a new process started by a timer, so a
crash costs one snapshot, not the rest of the collection. The timers and
PostgreSQL start again by themselves after a reboot, and collection carries
on at the next quarter hour (missed ones are not made up, so that a catch-up
never lands seconds before a regular request). A missed backup does run
once after a reboot. Ubuntu does not restart PostgreSQL after a crash, so
`deploy/postgresql-restart.conf` turns that on. There is deliberately no
`Restart=` for the collector: `collect.py` already retries when no answer
arrives, and a restart would only send NSW Health more requests. A check or
backup that hangs is stopped after 5 or 30 minutes and counts as failed.

**Alerts.** You get at most one email per failing service every 6 hours.
They are sent by the server itself, so if the server is down, or its network
is, the email only arrives once it is back. An outside "heartbeat" service
would cover that, but it needs an account, so it is not set up. If the mail
server refuses the login, no email can be sent at all, which is why step 6
sends a test email.

### 1. Install the software

```
sudo apt update
sudo apt install -y python3-venv postgresql rsync ca-certificates
sudo systemctl enable --now postgresql     # start it now and after every reboot
timedatectl          # should say "System clock synchronized: yes"
```

### 2. Create the `ed` user and copy the code

On the server:

```
sudo useradd --system --create-home --home-dir /opt/ed-forecaster --shell /usr/sbin/nologin ed
sudo usermod -aG ed "$USER"     # lets you read the backups
exit                            # log out; the new group applies from your next login
```

From the project folder on your Mac (the copy leaves out data, secrets and
anything the Mac built):

```
rsync -av --exclude .git --exclude .venv --exclude data --exclude backups \
  --exclude __pycache__ --exclude .pytest_cache --exclude '*.env' \
  ./ SERVER:ed-forecaster/
```

Then `ssh SERVER` again.

On the server:

```
sudo cp -r ~/ed-forecaster/. /opt/ed-forecaster/
sudo chown -R ed:ed /opt/ed-forecaster
```

### 3. Create the databases

```
sudo -u postgres createuser ed
sudo -u postgres createdb --owner ed ed_forecaster
sudo -u postgres createdb --owner ed ed_forecaster_test
```

The `ed` user logs in to PostgreSQL without a password: on Ubuntu, a local
connection from the Linux user `ed` is accepted as the database user `ed`.

### 4. Install Python packages and run the tests

```
sudo -u ed python3 -m venv /opt/ed-forecaster/.venv
sudo -u ed /opt/ed-forecaster/.venv/bin/pip install -r /opt/ed-forecaster/requirements.txt
sudo -u ed sh -c 'cd /opt/ed-forecaster && .venv/bin/python -m pytest -p no:cacheprovider'
```

The tests never contact NSW Health.

### 5. Add the mail settings

Steps 5 and 6 copy from your own copy in `~/ed-forecaster`, which your login
can read.

```
cd ~/ed-forecaster
sudo install -m 600 deploy/ed-forecaster.env.example /etc/ed-forecaster.env
sudo nano /etc/ed-forecaster.env      # fill in your mail server and address
```

`install -m 600` makes the file readable only by root before the password
goes in. systemd reads it as root and passes the settings only to the alert
service.

### 6. Install the units and try each one once

```
cd ~/ed-forecaster
sudo cp deploy/*.service deploy/*.timer /etc/systemd/system/
sudo install -D -m 644 deploy/postgresql-restart.conf /etc/systemd/system/postgresql@16-main.service.d/restart.conf
sudo systemctl daemon-reload
sudo systemctl start ed-collect.service       # two real requests to NSW Health
sudo systemctl start ed-check.service
sudo systemctl start ed-backup.service
sudo systemctl start ed-alert@test.service    # sends a test email: check your inbox
sudo journalctl -u ed-collect -u ed-check -u ed-backup -u ed-alert@test -n 30
```

### 7. Start the timers

Start them a few days before 15 January 2027, so any problem shows up early:

```
sudo systemctl enable --now ed-collect.timer ed-check.timer ed-backup.timer
systemctl list-timers 'ed-*'
```

### Day to day

```
sudo journalctl -u ed-collect -n 20                                  # recent downloads
sudo -u ed sh -c 'cd /opt/ed-forecaster && .venv/bin/python check.py'  # data problems
ls -l /opt/ed-forecaster/backups                                     # backups
```

Copy the backups to your Mac every few days, because on the server they sit
on the same disk as the data:

```
rsync -av SERVER:/opt/ed-forecaster/backups/ ~/ed-forecaster-backups/
```

### Updating the code during the collection

Run the same `rsync` from your Mac, then on the server:

```
sudo cp -r ~/ed-forecaster/. /opt/ed-forecaster/
sudo chown -R ed:ed /opt/ed-forecaster
cd ~/ed-forecaster && sudo cp deploy/*.service deploy/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
```

The next timer run uses the new code.

### Restoring a backup

On the server:

```
sudo -u postgres createdb --owner ed ed_restored
sudo -u ed pg_restore --dbname=ed_restored /opt/ed-forecaster/backups/db-YYYYMMDDTHHMMSSZ.dump
```

On your Mac, where there is no `ed` user, add `--no-owner`. Unpack the raw
files in an empty folder:

```
createdb ed_restored
pg_restore --no-owner --dbname=ed_restored ~/ed-forecaster-backups/db-YYYYMMDDTHHMMSSZ.dump
mkdir restored && tar -xzf ~/ed-forecaster-backups/raw-YYYYMMDDTHHMMSSZ.tar.gz -C restored   # gives restored/raw/
```

### After 4 February 2027

```
sudo systemctl start ed-backup.service       # one last backup
sudo systemctl disable --now ed-collect.timer ed-check.timer ed-backup.timer
```
