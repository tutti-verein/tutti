# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that keep the Helm chart (deploy/helm) and the app in step.

Helm is not available in the test CI, so the chart files are read as text. The tests catch a
setting that was renamed in the app but not in the chart, a role that start.sh no longer knows, a
probe path that is no route, and a smoke test that imports names which no longer exist.
"""

import re
import runpy
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text as sql
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_mcp_server import mcp_client
from tutti.config import Settings
from tutti.mcp_setup import MCP_PATH

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "deploy" / "helm" / "tutti"
HELPERS = CHART / "templates" / "_helpers.tpl"


def _images(text: str) -> dict[str, str]:
    """Reads the images of a Compose file or manifest, a Compose default counts as the tag.

    :param text: Content of the file.
    :return: Tag by image name, e.g. ``{"valkey/valkey": "9-alpine"}``.
    """
    pattern = r"^\s+image: ([\w./-]+):(?:\$\{\w+:-)?([\w.-]+)"
    return dict(re.findall(pattern, text, re.MULTILINE))


def test_kind_test_runs_the_versions_of_the_compose() -> None:
    """The kind test takes the Postgres and Valkey a new installation gets (#1337)."""
    compose = _images((ROOT / "compose.yaml").read_text())
    kind = _images((ROOT / "deploy" / "helm" / "kind" / "dependencies.yaml").read_text())
    for image in ("pgautoupgrade/pgautoupgrade", "valkey/valkey"):
        assert kind[image] == compose[image]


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


def test_every_secret_of_the_app_is_named_for_the_chart() -> None:
    """values.yaml and the README name every secret of the app the web and worker pods read (#1098).

    A new setting whose name ends like a secret has to be named in both.
    """
    secrets = {
        name.upper()
        for name in Settings.model_fields
        if re.search(r"(_key|_secret|_password|_token|_previous)$", name)
    }
    assert {"DATA_ENCRYPTION_KEY", "SMTP_PASSWORD"} <= secrets
    for path in (CHART / "values.yaml", ROOT / "deploy" / "helm" / "README.md"):
        text = path.read_text()
        assert sorted(name for name in secrets if name not in text) == [], path.name


def test_worker_keeps_one_pod_and_keda_counts_both_queues(db_session: Session) -> None:
    """No value scales the worker to zero, and KEDA counts imports and folders (#1098)."""
    worker = yaml.safe_load((CHART / "values.yaml").read_text())["worker"]
    checked = _define("tutti.validate").split("$pods := dict")[1].split("}}")[0]
    names = re.findall(r'"(worker\.[\w.]+)"', checked)
    assert names == ["worker.replicas", "worker.autoscaling.minReplicas", "worker.keda.minReplicas"]
    assert {worker["replicas"], worker["autoscaling"]["minReplicas"]} == {1}
    assert worker["keda"]["minReplicas"] == 1
    query = worker["keda"]["postgresql"]["query"]
    assert {"import_jobs", "folder_exports"} == set(re.findall(r"FROM (\w+)", query))
    assert db_session.scalar(sql(query)) == 0


def test_stop_timeout_in_the_chart_matches_the_app() -> None:
    """The comments name the real waiting time, and Kubernetes waits longer than the worker."""
    seconds = Settings.model_fields["import_stop_timeout_seconds"].default
    values = (CHART / "values.yaml").read_text()
    assert yaml.safe_load(values)["worker"]["terminationGracePeriodSeconds"] > seconds
    for source in (values, (CHART / "templates" / "worker.yaml").read_text()):
        assert f"up to {seconds:g} s" in source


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
    for template in ("web.yaml", "worker.yaml", "migration-job.yaml", "mcp.yaml"):
        text = (CHART / "templates" / template).read_text()
        found = re.findall(r'command: \["sh", "scripts/start\.sh", "(\w+)"\]', text)
        assert found, f"{template} starts no role"
        roles.update(found)
    assert roles == {"web", "worker", "migrate", "mcp"}
    assert roles <= branches


def test_probe_paths_are_routes_of_the_app(client: TestClient) -> None:
    """The liveness and readiness paths of web.yaml answer 200 in the app."""
    text = (CHART / "templates" / "web.yaml").read_text()
    paths = set(re.findall(r"path: (/\S+)", text))
    assert paths == {"/health/live", "/health/ready"}
    for path in paths:
        assert client.get(path).status_code == 200, path


def _mcp_ingress_paths() -> list[str]:
    """Returns the paths the Ingress hands to the MCP server (``tutti.mcpIngressPaths``).

    :return: The path prefixes in template order.
    """
    return re.findall(r'"(/[^"]*)"', _define("tutti.mcpIngressPaths"))


def test_mcp_ingress_paths_cover_the_sign_in(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A client finds the endpoint and the metadata a refused request names (#382)."""
    paths = _mcp_ingress_paths()
    assert MCP_PATH in paths
    with mcp_client(app, settings, db_session, FakeIdp()) as mcp:
        refused = mcp.post(MCP_PATH, json={})
        assert refused.status_code == 401
        metadata = re.search(
            r'resource_metadata="https?://[^/"]+(/[^"]+)"', refused.headers["www-authenticate"]
        ).group(1)
        assert any(metadata.startswith(f"{path}/") for path in paths)
        assert mcp.get(metadata).status_code == 200


def test_mcp_ingress_paths_hide_no_route_of_the_app(client: TestClient) -> None:
    """On the host of the app the paths of the MCP server belong to nothing else."""
    for path in _mcp_ingress_paths():
        for address in (path, f"{path}/x"):
            assert client.get(address).status_code == 404, address


def test_mcp_probes_restart_no_pod_while_the_database_is_away(
    app: FastAPI, settings: Settings, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Readiness of mcp.yaml asks for the database, start and liveness do without it."""
    text = (CHART / "templates" / "mcp.yaml").read_text()
    probes = dict(re.findall(r"(\w+)Probe:\n\s+httpGet:\n\s+path: (/\S+)", text))
    assert set(probes) == {"startup", "liveness", "readiness"}

    def outage() -> Session:
        """Stands in for the session factory while the database is away."""
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    with mcp_client(app, settings, db_session, FakeIdp()) as mcp:
        assert {mcp.get(path).status_code for path in probes.values()} == {200}
        monkeypatch.setattr(app.state, "session_factory", outage)
        assert mcp.get(probes["readiness"]).status_code == 503
        assert mcp.get(probes["startup"]).status_code == 200
        assert mcp.get(probes["liveness"]).status_code == 200


def test_mcp_container_gets_no_client_secret() -> None:
    """The MCP container empties OIDC_CLIENT_SECRET, as the Compose service does."""
    text = (CHART / "templates" / "mcp.yaml").read_text()
    assert re.search(r'- name: OIDC_CLIENT_SECRET\n\s+value: ""\n', text)
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    assert compose["services"]["mcp"]["environment"]["OIDC_CLIENT_SECRET"] == ""


def test_mcp_values_used_by_the_templates_exist() -> None:
    """Every ``.Values.mcp…`` of the templates is a value of the chart, so none renders empty."""
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    templates = [*(CHART / "templates").glob("*.yaml"), HELPERS, CHART / "templates" / "NOTES.txt"]
    text = "\n".join(path.read_text() for path in templates)
    used = set(re.findall(r"\.Values\.(mcp[\w.]*)", text))
    assert {"mcp.enabled", "mcp.audience", "mcp.ingress.host"} <= used
    for name in sorted(used):
        value = values
        for key in name.split("."):
            assert isinstance(value, dict) and key in value, name
            value = value[key]


def test_mcp_setups_that_cannot_work_are_refused() -> None:
    """With the MCP server on, the chart checks its audience and a volume every pod can mount."""
    checks = _define("tutti.validate").split("{{- if .Values.mcp.enabled }}")[1]
    checks = checks.split("$reserved")[0]
    assert 'required "mcp.audience is required' in checks
    assert "eq $audience .Values.oidc.clientId" in checks
    assert '"OIDC_API_AUDIENCE"' in checks
    assert '(ne .Values.persistence.accessMode "ReadWriteMany")' in checks
    assert checks.count("{{- fail ") == 2
    assert 'include "tutti.validate"' in (CHART / "templates" / "mcp.yaml").read_text()


def test_mcp_variables_moved_out_of_config_are_named_in_the_readme() -> None:
    """The README says where the MCP variables go that ``config`` refuses."""
    readme = (ROOT / "deploy" / "helm" / "README.md").read_text()
    for name in ("config.MCP_OIDC_AUDIENCE", "config.MCP_PUBLIC_URL"):
        assert f"`{name}`" in readme, name
    for name in ("mcp.audience", "mcp.publicUrl"):
        assert f"`{name}`" in readme, name


def test_mcp_server_is_off_by_default() -> None:
    """Without a decision of the operator the chart installs no MCP server."""
    mcp = yaml.safe_load((CHART / "values.yaml").read_text())["mcp"]
    assert mcp["enabled"] is False
    assert mcp["ingress"]["host"] == ""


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
