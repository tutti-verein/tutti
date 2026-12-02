# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guards the compose file and settings shown in ``docs/schnellstart.md``.

The quick start shows its own, smaller compose file (app and Postgres only) inline, so operators
can copy it from the website. Nothing runs it in CI, so these tests keep it in line with the app:
every variable it hands to the container is a setting the example ``compose.yaml`` knows, every
required value is filled by the ``.env`` or the secrets of the page, and the resulting environment
passes the start checks of :class:`tutti.config.Settings`.
"""

import re
from pathlib import Path

import yaml

from tutti.config import Settings

ROOT = Path(__file__).parent.parent
PAGE = ROOT / "docs" / "schnellstart.md"
# Stand-ins of the same shape for the secrets the page writes into .env.local
SECRETS = {
    "SECRET_KEY": "0" * 64,
    "POSTGRES_PASSWORD": "1" * 48,
    "OIDC_CLIENT_SECRET": "client-secret",
}
# Set by the image (Dockerfile ENV), not by the compose file
IMAGE_ENVIRONMENT = {"DATA_DIR": "/data"}
REFERENCE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?::([-?])([^}]*))?\}")
# A variable the shell block writes, as in printf 'SECRET_KEY=%s\n'
WRITTEN = re.compile(r"([A-Z][A-Z0-9_]*)=%s")


def code_blocks(language: str) -> list[str]:
    """Returns the fenced code blocks of the page in one language.

    :param language: info string of the fence, ``""`` for blocks without one
    :return: the contents of the blocks in page order
    """
    blocks: list[str] = []
    info: str | None = None
    lines: list[str] = []
    for line in PAGE.read_text().splitlines():
        if info is None and line.startswith("```"):
            info, lines = line[3:].strip(), []
        elif info is not None and line == "```":
            if info == language:
                blocks.append("\n".join(lines) + "\n")
            info = None
        elif info is not None:
            lines.append(line)
    return blocks


def quickstart_compose() -> dict:
    """Parses the compose file of the page.

    :return: the YAML of the only ``yaml`` block
    """
    (block,) = code_blocks("yaml")
    return yaml.safe_load(block)


def env_file() -> dict[str, str]:
    """Reads the ``.env`` the page shows (the plain block that sets ``BASE_URL``).

    :return: variable names and values
    """
    block = next(text for text in code_blocks("") if text.startswith("BASE_URL="))
    return dict(line.split("=", 1) for line in block.splitlines() if line)


def secret_names() -> set[str]:
    """Reads the names the page writes into ``.env.local``.

    :return: the variable names of the shell block that creates the file
    """
    block = next(text for text in code_blocks("bash") if ".env.local" in text)
    return set(WRITTEN.findall(block))


def resolve(value: str, variables: dict[str, str]) -> str:
    """Substitutes ``${NAME}``, ``${NAME:-default}`` and ``${NAME:?message}`` like Compose.

    :param value: a value from the compose file
    :param variables: the variables of ``.env`` and ``.env.local``
    :return: the value with every reference replaced
    :raises AssertionError: when a required variable is missing
    """

    def replace(match: re.Match[str]) -> str:
        name, kind, rest = match.groups()
        if variables.get(name):
            return variables[name]
        assert kind != "?", f"{name} is required but neither in .env nor in .env.local"
        return rest if kind == "-" else ""

    return REFERENCE.sub(replace, value)


def test_the_app_gets_only_known_settings() -> None:
    """Each variable of the quick start reaches the app in the example compose.yaml too."""
    example = yaml.safe_load((ROOT / "compose.yaml").read_text())
    known = set(example["x-tutti"]["environment"])
    passed = set(quickstart_compose()["services"]["tutti"]["environment"])
    assert passed <= known, sorted(passed - known)


def test_the_stand_ins_match_the_secrets_of_the_page() -> None:
    """The tests fill exactly the secrets the page tells operators to create."""
    assert secret_names() == set(SECRETS)


def test_the_page_fills_every_required_value() -> None:
    """Every ``${NAME:?…}`` of the compose file is set in ``.env`` or in ``.env.local``."""
    variables = env_file() | dict.fromkeys(secret_names(), "set")
    text = yaml.safe_dump(quickstart_compose())
    required = {name for name, kind, _ in REFERENCE.findall(text) if kind == "?"}
    assert required <= set(variables), sorted(required - set(variables))


def test_the_app_starts_with_this_environment() -> None:
    """The environment the app container gets passes the start checks of the settings."""
    variables = env_file() | SECRETS
    service = quickstart_compose()["services"]["tutti"]
    environment = {
        name: resolve(str(value), variables) for name, value in service["environment"].items()
    }
    environment |= IMAGE_ENVIRONMENT
    settings = Settings(
        _env_file=None, **{name.lower(): value for name, value in environment.items()}
    )
    assert settings.uses_https
    assert settings.valkey_url == ""
    assert settings.oidc_admin_groups == ["tutti-admins"]


def test_the_container_paths_match_the_image() -> None:
    """Data lands in the image's DATA_DIR and the proxy reaches the port the image exposes."""
    dockerfile = (ROOT / "Dockerfile").read_text()
    service = quickstart_compose()["services"]["tutti"]
    assert f"DATA_DIR={IMAGE_ENVIRONMENT['DATA_DIR']}" in dockerfile
    assert [volume.split(":")[1] for volume in service["volumes"]] == [
        IMAGE_ENVIRONMENT["DATA_DIR"]
    ]
    assert re.search(r"^EXPOSE 8000$", dockerfile, re.MULTILINE)
    assert [port.rsplit(":", 1)[1] for port in service["ports"]] == ["8000"]
