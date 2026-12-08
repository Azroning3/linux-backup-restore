#!/usr/bin/env python3
"""Run a local Restic recovery drill with generated SQLite data and files."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import random
import secrets
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time


def artifact_manifest(directory):
    manifest = {}
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        metadata = path.stat()
        with path.open("rb") as data:
            digest = hashlib.file_digest(data, "sha256").hexdigest()
        manifest[path.relative_to(directory).as_posix()] = {
            "sha256": digest,
            "bytes": metadata.st_size,
            "mode": oct(stat.S_IMODE(metadata.st_mode)),
        }
    return manifest


def read_db(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database:
        integrity = database.execute("PRAGMA integrity_check").fetchone()[0]
        ids = [row[0] for row in database.execute("SELECT id FROM tickets ORDER BY id")]
    return integrity, ids


def drill(restic, workspace):
    env = {key: value for key, value in os.environ.items() if not key.startswith("RESTIC_")}
    password = workspace / "repository-password"
    password.write_text(secrets.token_urlsafe(32) + "\n")
    password.chmod(0o600)
    wrong_password = workspace / "wrong-password"
    wrong_password.write_text(secrets.token_urlsafe(32) + "\n")
    wrong_password.chmod(0o600)

    repository = workspace / "repository"

    def execute(*args, password_file=password, check=True):
        command = [
            restic, "--no-cache", "--repo", str(repository),
            "--password-file", str(password_file), *args,
        ]
        return subprocess.run(command, cwd=workspace, env=env, text=True,
                              capture_output=True, check=check, timeout=120)

    def backup(tag):
        started = time.perf_counter()
        events = execute("backup", "--json", "--host", "portfolio-lab", "--tag", tag, "snapshot").stdout
        messages = [json.loads(line) for line in events.splitlines()]
        summary = next(event for event in reversed(messages) if event.get("message_type") == "summary")
        return summary["snapshot_id"], round(time.perf_counter() - started, 3)

    source = workspace / "synthetic-source"
    source.mkdir(mode=0o700)
    assets = source / "assets"
    assets.mkdir()
    settings = assets / "settings.json"
    settings.write_text('{"project":"backup-restore-lab","environment":"synthetic"}\n')
    settings.chmod(0o640)
    (assets / "notes.txt").write_text("Synthetic incident tickets for a recovery drill.\n")
    (assets / "upload.bin").write_bytes(random.Random(428).randbytes(8 * 1024 * 1024))

    staging = workspace / "snapshot"
    staging.mkdir(mode=0o700)
    shutil.copytree(assets, staging / "assets")

    execute("init")
    with closing(sqlite3.connect(source / "tickets.sqlite3")) as database:
        database.execute("PRAGMA journal_mode=WAL")
        database.execute("CREATE TABLE tickets(id INTEGER PRIMARY KEY, subject TEXT NOT NULL)")
        database.executemany("INSERT INTO tickets VALUES(?, ?)", [(1, "demo one"), (2, "demo two")])
        database.commit()

        def stage_database():
            with closing(sqlite3.connect(staging / "tickets.sqlite3")) as destination:
                database.backup(destination)

        stage_database()
        baseline, baseline_seconds = backup("baseline")
        database.execute("INSERT INTO tickets VALUES(3, 'included in recovery point')")
        database.commit()
        stage_database()
        snapshot, backup_seconds = backup("recovery-point")
        expected_manifest = artifact_manifest(staging)

        database.execute("INSERT INTO tickets VALUES(4, 'created after recovery point')")
        database.commit()
        live_ids_before_loss = read_db(source / "tickets.sqlite3")[1]

    wrong = execute("snapshots", password_file=wrong_password, check=False)
    if wrong.returncode == 0 or "wrong password" not in wrong.stderr.lower():
        raise RuntimeError("Wrong-password test did not fail with the expected error")

    execute("check", "--read-data")

    shutil.rmtree(source)
    shutil.rmtree(staging)
    if source.exists() or staging.exists():
        raise RuntimeError("Failed to remove the disposable source or staging copy")

    target = workspace / "restored"
    started = time.perf_counter()
    execute("restore", snapshot, "--target", str(target), "--verify")
    copies = list(target.rglob("tickets.sqlite3"))
    if len(copies) != 1:
        raise RuntimeError("Expected exactly one restored SQLite database")
    restored_manifest = artifact_manifest(copies[0].parent)
    integrity, recovered_ids = read_db(copies[0])
    restore_seconds = round(time.perf_counter() - started, 3)

    if restored_manifest != expected_manifest or integrity != "ok" or recovered_ids != [1, 2, 3]:
        raise RuntimeError("Restored files, permissions, or SQLite recovery point did not match")
    if baseline == snapshot or live_ids_before_loss != [1, 2, 3, 4]:
        raise RuntimeError("Two distinct snapshots and one post-backup write are expected")

    return {
        "tool": subprocess.check_output([restic, "version"], text=True, env=env).strip(),
        "scenario": "synthetic SQLite service and local Restic repository",
        "snapshots": {
            "baseline": baseline,
            "selected_recovery_point": snapshot,
        },
        "timings_seconds": {
            "baseline_backup": baseline_seconds,
            "recovery_point_backup": backup_seconds,
            "restore_and_verification": restore_seconds,
        },
        "checks": {
            "repository_check_read_data": "pass",
            "wrong_password_rejected": True,
            "disposable_source_and_staging_removed_before_restore": True,
            "files_matching_sha256_size_and_mode": len(restored_manifest),
            "bytes_restored": sum(item["bytes"] for item in restored_manifest.values()),
            "sqlite_integrity_check": integrity,
            "live_ticket_ids_before_loss": live_ids_before_loss,
            "restored_ticket_ids": recovered_ids,
            "post_snapshot_ticket_ids_missing": sorted(set(live_ids_before_loss) - set(recovered_ids)),
        },
        "restored_files": restored_manifest,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restic", default="restic", help="Path to the Restic executable.")
    args = parser.parse_args()
    binary = shutil.which(args.restic)
    if binary is None:
        parser.error("Restic was not found. Install it or pass --restic /path/to/restic.")
    with tempfile.TemporaryDirectory(prefix="backup-restore-lab-") as directory:
        print(json.dumps(drill(str(Path(binary).resolve()), Path(directory).resolve()), indent=2))


if __name__ == "__main__":
    main()
