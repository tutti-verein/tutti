# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that keep the Helm chart (deploy/helm) and the app in step.

Helm is not available in the test CI, so the chart files are read as text. The tests catch a
setting that was renamed in the app but not in the chart, a role that start.sh no longer knows, a
probe path that is no route, and a smoke test that imports names which no longer exist.
"""

import re
import runpy
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from tutti.config import Settings

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "deploy" / "helm" / "tutti"
HELPERS = CHART / "templates" / "_helpers.tpl"


def _define(name: str) -> str:
    """Returns the body of one named template of _helpers.tpl.

    :param name: Template name, e.g. ``tutti.env``.
    :return: Text between its define and its end line.
    """
    text = HELPERS.read_text()
    match = re.search(
        r'\{\{-? define "' + re.escape(name) + r'" -?\}\}(.*?)\n\{\{-? end \}\}\n(?:\n|$)',
        text,
        re.S,
    )
    assert match, f"template {name} not found"
    return match.group(1)


def _fixed_env_names() -> list[str]:
    """Returns the variables tutti.env sets itself, without those from the ``config`` loop.

    :return: Variable names in template order.
    """
    body = _define("tutti.env").split("range $key, $value := $v.config")[0]
    return re.findall(r"^- name: ([A-Z0-9_]+)$", body, re.M)


def _is_setting(name: str) -> bool:
    """Tells whether the app knows an environment variable.

    :param name: Variable name in upper case.
    :return: True when it is a field of Settings or documented in docs/konfiguration.md.
    """
    documented = (ROOT / "docs" / "konfiguration.md").read_text()
    return name.lower() in Settings.model_fields or f"`{name}`" in documented


def test_chart_env_variables_are_settings_of_the_app() -> None:
    """Every variable the chart sets is a Settings field or documented in konfiguration.md."""
    names = _fixed_env_names()
    assert "BASE_URL" in names and "DATA_DIR" in names
    unknown = [name for name in names if not _is_setting(name)]
    assert unknown == []


def test_reserved_list_matches_the_fixed_chart_env() -> None:
    """The names ``config`` may not override are exactly the ones tutti.env sets itself."""
    validate = _define("tutti.validate")
    reserved = re.search(r"\$reserved := list (.*?) \}\}", validate).group(1)
    assert sorted(re.findall(r'"([A-Z0-9_]+)"', reserved)) == sorted(_fixed_env_names())


def test_documented_secret_keys_are_settings_of_the_app() -> None:
    """The keys the comment above ``secrets:`` lists are Settings fields or documented."""
    values = (CHART / "values.yaml").read_text()
    comment = values.split("\nsecrets:")[0].rsplit("\n\n", 1)[-1]
    keys = re.findall(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b", comment)
    assert {"SECRET_KEY", "OIDC_CLIENT_SECRET", "DATABASE_URL"} <= set(keys)
    assert [key for key in keys if not _is_setting(key)] == []


def test_smoke_script_imports_without_running() -> None:
    """The kind smoke test still imports its names from the app and does nothing on import."""
    namespace = runpy.run_path(
        str(ROOT / "deploy" / "helm" / "kind" / "smoke.py"), run_name="smoke"
    )
    for name in ("create_job", "part_pdf", "s3_client", "Membership", "queue_job"):
        assert callable(namespace[name]) or name == "Membership"


def test_chart_roles_exist_in_start_script() -> None:
    """Every role the templates pass to start.sh has a case branch there."""
    script = (ROOT / "scripts" / "start.sh").read_text()
    branches = set(re.findall(r"^\s+(\w+)\)$", script, re.M))
    roles = set()
    for template in ("web.yaml", "worker.yaml", "migration-job.yaml"):
        text = (CHART / "templates" / template).read_text()
        found = re.findall(r'command: \["sh", "scripts/start\.sh", "(\w+)"\]', text)
        assert found, f"{template} starts no role"
        roles.update(found)
    assert roles == {"web", "worker", "migrate"}
    assert roles <= branches


def test_probe_paths_are_routes_of_the_app(client: TestClient) -> None:
    """The liveness and readiness paths of web.yaml answer 200 in the app."""
    text = (CHART / "templates" / "web.yaml").read_text()
    paths = set(re.findall(r"path: (/\S+)", text))
    assert paths == {"/health/live", "/health/ready"}
    for path in paths:
        assert client.get(path).status_code == 200, path


CNPG_MANIFESTS = [
    ROOT / "deploy" / "helm" / "cnpg" / "cluster.yaml",
    ROOT / "deploy" / "helm" / "cnpg" / "recovery.yaml",
    ROOT / "deploy" / "helm" / "kind" / "cnpg.yaml",
]


def _documents(path: Path) -> list[dict]:
    """Reads every YAML document of a manifest.

    :param path: Manifest file.
    :return: The documents, empty ones left out.
    """
    return [document for document in yaml.safe_load_all(path.read_text()) if document]


def _clusters(path: Path) -> list[dict]:
    """Returns the CloudNativePG clusters of a manifest.

    :param path: Manifest file.
    :return: Documents of kind Cluster.
    """
    return [document for document in _documents(path) if document["kind"] == "Cluster"]


def test_cnpg_manifests_use_one_pinned_image() -> None:
    """Example, restore and kind test run the same full tag of the operator's image (#142)."""
    images = {
        cluster["spec"]["imageName"] for path in CNPG_MANIFESTS for cluster in _clusters(path)
    }

    assert len(images) == 1, images
    assert re.fullmatch(
        r"ghcr\.io/cloudnative-pg/postgresql:\d+\.\d+-(standard|minimal)-[a-z]+", images.pop()
    )


def test_cnpg_clusters_archive_wal_with_the_plugin() -> None:
    """Every cluster archives its WAL through the Barman Cloud Plugin into the object store."""
    for path in CNPG_MANIFESTS:
        stores = {d["metadata"]["name"] for d in _documents(path) if d["kind"] == "ObjectStore"}
        for cluster in _clusters(path):
            (plugin,) = cluster["spec"]["plugins"]
            assert plugin["name"] == "barman-cloud.cloudnative-pg.io"
            assert plugin["isWALArchiver"] is True
            assert not stores or plugin["parameters"]["barmanObjectName"] in stores


def test_cnpg_restore_never_archives_into_the_history_of_its_source() -> None:
    """The restored cluster reads the old server's backups and writes under its own name."""
    (cluster,) = _clusters(CNPG_MANIFESTS[1])
    spec = cluster["spec"]
    (source,) = spec["externalClusters"]

    assert spec["bootstrap"]["recovery"]["source"] == source["name"]
    assert source["plugin"]["parameters"]["serverName"] == "tutti-db"
    assert spec["plugins"][0]["parameters"]["serverName"] == cluster["metadata"]["name"]


def test_cnpg_versions_in_readme_match_the_kind_test() -> None:
    """The install commands of the README name the versions run.sh --cnpg tests."""
    run_sh = (ROOT / "deploy" / "helm" / "kind" / "run.sh").read_text()
    readme = (ROOT / "deploy" / "helm" / "README.md").read_text()

    for name in ("cert_manager_version", "cnpg_chart_version", "barman_plugin_version"):
        version = re.search(rf"^{name}=(\S+)$", run_sh, re.M).group(1)
        assert version in readme, name


def test_database_secret_value_is_documented() -> None:
    """database.existingSecret is a value of the chart and named in the README."""
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    readme = (ROOT / "deploy" / "helm" / "README.md").read_text()

    assert values["database"] == {"existingSecret": "", "key": "uri"}
    assert "`database.existingSecret`" in readme
