"""Fixtures for the Adlerlicht tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adlerlicht_de.const import (
    CONF_BUNDESLAND,
    CONF_CATEGORIES,
    CONF_CITY,
    CONF_CITY_PATH,
    CONF_MAX_REPORTS,
    CONF_RADIUS,
    DOMAIN,
)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading of the custom integration in every test."""
    return


@pytest.fixture(name="search_body")
def search_body_fixture() -> dict[str, Any]:
    """Return what the site search answers for Gera, as a mutable dictionary."""
    return json.loads((FIXTURES / "search.json").read_text(encoding="utf-8"))


@pytest.fixture(name="details")
def details_fixture() -> dict[str, dict[str, Any]]:
    """Return the report details by id, as a mutable dictionary."""
    return json.loads((FIXTURES / "crimes.json").read_text(encoding="utf-8"))


@pytest.fixture(name="suggest_payload")
def suggest_payload_fixture() -> str:
    """Return a stub response of the location suggest endpoint."""
    return json.dumps(
        {
            "suggestions": [
                {
                    "kind": "city",
                    "label": "Gera",
                    "href": "/gera",
                    "filter": {"city": "Gera", "bundesland": "Thüringen"},
                },
                # No page of its own, so it cannot be polled.
                {"kind": "city", "label": "Geratal", "href": None},
                {"kind": "street", "label": "Geraer Straße", "href": None},
            ]
        }
    )


@pytest.fixture(name="config_entry")
def config_entry_fixture() -> MockConfigEntry:
    """Return a configured entry for Gera."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Gera",
        unique_id="/gera",
        data={
            CONF_CITY: "Gera",
            CONF_CITY_PATH: "/gera",
            CONF_BUNDESLAND: "Thüringen",
        },
        options={CONF_CATEGORIES: [], CONF_RADIUS: 0, CONF_MAX_REPORTS: 20},
    )


@pytest.fixture(name="mock_get")
def mock_get_fixture(
    search_body: dict[str, Any], details: dict[str, dict[str, Any]], suggest_payload: str
):
    """Patch the client transport so the tests never reach the network.

    The search and detail responses are rendered from ``search_body`` and
    ``details`` on every request, so a test changes what the site serves
    next by changing those. The returned dictionary holds fixed responses by
    path and records every path requested under ``"requested"``.
    """
    from custom_components.adlerlicht_de.api import UnknownCity

    responses: dict[str, Any] = {"/api/location/suggest": suggest_payload, "requested": []}

    async def _get(self, path: str, **kwargs: Any) -> str:
        responses["requested"].append(path)
        if path in responses:
            return responses[path]
        if path == "/api/search":
            if kwargs["params"]["q"] != "Gera":
                return json.dumps({**search_body, "reports": [], "destination": None})
            return json.dumps(search_body, ensure_ascii=False)
        report_id = path.removeprefix("/api/crimes/")
        if report_id in details:
            return json.dumps(details[report_id], ensure_ascii=False)
        raise UnknownCity(f"{path} does not exist")

    with patch("custom_components.adlerlicht_de.api.AdlerlichtClient._get", new=_get):
        yield responses
