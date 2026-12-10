"""Tests for the Adlerlicht geolocation entities."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adlerlicht_de.const import (
    ATTR_CATEGORY,
    ATTR_URL,
    CONF_CATEGORIES,
    CONF_MAX_REPORTS,
    CONF_RADIUS,
    DOMAIN,
)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, **options: object) -> list:
    """Set up the entry with optional option overrides and return its states."""
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    if options:
        hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return [
        state
        for state in hass.states.async_all("geo_location")
        if state.attributes.get("source") == DOMAIN
    ]


async def test_entities_created_for_each_report(
    hass: HomeAssistant, mock_get, config_entry: MockConfigEntry
) -> None:
    """Every geocoded report becomes a geolocation entity."""
    states = await _setup(hass, config_entry)

    assert len(states) == 4
    for state in states:
        # The state of a geolocation entity is its distance from home.
        assert float(state.state) >= 0
        assert state.attributes[ATTR_URL].startswith("https://adlerlicht.de/fall/")
        assert state.attributes[ATTR_CATEGORY]
        assert state.attributes["latitude"]
        assert state.attributes["longitude"]


async def test_max_reports_limits_entities(
    hass: HomeAssistant, mock_get, config_entry: MockConfigEntry
) -> None:
    """Only the newest reports are exposed when a limit is set."""
    states = await _setup(hass, config_entry, **{CONF_MAX_REPORTS: 1})

    assert len(states) == 1


async def test_category_filter(
    hass: HomeAssistant, mock_get, config_entry: MockConfigEntry
) -> None:
    """A category filter drops reports of other categories."""
    states = await _setup(hass, config_entry, **{CONF_CATEGORIES: ["__no_such_category__"]})

    assert states == []


async def test_radius_filter(hass: HomeAssistant, mock_get, config_entry: MockConfigEntry) -> None:
    """A small radius around a distant home location drops every report."""
    await hass.config.async_update(latitude=52.37, longitude=4.89)
    states = await _setup(hass, config_entry, **{CONF_RADIUS: 5})

    assert states == []


async def test_entities_belong_to_the_city_device(
    hass: HomeAssistant, mock_get, config_entry: MockConfigEntry
) -> None:
    """The map entities are grouped under the device of their city."""
    await _setup(hass, config_entry)

    registry = er.async_get(hass)
    sensor = registry.async_get("sensor.gera_reports")
    assert sensor is not None
    assert sensor.device_id is not None
    entries = [
        entry
        for entry in er.async_entries_for_config_entry(registry, config_entry.entry_id)
        if entry.domain == "geo_location"
    ]
    assert len(entries) == 4
    assert {entry.device_id for entry in entries} == {sensor.device_id}


async def test_a_report_leaving_the_feed_leaves_no_registry_entry(
    hass: HomeAssistant, mock_get, config_entry: MockConfigEntry, search_body
) -> None:
    """A report that is gone must not linger as an entity no longer provided."""
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    unique_id = f"{config_entry.entry_id}_aaa1"
    assert registry.async_get_entity_id("geo_location", DOMAIN, unique_id) is not None

    search_body["reports"] = [r for r in search_body["reports"] if r["id"] != "aaa1"]
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert registry.async_get_entity_id("geo_location", DOMAIN, unique_id) is None
    assert registry.async_get_entity_id("geo_location", DOMAIN, f"{config_entry.entry_id}_aaa2")


async def test_a_failed_update_keeps_the_entities(
    hass: HomeAssistant, mock_get, config_entry: MockConfigEntry, search_body
) -> None:
    """An outage must not wipe the map: entities only go with their report."""
    await _setup(hass, config_entry)
    search_body["destination"] = None

    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    entries = er.async_entries_for_config_entry(er.async_get(hass), config_entry.entry_id)
    assert len([entry for entry in entries if entry.domain == "geo_location"]) == 4


async def test_stale_registry_entries_are_removed_at_setup(
    hass: HomeAssistant, mock_get, config_entry: MockConfigEntry
) -> None:
    """Entries left behind by earlier versions or downtime are cleaned up."""
    config_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    stale = registry.async_get_or_create(
        "geo_location", DOMAIN, f"{config_entry.entry_id}_gone", config_entry=config_entry
    )
    kept = registry.async_get_or_create(
        "geo_location", DOMAIN, f"{config_entry.entry_id}_aaa1", config_entry=config_entry
    )

    await _setup(hass, config_entry)

    assert registry.async_get(stale.entity_id) is None
    assert registry.async_get(kept.entity_id) is not None
