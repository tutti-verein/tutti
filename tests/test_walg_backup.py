# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the WAL-G backup profile (#142): the scripts under deploy/walg and compose.backup.yaml.

Docker is not available in the session container and in CI's test job, so the scripts run here
with a fake ``wal-g`` (and ``postgres``) in PATH that records its arguments and writes a file
the way ``backup-fetch`` would. Whether WAL-G really archives and restores is tested by hand
with Docker, see docs/sicherung-und-updates.md.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
WALG_DIR = ROOT / "deploy" / "walg"
COMPOSE = ROOT / "compose.backup.yaml"

# Records its arguments; FAKE_FAIL names a command that fails, FAKE_AUTO_CONF is the
# postgresql.auto.conf that backup-fetch writes (a backup carries the one of its server)
FAKE_WALG = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
if [ "$1" = "${FAKE_FAIL:-}" ]; then
  exit 1
fi
if [ "$1" = backup-fetch ]; then
  echo 18 > "$2/PG_VERSION"
  printf '%s\\n' "${FAKE_AUTO_CONF:-# from the backup}" > "$2/postgresql.auto.conf"
fi
"""

FAKE_POSTGRES = """#!/bin/sh
echo "postgres $*" >> "$FAKE_LOG"
"""

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")


def fake_bin(tmp_path: Path) -> tuple[Path, Path]:
    """Puts a fake wal-g and postgres into a directory for PATH.

    :param tmp_path: Directory of the test.
    :return: The directory with the fakes and the log file they append their arguments to.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("wal-g", FAKE_WALG), ("postgres", FAKE_POSTGRES)):
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)
    return bin_dir, tmp_path / "calls.log"


def run_script(name: str, tmp_path: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Runs one script of deploy/walg with the fakes first in PATH.

    :param name: File name of the script.
    :param tmp_path: Directory of the test.
    :param env: Additional environment variables.
    :return: The finished process with its output.
    """
    bin_dir, log = fake_bin(tmp_path)
    environment = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(log),
        # The scripts source recovery.sh from the image; here from the checkout
        "WALG_SCRIPTS": str(WALG_DIR),
        # restore.sh hands the files to the database user; here to whoever runs the test
        "WALG_PG_OWNER": f"{os.getuid()}:{os.getgid()}",
        **env,
    }
    return subprocess.run(
        ["sh", str(WALG_DIR / name)], env=environment, capture_output=True, text=True, check=False
    )


def test_restore_fetches_the_backup_and_prepares_point_in_time_recovery(tmp_path: Path) -> None:
    """The newest backup lands in the empty directory, recovery stops at the target and promotes."""
    pgdata = tmp_path / "18" / "docker"

    result = run_script(
        "restore.sh",
        tmp_path,
        WALG_RESTORE_PGDATA=str(pgdata),
        WALG_RESTORE_TARGET_TIME="2026-11-30 14:05:00+01",
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "calls.log").read_text() == f"backup-fetch {pgdata} LATEST\n"
    assert (pgdata / "recovery.signal").exists()
    assert oct(pgdata.stat().st_mode & 0o777) == "0o700"
    conf = (pgdata / "postgresql.auto.conf").read_text()
    assert conf.startswith("# from the backup\n")
    assert 'restore_command = \'/opt/walg/wal-g wal-fetch "%f" "%p"\'' in conf
    assert "recovery_target_time = '2026-11-30 14:05:00+01'" in conf
    assert "recovery_target_action = 'promote'" in conf


def test_restore_without_target_replays_everything_from_the_named_backup(tmp_path: Path) -> None:
    """Without a point in time there is no target line, a named backup is passed through."""
    pgdata = tmp_path / "data"

    result = run_script(
        "restore.sh",
        tmp_path,
        WALG_RESTORE_PGDATA=str(pgdata),
        WALG_RESTORE_BACKUP="base_000000010000000000000004",
    )

    assert result.returncode == 0, result.stderr
    assert "backup-fetch" in (tmp_path / "calls.log").read_text()
    assert "base_000000010000000000000004" in (tmp_path / "calls.log").read_text()
    assert "recovery_target_time" not in (pgdata / "postgresql.auto.conf").read_text()


def test_restore_never_writes_into_a_data_directory_with_files(tmp_path: Path) -> None:
    """A forgotten old directory stops the restore before WAL-G runs."""
    pgdata = tmp_path / "data"
    pgdata.mkdir()
    (pgdata / "PG_VERSION").write_text("18\n")

    result = run_script("restore.sh", tmp_path, WALG_RESTORE_PGDATA=str(pgdata))

    assert result.returncode == 1
    assert "not empty" in result.stderr
    assert not (tmp_path / "calls.log").exists()
    assert (pgdata / "PG_VERSION").read_text() == "18\n"


def test_restore_drops_the_recovery_target_of_an_earlier_restore(tmp_path: Path) -> None:
    """A backup taken after a restore to a point in time must not stop at that old target."""
    pgdata = tmp_path / "data"
    old = "\n".join(
        [
            "shared_buffers = '256MB'",
            'restore_command = \'/old/wal-g wal-fetch "%f" "%p"\'',
            "recovery_target_time = '2026-01-01 00:00:00+01'",
            "recovery_target_action = 'promote'",
        ]
    )

    result = run_script("restore.sh", tmp_path, WALG_RESTORE_PGDATA=str(pgdata), FAKE_AUTO_CONF=old)

    assert result.returncode == 0, result.stderr
    conf = (pgdata / "postgresql.auto.conf").read_text()
    assert "shared_buffers = '256MB'" in conf
    assert "/old/wal-g" not in conf
    assert "2026-01-01" not in conf
    assert conf.count("recovery_target_action") == 1


def make_data_directories(root: Path, *majors: str) -> None:
    """Creates data directories like those of the Postgres images below a root.

    :param root: Stand-in for /var/lib/postgresql.
    :param majors: Majors to create, each with a PG_VERSION file.
    """
    for major in majors:
        directory = root / major / "docker"
        directory.mkdir(parents=True)
        (directory / "PG_VERSION").write_text(f"{major}\n")


def test_backup_pushes_the_newest_major_and_applies_the_retention(tmp_path: Path) -> None:
    """After an upgrade the old major lies next to the new one; the newest is backed up."""
    root = tmp_path / "pg"
    make_data_directories(root, "9", "17", "18")

    result = run_script(
        "backup.sh", tmp_path, WALG_PG_ROOT=str(root), WALG_BACKUP_ONCE="true", WALG_RETAIN_FULL="3"
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "calls.log").read_text().splitlines() == [
        f"backup-push {root}/18/docker",
        "delete retain FULL 3 --confirm",
        "backup-list",
    ]


def test_a_failed_backup_counts_as_failed(tmp_path: Path) -> None:
    """A failing backup-push stops the round, nothing is deleted and the exit code says so."""
    root = tmp_path / "pg"
    make_data_directories(root, "18")

    result = run_script(
        "backup.sh",
        tmp_path,
        WALG_PG_ROOT=str(root),
        WALG_BACKUP_ONCE="true",
        FAKE_FAIL="backup-push",
    )

    assert result.returncode != 0
    assert (tmp_path / "calls.log").read_text().splitlines() == [f"backup-push {root}/18/docker"]


def test_backup_without_data_directory_fails(tmp_path: Path) -> None:
    """Without a data directory there is nothing to push."""
    result = run_script(
        "backup.sh", tmp_path, WALG_PG_ROOT=str(tmp_path / "empty"), WALG_BACKUP_ONCE="true"
    )

    assert result.returncode == 1
    assert "No data directory" in result.stderr
    assert not (tmp_path / "calls.log").exists()


def test_restore_check_db_starts_a_scratch_database_without_archiving(tmp_path: Path) -> None:
    """The check empties its own directory, replays all WAL and never archives into the store."""
    pgdata = tmp_path / "restore-check"
    pgdata.mkdir()
    (pgdata / "left-over").write_text("from a former check")
    bin_dir_walg = tmp_path / "bin" / "wal-g"

    result = run_script(
        "restore-check-db.sh",
        tmp_path,
        RESTORE_CHECK_PGDATA=str(pgdata),
        WALG_BIN=str(bin_dir_walg),
    )

    assert result.returncode == 0, result.stderr
    assert not (pgdata / "left-over").exists()
    assert (pgdata / "recovery.signal").exists()
    calls = (tmp_path / "calls.log").read_text().splitlines()
    assert calls[0] == f"backup-fetch {pgdata} LATEST"
    assert calls[1].startswith(f"postgres -D {pgdata} -c archive_mode=off")
    conf = (pgdata / "postgresql.auto.conf").read_text()
    assert "recovery_target_time" not in conf
    assert "recovery_target_action = 'promote'" in conf


def compose_services() -> dict:
    """Reads the services of compose.backup.yaml.

    :return: Services by name.
    """
    return yaml.safe_load(COMPOSE.read_text())["services"]


def test_database_archives_every_wal_segment_with_walg() -> None:
    """The db override switches archiving on and mounts the binary walg-install copies."""
    db = compose_services()["db"]

    command = " ".join(db["command"])
    assert "archive_mode=on" in command
    assert "archive_command=/opt/walg/wal-g wal-push %p" in command
    assert "walg-bin:/opt/walg:ro" in db["volumes"]
    assert db["depends_on"]["walg-install"]["condition"] == "service_completed_successfully"


def test_backup_reads_the_data_directory_read_only() -> None:
    """walg-backup reads the files at the path of the db container and must not change them."""
    volume = compose_services()["walg-backup"]["volumes"][0]

    assert volume["target"] == "/var/lib/postgresql"
    assert volume["read_only"] is True


def test_restore_services_only_run_with_their_profile() -> None:
    """Restore and check never start with a plain "up"."""
    services = compose_services()

    assert services["walg-restore"]["profiles"] == ["restore"]
    assert services["restore-check-db"]["profiles"] == ["restore-check"]
    assert services["restore-check"]["profiles"] == ["restore-check"]
    assert "restore-check-data:/var/lib/postgresql" in services["restore-check-db"]["volumes"]


def test_restore_check_runs_the_postgres_of_the_database() -> None:
    """Both compose files default to the same Postgres, or the check fails on a good backup.

    The restore script writes into the directory of the major, so its default has to follow.
    """
    main = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]["db"]["image"]
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    major = re.search(r":-(\d+)-", main).group(1)

    assert services["restore-check-db"]["image"] == main
    assert services["walg-restore"]["environment"]["PG_MAJOR"] == (
        f"${{WALG_RESTORE_PG_MAJOR:-{major}}}"
    )


def test_restore_check_gets_the_keys_of_the_encrypted_values() -> None:
    """Without the keys the check could not tell whether they open the backup (#1095)."""
    environment = yaml.safe_load(COMPOSE.read_text())["services"]["restore-check"]["environment"]

    assert environment["DATA_ENCRYPTION_KEY"] == "${DATA_ENCRYPTION_KEY:-}"
    assert environment["DATA_ENCRYPTION_KEY_PREVIOUS"] == "${DATA_ENCRYPTION_KEY_PREVIOUS:-}"


@pytest.mark.parametrize(
    "name", ["walg-install", "walg-backup", "walg-restore", "restore-check-db", "restore-check"]
)
def test_new_services_are_hardened_and_limited(name: str) -> None:
    """Every new service follows the security rules: no new privileges, limits, no root.

    :param name: Service in compose.backup.yaml.
    """
    raw = yaml.safe_load(COMPOSE.read_text())
    service = raw["services"][name]
    limits = {**raw["x-walg-limits"], **service}

    assert "no-new-privileges=true" in limits["security_opt"]
    assert limits["deploy"]["resources"]["limits"]["memory"]
    # Only the restore needs root, see the comment there
    if name != "walg-restore":
        assert service.get("user", "70:70") != "0:0"


def test_every_walg_variable_is_in_the_examples_and_the_docs() -> None:
    """Variables the override reads are listed in .env.example and docs/konfiguration.md."""
    text = COMPOSE.read_text()
    variables = set(re.findall(r"\$\{(WALG_[A-Z0-9_]+)", text))
    example = (ROOT / ".env.example").read_text()
    docs = (ROOT / "docs" / "konfiguration.md").read_text()

    assert variables
    for variable in variables - {"WALG_S3_SECRET_ACCESS_KEY"}:
        assert re.search(rf"^{variable}=", example, re.MULTILINE), variable
    assert not re.search(r"^WALG_S3_SECRET_ACCESS_KEY=", example, re.MULTILINE)
    for variable in variables:
        assert f"`{variable}`" in docs, variable


def test_image_copies_every_script_and_pins_walg() -> None:
    """The Dockerfile copies exactly the scripts in deploy/walg and checks the source archive."""
    dockerfile = (WALG_DIR / "Dockerfile").read_text()
    copied = re.search(r"COPY --chmod=0755 (.+) /usr/local/bin/", dockerfile).group(1).split()

    assert sorted(copied) == sorted(path.name for path in WALG_DIR.glob("*.sh"))
    assert re.search(r"ARG WALG_SHA256=[0-9a-f]{64}\n", dockerfile)
    assert "sha256sum -c" in dockerfile
    assert "CGO_ENABLED=0" in dockerfile
