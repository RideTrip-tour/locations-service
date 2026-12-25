from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Path, Query, status
from pydantic import BeforeValidator

from app.constants import MAX_INT32
from app.filters import LocationFilters
from app.services.locations import LocationService, get_location_service
from app.services.references import ReferenceService, get_reference_service


def _split_query_values(
    values: list[str] | None, *, max_length: int | None = None
) -> list[str] | None:
    """Normalize repeated and comma-separated query values into one validated list."""
    if not values:
        return None

    result: list[str] = []
    for value in values:
        for part in value.split(","):
            normalized = part.strip()
            if not normalized:
                continue
            if max_length is not None and len(normalized) > max_length:
                raise HTTPException(
                    status_code=422,
                    detail=f"filter value must contain at most {max_length} characters",
                )
            result.append(normalized)
    return result or None


def _parse_int_ids(values: Any, *, field_name: str = "id") -> list[int] | None:
    """Parse repeated and comma-separated integer ids from query parameters."""
    if values is not None and not isinstance(values, list):
        values = [values]

    raw_values = _split_query_values(
        [str(value) for value in values] if values is not None else None
    )
    if raw_values is None:
        return None

    ids: list[int] = []
    for value in raw_values:
        try:
            id_value = int(value)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be an integer") from exc
        if id_value < 1:
            raise ValueError(f"{field_name} must be greater than or equal to 1")
        if id_value > MAX_INT32:
            continue
        ids.append(id_value)
    return ids


def _parse_location_id(location_id: Annotated[str, Path()]) -> int:
    try:
        parsed_location_id = int(location_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="location_id must be an integer",
        ) from exc
    if parsed_location_id < 1 or parsed_location_id > MAX_INT32:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Location not found"
        )
    return parsed_location_id


ActivityIdQuery = Annotated[
    list[int] | None,
    BeforeValidator(_parse_int_ids),
    Query(
        description="Activity ids. Supports repeated values and CSV, e.g. activity_id=1&activity_id=2 or 1,2."
    ),
]
LocationIdPath = Annotated[int, Depends(_parse_location_id)]
SearchQuery = Annotated[str | None, Query(max_length=255)]
ReferenceNameQuery = Annotated[str | None, Query(min_length=3, max_length=150)]
ReferenceIdQuery = Annotated[
    list[int] | None,
    BeforeValidator(_parse_int_ids),
    Query(
        description="Reference ids. Supports repeated values and CSV, e.g. id=1&id=2 or 1,2."
    ),
]
FKIdQuery = Annotated[int | None, Query()]
StringListQuery = Annotated[list[str] | None, Query()]
LimitQuery = Annotated[int, Query(ge=1, le=100)]
OffsetQuery = Annotated[int, Query(ge=0)]
LatitudeQuery = Annotated[float, Query(ge=-90, le=90)]
LongitudeQuery = Annotated[float, Query(ge=-180, le=180)]
RadiusQuery = Annotated[float, Query(ge=0.001, description="In km.")]


@dataclass
class LocationListQuery:
    search: SearchQuery = None
    region: StringListQuery = None
    city: StringListQuery = None
    country: StringListQuery = None
    styles: StringListQuery = None
    levels: StringListQuery = None
    city_id: ReferenceIdQuery = None
    region_id: ReferenceIdQuery = None
    country_id: ReferenceIdQuery = None
    activity_id: ActivityIdQuery = None
    styles_id: ReferenceIdQuery = None
    levels_id: ReferenceIdQuery = None
    limit: LimitQuery = 20
    offset: OffsetQuery = 0


LocationListQueryDep = Annotated[LocationListQuery, Depends()]
LocationServiceDep = Annotated[LocationService, Depends(get_location_service)]
ReferenceServiceDep = Annotated[ReferenceService, Depends(get_reference_service)]


def build_location_filters(query: LocationListQuery) -> LocationFilters:
    """Build normalized application filters from  query params."""
    return LocationFilters(
        search=query.search,
        region=_split_query_values(query.region, max_length=255),
        region_id=query.region_id,
        city=_split_query_values(query.city, max_length=255),
        city_id=query.city_id,
        country=_split_query_values(query.country, max_length=120),
        country_id=query.country_id,
        activity_id=query.activity_id,
        styles=_split_query_values(query.styles, max_length=120),
        styles_id=query.styles_id,
        levels=_split_query_values(query.levels, max_length=120),
        levels_id=query.levels_id,
    )
