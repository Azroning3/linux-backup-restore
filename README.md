# Linux Backup & Restore Drill

- **Scenario** · Recover a small SQLite-backed application after losing its data directory
- **Tools** · Restic 0.18.1, Python 3, SQLite Online Backup API, SHA-256
- **Scope** · Disposable local directories and generated data

A backup job can finish successfully while leaving important questions unanswered. This drill tests whether a selected snapshot can be restored, whether its files and permissions match, and which application records are available afterward.

## Recovery flow

```mermaid
flowchart LR
    Live["Synthetic source<br/>SQLite in WAL mode + three asset files"]
    Stage["Staged SQLite backup<br/>+ asset copies"]
    Repo["Encrypted Restic repository<br/>baseline and recovery-point snapshots"]
    Target["Restore into a fresh directory"]
    Proof["SHA-256, size, mode<br/>SQLite integrity and expected rows"]

    Live -->|"SQLite Online Backup API"| Stage
    Stage -->|"Two tagged backups"| Repo
    Repo -->|"Explicit snapshot ID"| Target
    Target --> Proof
```

## What I tested

1. Created a synthetic ticket database in WAL mode and three files. Staged the database through SQLite's Online Backup API while its source connection was open. [SQLite Backup API](https://www.sqlite.org/backup.html)
2. Created a baseline snapshot with two records. Added a third record and captured the second snapshot, tagged `recovery-point`.
3. Added a fourth record after the second snapshot. Checked that a different password was rejected and ran `restic check --read-data` to read and verify the repository data. [Restic repository checks](https://restic.readthedocs.io/en/stable/045_working_with_repos.html)
4. Removed the temporary source and staging directories. Restored the second snapshot by ID into a new directory and verified the restored files and database. [Restic restore documentation](https://restic.readthedocs.io/en/stable/050_restore.html)

## Observed results

| Check | Result |
| --- | --- |
| Baseline snapshot | 2 records, 0.905 s to back up |
| Selected recovery point | 3 records, 0.677 s to back up |
| Repository data verification | Passed |
| Attempt with a different password | Rejected |
| Restored files | 4 of 4 matched SHA-256, size and file mode |
| Data restored | 8.01 MiB |
| SQLite integrity and records | `ok` with records 1, 2 and 3 |
| Write after the recovery point | Record 4 was absent after restoration, as expected |
| Restore and verification | 0.844 s in this local run |

The recovery point retained every record captured in the selected snapshot. The one later write demonstrates the gap between backups. The measured restore time covers local file recovery and verification for this dataset. Restarting an application, restoring over a network, and recovering from total disk loss were outside the drill.

## Reproduce

Install Restic, then run the script with Python 3.11 or later:

```bash
python3 run_lab.py
```

To use a Restic binary without installing it system-wide:

```bash
python3 run_lab.py --restic /path/to/restic
```

The script creates a fresh temporary workspace and a randomly generated repository password for each run. It builds its own local repository, creates and removes only its synthetic fixtures, and prints verification evidence as JSON. A failed check exits nonzero. The repository, password and restored files are cleaned up at the end. No running service, production data, SSH connection, or remote storage is involved.

See [verification.json](verification.json) for the recorded run and [run_lab.py](run_lab.py) for the reproducible procedure.
