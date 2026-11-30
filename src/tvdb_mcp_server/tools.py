"""MCP tool implementations for tvdb-mcp."""

import logging
from collections.abc import Sequence
from typing import Any, Literal

from tvdb_mcp_server.config import AppConfig
from tvdb_mcp_server.rate_limiter import tvdb_rate_limiter
from tvdb_mcp_server.tvdb_client import TvdbClient

_logger = logging.getLogger(__name__)

_client: TvdbClient | None = None


def _require_client() -> TvdbClient:
    """Return the shared TVDB client, raising RuntimeError if not initialized."""
    if _client is None:
        raise RuntimeError("init_tools() must be called before using TVDB tools")
    return _client


def _parse_include(include: Sequence[str] | None, valid_fields: list[str]) -> dict[str, bool]:
    """Convert an include list to a dict of include_<field> booleans."""
    include_set = set(include or [])
    return {f"include_{field}": field in include_set for field in valid_fields}


# Valid include values for each entity type (order is deterministic for tests).
MOVIE_INCLUDES = [
    "characters",
    "artworks",
    "trailers",
    "tags",
    "content_ratings",
    "remote_ids",
    "companies",
    "awards",
    "releases",
]
SERIES_INCLUDES = [
    "characters",
    "artworks",
    "tags",
    "content_ratings",
    "remote_ids",
    "companies",
    "trailers",
]
SEASON_INCLUDES = ["artworks", "companies", "episodes", "trailers", "tags"]
EPISODE_INCLUDES = [
    "awards",
    "characters",
    "companies",
    "seasons",
    "content_ratings",
    "remote_ids",
    "tags",
    "trailers",
]
PERSON_INCLUDES = ["awards", "characters", "biographies", "remote_ids", "tags"]


def init_tools(config: AppConfig) -> None:
    """Initialise the shared TVDB client from application configuration.

    Must be called once at startup before any TVDB tool is invoked.

    Args:
        config: Loaded application configuration.
    """
    global _client
    _logger.debug(
        "Initializing TvdbClient with result_language=%r",
        config.tvdb.result_language,
    )
    _client = TvdbClient(
        api_key=config.tvdb.api_key,
        pin=config.tvdb.pin,
        rate_limiter=tvdb_rate_limiter,
        result_language=config.tvdb.result_language,
    )


# ======================================================================
# Movie tools
# ======================================================================


async def tvdb_get_movie(
    movie_id: int,
    include: list[
        Literal[
            "characters",
            "artworks",
            "trailers",
            "tags",
            "content_ratings",
            "remote_ids",
            "companies",
            "awards",
            "releases",
        ]
    ]
    | None = None,
    include_lists: Literal["none", "all", "official"] = "none",
) -> dict[str, Any]:
    """Fetch a movie extended record by its numeric TVDB ID.

    Use the `include` list to request additional data arrays. Each entry
    enables one array: "characters", "artworks", "trailers", "tags",
    "content_ratings", "remote_ids", "companies", "awards", "releases".

    TIP: The include list defaults to empty to keep responses small.
    Only add entries you need.

    Args:
        movie_id: Numeric TVDB movie ID.
        include: Array of additional data to include. Valid values:
            characters, artworks, trailers, tags, content_ratings,
            remote_ids, companies, awards, releases.
        include_lists: Whether to include the `lists` array. One of:
            "none" (default), "all", or "official" (only official lists).

    Returns:
        Movie extended record with requested arrays.
    """
    return await _require_client().get_movie_extended(
        movie_id,
        include_lists=include_lists,
        **_parse_include(include, MOVIE_INCLUDES),
    )


async def tvdb_get_movie_by_slug(slug: str) -> dict[str, Any]:
    """Fetch a movie record by its slug.

    Args:
        slug: Movie slug, e.g. "the-lord-of-the-rings-the-fellowship-of-the-ring".

    Returns:
        Unfiltered movie record.
    """
    return await _require_client().get_movie_by_slug(slug)


# ======================================================================
# Search and episodes tools
# ======================================================================


async def tvdb_search(
    query: str,
    type: Literal["series", "movie", "person", "company"] | None = None,
    year: int | None = None,
    offset: int = 0,
    limit: int = 10,
    primary_language: str | None = None,
    country: str | None = None,
    director: str | None = None,
    remote_id: str | None = None,
) -> dict[str, Any]:
    """Search TVDB for series, movies, people, and more.

    Searches by title, alias, and translation. Returns up to `limit`
    results (default 10).

    NOTE: The TVDB search index includes series, movies, people, and
    companies. The `type` parameter only reliably filters these types.
    type="episode", type="season", and type="artwork" will return empty
    results.

    TIP: Use the `type` parameter to narrow results. The `remote_id`
    parameter (e.g. IMDB ID) is the most precise search method.

    Args:
        query: Search text to match against titles, aliases, and translations.
        type: Filter by entity type. One of: series, movie, person, company.
            Omit to search all types. Other values (episode, season, artwork,
            etc.) are accepted but return empty results.
        year: Restrict results to items first aired or released in this year.
            Note: may broaden results rather than filter.
        offset: Number of results to skip (pagination).
        limit: Maximum number of results to return. Defaults to 10.
        primary_language: 3-character ISO 639-2 language code (e.g. "eng").
            Note: may broaden results rather than filter.
        country: Restrict results to a specific country of origin. Should
            contain a 3 character country code (e.g. "USA"). Note: may return
            empty results.
        director: Restrict results to a specific director. Generally only
            used for movies. Should include the full name, e.g. "Steven Spielberg".
        remote_id: Search for a specific remote ID. Allows searching by
            IMDB ID, EIDR, or other remote identifiers.

    Returns:
        Object with `results` (list of search results) and `pagination`
        (object with offset, limit, total_items, has_next).
    """
    return await _require_client().search(
        query=query,
        type_=type,
        year=year,
        offset=offset,
        limit=limit,
        primary_language=primary_language,
        country=country,
        director=director,
        remote_id=remote_id,
    )


async def tvdb_get_series_episodes(
    series_id: int,
    season_type: Literal["default", "official", "dvd", "absolute", "alternate", "regional", "altdvd", "alttwo"]
    | None = None,
    page: int = 0,
    lang: str | None = None,
) -> dict[str, Any]:
    """Fetch episodes for a series.

    Returns ALL episodes for the series (paginated via `page`). No
    server-side season filtering — for a specific season's episodes,
    use `tvdb_get_season` with "episodes" in include (get the season
    ID from `tvdb_get_series` with "seasons" in include), or filter
    results client-side by `seasonNumber`.

    Args:
        series_id: Numeric TVDB series ID.
        season_type: Season ordering. Omit to use TVDB's default ordering.
            Valid values: default, official, dvd, absolute, alternate, regional,
            altdvd, alttwo. Only specify if you need a non-default ordering —
            "default" and "official" work reliably for most series; other values
            (altdvd, alttwo) may return empty results for some series.
        page: Page number for pagination (default 0).
        lang: 3-character ISO 639-2 language code (e.g. "eng").

    Returns:
        Episodes response containing `series`, `episodes`, and `pagination` keys.
        The `pagination` object includes `page`, `page_size`, `total_items`,
        `has_next`, and `has_prev` to help with pagination.
    """
    return await _require_client().get_series_episodes(
        series_id=series_id,
        season_type=season_type,
        page=page,
        lang=lang,
    )


# ======================================================================
# Series tools
# ======================================================================


async def tvdb_get_series(
    series_id: int,
    include: list[
        Literal[
            "characters",
            "artworks",
            "tags",
            "content_ratings",
            "remote_ids",
            "companies",
            "trailers",
        ]
    ]
    | None = None,
    include_lists: Literal["none", "all", "official"] = "none",
    include_seasons: str = "none",
) -> dict[str, Any]:
    """Fetch a series extended record by its numeric TVDB ID.

    Use the `include` list to request additional data arrays. Each entry
    enables one array: "characters", "artworks", "tags", "content_ratings",
    "remote_ids", "companies", "trailers".

    TIP: The include list defaults to empty to keep responses small.
    Only add entries you need.

    Args:
        series_id: Numeric TVDB series ID.
        include: Array of additional data to include. Valid values:
            characters, artworks, tags, content_ratings, remote_ids,
            companies, trailers.
        include_lists: Whether to include the `lists` array. One of:
            "none" (default), "all", or "official" (only official lists).
        include_seasons: Whether to include the `seasons` array. One of:
            "none" (default), "all", or a season type string (e.g. "Aired Order").

    Returns:
        Series extended record with requested arrays.
    """
    return await _require_client().get_series_extended(
        series_id,
        include_lists=include_lists,
        include_seasons=include_seasons,
        **_parse_include(include, SERIES_INCLUDES),
    )


async def tvdb_get_series_by_slug(slug: str) -> dict[str, Any]:
    """Fetch a series record by its slug.

    Args:
        slug: Series slug, e.g. "doctor-who".

    Returns:
        Unfiltered series record.
    """
    return await _require_client().get_series_by_slug(slug)


# ======================================================================
# Season tools
# ======================================================================


async def tvdb_get_season(
    season_id: int,
    include: list[Literal["artworks", "companies", "episodes", "trailers", "tags"]] | None = None,
) -> dict[str, Any]:
    """Fetch a season extended record by its numeric TVDB ID.

    Use the `include` list to request additional data arrays. Each entry
    enables one array: "artworks", "companies", "episodes", "trailers", "tags".

    TIP: The include list defaults to empty to keep responses small.
    Only add entries you need.

    Args:
        season_id: Numeric TVDB season ID.
        include: Array of additional data to include. Valid values:
            artworks, companies, episodes, trailers, tags.

    Returns:
        Season extended record with requested arrays.
    """
    return await _require_client().get_season_extended(
        season_id,
        **_parse_include(include, SEASON_INCLUDES),
    )


# ======================================================================
# Artwork tools
# ======================================================================


async def tvdb_get_artwork(artwork_id: int) -> dict[str, Any]:
    """Fetch an artwork extended record by its numeric TVDB ID.

    Returns the artwork record with its associated arrays.

    Args:
        artwork_id: Numeric TVDB artwork ID.

    Returns:
        Unfiltered artwork extended record.
    """
    return await _require_client().get_artwork_extended(artwork_id)


# ======================================================================
# Episode tools
# ======================================================================


async def tvdb_get_episode(
    episode_id: int,
    include: list[
        Literal[
            "awards",
            "characters",
            "companies",
            "seasons",
            "content_ratings",
            "remote_ids",
            "tags",
            "trailers",
        ]
    ]
    | None = None,
) -> dict[str, Any]:
    """Fetch an episode extended record by its numeric TVDB ID.

    Use the `include` list to request additional data arrays. Each entry
    enables one array: "awards", "characters", "companies", "seasons",
    "content_ratings", "remote_ids", "tags", "trailers".

    TIP: The include list defaults to empty to keep responses small.
    Only add entries you need.

    Args:
        episode_id: Numeric TVDB episode ID.
        include: Array of additional data to include. Valid values:
            awards, characters, companies, seasons, content_ratings,
            remote_ids, tags, trailers.

    Returns:
        Episode extended record with requested arrays.
    """
    return await _require_client().get_episode_extended(
        episode_id,
        **_parse_include(include, EPISODE_INCLUDES),
    )


# ======================================================================
# Person tools
# ======================================================================


async def tvdb_get_person(
    person_id: int,
    include: list[Literal["awards", "characters", "biographies", "remote_ids", "tags"]] | None = None,
) -> dict[str, Any]:
    """Fetch a person extended record by their numeric TVDB ID.

    NOTE: The person_id must be a pure numeric ID (e.g. 327579), not the
    formatted ID returned by search results (e.g. "person-327579"). If you
    get a person ID from tvdb_search, strip the "person-" prefix first.

    Use the `include` list to request additional data arrays. Each entry
    enables one array: "awards", "characters", "biographies", "remote_ids", "tags".

    TIP: The include list defaults to empty to keep responses small.
    Only add entries you need.

    Args:
        person_id: Numeric TVDB person ID (e.g. 327579, not "person-327579").
        include: Array of additional data to include. Valid values:
            awards, characters, biographies, remote_ids, tags.

    Returns:
        Person extended record with requested arrays.
    """
    return await _require_client().get_person_extended(
        person_id,
        **_parse_include(include, PERSON_INCLUDES),
    )
