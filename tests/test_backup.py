"""backup.sh: a database dump plus every raw file, kept for 14 days."""
import os
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import load

SCRIPT = Path(__file__).resolve().parent.parent / "backup.sh"
DAY = 24 * 60 * 60


def run_backup(tmp_path, db, path=os.environ["PATH"]):
    env = {**os.environ, "BACKUP_DIR": str(tmp_path / "backups"), "DATA_DIR": str(tmp_path),
           "DATABASE_URL": db, "PATH": path}
    return subprocess.run([str(SCRIPT)], env=env, capture_output=True, text=True)


def test_backs_up_the_database_and_every_raw_file(db, tmp_path, raw_dir, save, response):
    raw_file = save(response)
    load.main(raw_dir, db)
    result = run_backup(tmp_path, db)
    assert result.returncode == 0, result.stderr
    [dump] = (tmp_path / "backups").glob("db-*.dump")
    [archive] = (tmp_path / "backups").glob("raw-*.tar.gz")
    with tarfile.open(archive) as tar:
        assert tar.extractfile("raw/2026-12-22/20261222T095733Z.json").read() == raw_file.read_bytes()
    contents = subprocess.run(["pg_restore", "--list", str(dump)], capture_output=True, text=True, check=True).stdout
    assert "TABLE DATA public reading" in contents
    assert not list((tmp_path / "backups").glob("*.tmp"))


def test_deletes_backups_older_than_14_days(db, tmp_path, raw_dir, save, response):
    save(response)
    load.main(raw_dir, db)
    backups = tmp_path / "backups"
    backups.mkdir()
    old, recent = backups / "db-20261201T000000Z.dump", backups / "raw-20261210T000000Z.tar.gz"
    for path, age_in_days in [(old, 15), (recent, 13)]:
        path.write_text("x")
        then = time.time() - age_in_days * DAY
        os.utime(path, (then, then))
    assert run_backup(tmp_path, db).returncode == 0
    assert not old.exists()
    assert recent.exists()


def test_a_dump_that_fails_half_way_never_looks_like_a_backup(db, tmp_path, raw_dir, save, response):
    save(response)
    fake = tmp_path / "bin" / "pg_dump"  # writes half a file, then fails, like a full disk
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\nfor a; do case $a in --file=*) echo half > "${a#--file=}";; esac; done\nexit 1\n')
    fake.chmod(0o755)
    result = run_backup(tmp_path, db, path=f"{fake.parent}:{os.environ['PATH']}")
    assert result.returncode != 0  # so systemd sees the failure and sends an alert
    assert list((tmp_path / "backups").glob("db-*")), "the fake pg_dump did not run"
    assert not list((tmp_path / "backups").glob("db-*.dump"))


def run_with_tar_exiting(tmp_path, db, status):
    """Runs the real tar, then exits with `status`."""
    fake = tmp_path / "bin" / "tar"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\n"{shutil.which("tar")}" "$@"\nexit {status}\n')
    fake.chmod(0o755)
    return run_backup(tmp_path, db, path=f"{fake.parent}:{os.environ['PATH']}")


def test_a_file_changing_during_the_backup_is_not_a_failure(db, tmp_path, raw_dir, save, response):
    # GNU tar exits 1 when a file changed while it was read, for example a
    # collection finishing mid-backup. The archive is still worth keeping.
    save(response)
    result = run_with_tar_exiting(tmp_path, db, 1)
    assert result.returncode == 0, result.stderr
    assert list((tmp_path / "backups").glob("raw-*.tar.gz"))


def test_a_tar_error_is_a_failure(db, tmp_path, raw_dir, save, response):
    save(response)
    result = run_with_tar_exiting(tmp_path, db, 2)  # GNU tar's "fatal error"
    assert result.returncode != 0
    assert list((tmp_path / "backups").glob("raw-*")), "the fake tar did not run"
    assert not list((tmp_path / "backups").glob("raw-*.tar.gz"))


def test_leftovers_from_a_failed_backup_are_removed(db, tmp_path, raw_dir, save, response):
    save(response)
    leftover = tmp_path / "backups" / "db-20261201T000000Z.dump.tmp"
    leftover.parent.mkdir()
    leftover.write_text("half")
    assert run_backup(tmp_path, db).returncode == 0
    assert not leftover.exists()
