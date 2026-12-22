# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks of the development environments per worktree (#768).

Docker is not needed: the tests run the pure parts of ``scripts/dev-env.sh`` and read the Compose
files, ``dev/dex.yaml`` and the Makefile, so the pieces cannot drift apart. The acceptance with real
containers (two worktrees at once) is done by hand, see ``docs/entwicklung.md``.
"""

import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts/dev-env.sh"


def script_output(*args: str, **env: str) -> str:
    """Runs ``scripts/dev-env.sh`` and returns what it prints.

    :param args: Command and arguments.
    :param env: Extra environment variables (``TUTTI_ENV``).
    :return: Standard output without the final line break.
    """
    result = subprocess.run(
        ["sh", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": os.environ["PATH"], **env},
    )
    return result.stdout.strip()


def test_script_has_valid_syntax() -> None:
    """``sh -n`` finds no syntax error."""
    subprocess.run(["sh", "-n", str(SCRIPT)], check=True)


def test_environment_name_comes_from_tutti_env_in_a_safe_form() -> None:
    """Upper case, slashes and dots turn into lower case letters and dashes."""
    assert script_output("name", TUTTI_ENV="Feature/768_Dev.Env") == "feature-768-dev-env"
    assert script_output("name", TUTTI_ENV="tutti-768") == "tutti-768"


def test_name_defaults_to_the_folder_of_the_worktree() -> None:
    """Without ``TUTTI_ENV`` the name is that of the folder the script lives in."""
    expected = re.sub(r"[^a-z0-9-]", "-", ROOT.name.lower()).strip("-")
    assert script_output("name") == expected


def test_dex_knows_the_callback_of_every_app_port() -> None:
    """Each port the script may give an app has its redirect URI at the shared Dex."""
    text = SCRIPT.read_text()
    first = int(re.search(r"^APP_PORT_FIRST=(\d+)", text, re.MULTILINE).group(1))
    last = int(re.search(r"^APP_PORT_LAST=(\d+)", text, re.MULTILINE).group(1))
    config = yaml.safe_load((ROOT / "dev/dex.yaml").read_text())
    uris = {uri for client in config["staticClients"] for uri in client["redirectURIs"]}
    wanted = {f"http://localhost:{port}/auth/callback" for port in range(first, last + 1)}
    assert wanted <= uris


def test_dev_overlay_has_a_free_database_port_and_no_dex() -> None:
    """The environment's Postgres gets a port Docker picks; Dex lives in its own stack."""
    overlay = yaml.safe_load((ROOT / "compose.dev.yaml").read_text())
    assert "dex" not in overlay["services"]
    assert overlay["services"]["db"]["ports"] == ["127.0.0.1::5432"]


def test_shared_dex_has_a_fixed_project_name_and_port() -> None:
    """Every environment finds the same Dex: project ``tutti-dex``, port 5556 on localhost."""
    dex = yaml.safe_load((ROOT / "compose.dex.yaml").read_text())
    assert dex["name"] == "tutti-dex"
    assert dex["services"]["dex"]["ports"] == ["127.0.0.1:5556:5556"]


def test_make_targets_use_the_environment_of_the_worktree() -> None:
    """``make test``, ``dev``, ``seed`` and ``screenshots`` run through the environment script."""
    makefile = (ROOT / "Makefile").read_text()
    assert "$(COMPOSE)" not in makefile
    for target in ("test", "dev", "seed", "screenshots", "migrate"):
        recipe = re.search(rf"^{target}:.*\n((?:\t.*\n)+)", makefile, re.MULTILINE).group(1)
        assert "$(ENV_RUN)" in recipe, target


def fake_repo(tmp_path: Path) -> tuple[Path, Path]:
    """Copies the script into a folder with a ``.env`` and stub ``docker`` and ``nc`` commands.

    :param tmp_path: Empty folder of the test.
    :return: The repository folder and the log of the docker calls.
    """
    repo = tmp_path / "Mein Worktree"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts/dev-env.sh").write_text(SCRIPT.read_text())
    (repo / ".env").write_text("POSTGRES_USER=tutti\nPOSTGRES_PASSWORD=geheim\nPOSTGRES_DB=tutti\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    docker = bin_dir / "docker"
    docker.write_text(
        f'#!/bin/sh\necho "$*" >> "{log}"\n'
        'case "$*" in *" port db 5432"*) echo "127.0.0.1:49153";; esac\n'
        'case "$*" in *" ps -q "*) ;; esac\n'
    )
    # No port is busy
    (bin_dir / "nc").write_text("#!/bin/sh\nexit 1\n")
    for stub in (docker, bin_dir / "nc"):
        stub.chmod(0o755)
    return repo, log


def run_fake(repo: Path, tmp_path: Path, *args: str) -> subprocess.CompletedProcess:
    """Runs the copied script with the stub commands first on the path.

    :param repo: Folder from ``fake_repo``.
    :param tmp_path: Folder of the test (holds the stub ``bin``).
    :param args: Command and arguments of the script.
    :return: The finished process.
    """
    return subprocess.run(
        ["sh", str(repo / "scripts/dev-env.sh"), *args],
        capture_output=True,
        text=True,
        env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
    )


def test_env_reads_the_published_port_and_names_the_test_database(tmp_path: Path) -> None:
    """The settings carry the port Docker picked, the free app port and the environment's names."""
    repo, log = fake_repo(tmp_path)
    result = run_fake(repo, tmp_path, "env")
    assert result.returncode == 0, result.stderr
    values = dict(line.removeprefix("export ").split("=", 1) for line in result.stdout.splitlines())
    base = "postgresql+psycopg://tutti:geheim@127.0.0.1:49153"
    assert values["DATABASE_URL"] == f"'{base}/tutti'"
    assert values["TEST_DATABASE_URL"] == f"'{base}/tutti_test_mein-worktree'".replace("-", "_")
    assert values["APP_PORT"] == "'8000'"
    assert values["BASE_URL"] == "'http://localhost:8000'"
    calls = log.read_text()
    assert "-p tutti-mein-worktree" in calls
    assert "compose.dex.yaml" in calls
    assert (repo / ".data/mein-worktree/app-port").read_text().strip() == "8000"


def test_passwords_with_special_characters_are_refused(tmp_path: Path) -> None:
    """A password that would break the URL or the sourced file stops the script with a note."""
    repo, _log = fake_repo(tmp_path)
    (repo / ".env").write_text("POSTGRES_USER=tutti\nPOSTGRES_PASSWORD=a'b@c\nPOSTGRES_DB=tutti\n")
    result = run_fake(repo, tmp_path, "up")
    assert result.returncode != 0
    assert "may only use" in result.stderr
