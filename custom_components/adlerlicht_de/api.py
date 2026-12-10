"""Client for the adlerlicht.de website.

adlerlicht.de offers no documented API. The JSON endpoints its own frontend
uses are read here:

* ``/api/location/suggest`` - the typeahead used by the site's search box. It
  returns candidate places; only entries of kind ``city`` that carry an
  ``href`` have a city page and can therefore be monitored.
* ``/api/search?q=<city>`` - the site search. Given the exact name of a city
  it resolves it to that city's page (``destination``) and returns the 20
  newest reports there, without coordinates.
* ``/api/crimes/<id>`` - the detail of one report, which carries its
  coordinates and a short summary. Reports do not move, so each one is
  fetched once and cached for as long as it stays in the search results.

The HTML pages, the city pages included, sit behind a Cloudflare challenge
since December 2026 and cannot be read by a client like this one. When the
JSON endpoints are challenged too, :class:`AdlerlichtBlocked` is raised so
the integration can tell the user instead of failing silently.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import BASE_URL

_LOGGER = logging.getLogger(__name__)

# The site rejects requests without a browser-like User-Agent with HTTP 403.
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
_TIMEOUT = ClientTimeout(total=30)

# The suggest endpoint ignores anything shorter and matches literally, so a
# name typed without umlauts is retried in these spellings instead.
_MIN_QUERY_LENGTH = 2
_MAX_UMLAUT_VARIANTS = 5
_UMLAUT_DIGRAPHS = (("ae", "ä"), ("oe", "ö"), ("ue", "ü"))
_UMLAUT_VOWELS = (("a", "ä"), ("o", "ö"), ("u", "ü"))
_SHARP_S = ("ss", "ß")


class AdlerlichtError(Exception):
    """Raised when adlerlicht.de cannot be reached or returns junk."""


class UnknownCity(AdlerlichtError):
    """Raised when a path does not exist on adlerlicht.de."""


class AdlerlichtBlocked(AdlerlichtError):
    """Raised when adlerlicht.de answers with a bot challenge instead of data."""


@dataclass(frozen=True, slots=True)
class Place:
    """A place suggested by the site's typeahead."""

    label: str
    bundesland: str | None
    path: str


@dataclass(frozen=True, slots=True)
class Report:
    """A single police report with its location."""

    report_id: str
    title: str
    summary: str | None
    location_text: str | None
    categories: tuple[str, ...]
    latitude: float
    longitude: float
    published_at: datetime | None
    incident_date: str | None
    incident_time: str | None

    @property
    def url(self) -> str:
        """Return the public page for this report."""
        return f"{BASE_URL}/fall/{self.report_id}"

    @property
    def category(self) -> str:
        """Return the primary category."""
        return self.categories[0] if self.categories else "other"


def _umlaut_variants(query: str) -> list[str]:
    """Return the spellings to retry for a query typed without umlauts.

    Both conventions are covered: the digraphs used on keyboards without
    umlauts ("koeln", "muenchen") and a bare vowel left unmarked ("koln",
    "munchen"). Only one bare vowel is replaced per variant, which is enough
    for German city names and keeps the number of extra requests small.
    """
    if len(query) < _MIN_QUERY_LENGTH:
        return []

    lowered = query.lower()
    variants: list[str] = []

    def add(candidate: str) -> None:
        if candidate != lowered and candidate not in variants:
            variants.append(candidate)

    umlauted = lowered
    for digraph, umlaut in _UMLAUT_DIGRAPHS:
        umlauted = umlauted.replace(digraph, umlaut)

    # The umlauts and the sharp s are substituted separately as well as
    # together: applying both at once turns "duesseldorf" into "düßeldorf"
    # instead of "düsseldorf", while "giessen" needs the sharp s on its own.
    add(umlauted)
    add(lowered.replace(*_SHARP_S))
    add(umlauted.replace(*_SHARP_S))

    for index, char in enumerate(lowered):
        for vowel, umlaut in _UMLAUT_VOWELS:
            if char == vowel:
                add(f"{lowered[:index]}{umlaut}{lowered[index + 1 :]}")

    return variants[:_MAX_UMLAUT_VARIANTS]


def _is_challenge(status: int, headers: Mapping[str, str]) -> bool:
    """Return whether a response is a Cloudflare challenge rather than data.

    Cloudflare marks challenge pages with ``cf-mitigated: challenge``. A 403
    served as HTML from an endpoint that normally speaks JSON is treated the
    same way, in case the header is dropped.
    """
    if headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    return status == 403 and "text/html" in headers.get("Content-Type", "")


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse an ISO timestamp as used by the site."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class _Detail:
    """What the detail endpoint adds to a search result."""

    latitude: float | None
    longitude: float | None
    summary: str | None


class AdlerlichtClient:
    """Fetch reports for a city from adlerlicht.de."""

    def __init__(self, session: ClientSession) -> None:
        """Initialise the client with a shared aiohttp session."""
        self._session = session
        # Report details by id, kept while the report is in the search results
        # so each one costs a single request over its lifetime.
        self._details: dict[str, _Detail] = {}

    async def _get(self, path: str, **kwargs: Any) -> str:
        """Perform a GET request and return the body as text."""
        headers = {"User-Agent": _USER_AGENT, **kwargs.pop("headers", {})}
        try:
            async with self._session.get(
                f"{BASE_URL}{path}", headers=headers, timeout=_TIMEOUT, **kwargs
            ) as response:
                if _is_challenge(response.status, response.headers):
                    raise AdlerlichtBlocked(f"adlerlicht.de answered {path} with a bot challenge")
                if response.status == 404:
                    raise UnknownCity(f"{path} does not exist")
                response.raise_for_status()
                return await response.text()
        except (ClientError, TimeoutError) as err:
            raise AdlerlichtError(f"Error fetching {path}: {err}") from err

    async def async_suggest_cities(self, query: str) -> list[Place]:
        """Return the cities matching ``query`` that have their own page.

        The suggest endpoint matches literally, so a name typed without umlauts
        finds nothing. When the query as typed has no match, the umlaut
        spellings are tried in turn so "koeln" and "koln" still reach "Köln".
        """
        places = await self._async_suggest(query)
        if places:
            return places

        for variant in _umlaut_variants(query):
            if places := await self._async_suggest(variant):
                return places

        return []

    async def _async_suggest(self, query: str) -> list[Place]:
        """Return the cities the endpoint reports for exactly this spelling."""
        body = await self._get(
            "/api/location/suggest",
            params={"q": query},
            headers={"Accept": "application/json"},
        )
        try:
            suggestions = json.loads(body)["suggestions"]
        except (ValueError, KeyError, TypeError) as err:
            raise AdlerlichtError("Unexpected response from suggest endpoint") from err

        return [
            Place(
                label=item["label"],
                bundesland=(item.get("filter") or {}).get("bundesland"),
                path=item["href"],
            )
            for item in suggestions
            if item.get("kind") == "city" and item.get("href")
        ]

    async def _async_json(self, path: str, **kwargs: Any) -> Any:
        """Perform a GET request and decode the JSON body."""
        headers = {"Accept": "application/json", **kwargs.pop("headers", {})}
        body = await self._get(path, headers=headers, **kwargs)
        try:
            return json.loads(body)
        except ValueError as err:
            raise AdlerlichtError(f"{path} did not return JSON") from err

    async def _async_detail(self, report_id: str) -> _Detail:
        """Return the coordinates and summary of a report, cached by id."""
        if (detail := self._details.get(report_id)) is not None:
            return detail

        try:
            data = await self._async_json(f"/api/crimes/{report_id}")
        except UnknownCity:
            data = {}
        if not isinstance(data, dict):
            raise AdlerlichtError(f"Unexpected detail for report {report_id}")

        latitude = data.get("latitude")
        longitude = data.get("longitude")
        detail = _Detail(
            latitude=float(latitude) if latitude is not None else None,
            longitude=float(longitude) if longitude is not None else None,
            summary=data.get("cardSummary"),
        )
        self._details[report_id] = detail
        return detail

    async def async_get_reports(self, city: str, city_path: str) -> list[Report]:
        """Return the most recent geocoded reports for a city.

        The search is asked for the city by name. It only counts as an answer
        for this city when the search resolved the name to the configured city
        page: otherwise the results are a full-text match and could be from
        anywhere in Germany.
        """
        data = await self._async_json("/api/search", params={"q": city})
        if not isinstance(data, dict) or not isinstance(data.get("reports"), list):
            raise AdlerlichtError("Unexpected response from search endpoint")

        destination = data.get("destination")
        if destination != city_path:
            raise AdlerlichtError(
                f"Search for {city!r} resolved to {destination!r} instead of {city_path!r}"
            )

        entries = [
            entry for entry in data["reports"] if isinstance(entry, dict) and entry.get("id")
        ]
        current_ids = {entry["id"] for entry in entries}
        self._details = {
            report_id: detail
            for report_id, detail in self._details.items()
            if report_id in current_ids
        }

        reports: list[Report] = []
        for entry in entries:
            # One at a time, to stay a considerate guest: after the first
            # update only reports that are new need a request.
            detail = await self._async_detail(entry["id"])
            if detail.latitude is None or detail.longitude is None:
                # Reports the site could not geocode cannot be shown on the
                # map, so they are skipped.
                continue
            reports.append(
                Report(
                    report_id=entry["id"],
                    title=entry.get("clean_title") or entry.get("title") or "",
                    summary=detail.summary,
                    location_text=entry.get("location_text"),
                    categories=tuple(entry.get("categories") or ("other",)),
                    latitude=detail.latitude,
                    longitude=detail.longitude,
                    published_at=_parse_timestamp(entry.get("published_at")),
                    incident_date=entry.get("incident_date"),
                    incident_time=entry.get("incident_time"),
                )
            )

        _LOGGER.debug(
            "Fetched %s geocoded reports of %s search results for %s",
            len(reports),
            len(entries),
            city_path,
        )
        return reports
