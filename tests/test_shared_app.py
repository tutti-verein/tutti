# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks that the app shared by the tests of a worker comes back clean for every test (#348).

The fixture ``app`` hands out one app built per worker; whatever a test changes on it must be gone
before the next test, or tests start to depend on their order.
"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import SharedApp
from tutti.config import Settings
from tutti.db import get_db


def test_reset_undoes_state_routes_and_overrides(
    shared_app: SharedApp, settings: Settings, db_session: Session
) -> None:
    """A replaced state entry, an added route and an override are gone after the reset."""
    app = shared_app.reset(settings, db_session)
    built_factory = app.state.session_factory

    @app.get("/_test/left-over")
    def left_over() -> dict[str, bool]:
        """Route a test adds for itself.

        :return: A marker.
        """
        return {"left": True}

    with TestClient(app) as client:
        # Changed once the app runs, the lifespan still needs the real session factory
        app.state.session_factory = lambda: None
        app.state.left_over = True
        app.dependency_overrides[Settings] = lambda: None
        assert client.get("/_test/left-over").status_code == 200

    app = shared_app.reset(settings, db_session)

    assert app.state.session_factory is built_factory
    assert not hasattr(app.state, "left_over")
    assert set(app.dependency_overrides) == {get_db}
    with TestClient(app) as client:
        assert client.get("/_test/left-over").status_code == 404


def test_reset_applies_the_settings_of_the_test(
    shared_app: SharedApp, settings: Settings, db_session: Session
) -> None:
    """Settings and what is built from them come from the test, not from the build."""
    other = settings.model_copy(update={"rate_limits": "login=1/60"})

    app = shared_app.reset(other, db_session)

    assert app.state.settings is other
    assert app.state.token_verifier is not shared_app.state["token_verifier"]
    assert app.state.rate_limits != shared_app.state["rate_limits"]
