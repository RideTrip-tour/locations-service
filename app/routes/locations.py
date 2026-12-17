from fastapi import APIRouter

from app.routes.query_params import (
    LatitudeQuery,
    LimitQuery,
    LocationIdPath,
    LocationListQueryDep,
    LocationServiceDep,
    LongitudeQuery,
    OffsetQuery,
    RadiusQuery,
    build_location_filters,
)
from app.schemas.locations import (
    LocationFilterOptions,
    LocationListResponse,
    LocationRead,
    LocationWithinRadius,
)

router = APIRouter(prefix="/api/locations", tags=["locations"])


@router.get("", response_model=LocationListResponse)
async def read_locations(
    service: LocationServiceDep,
    query: LocationListQueryDep,
):
    """Return locations using multi-value filters with OR inside each field."""
    filters = build_location_filters(query)
    return await service.list_locations(
        filters,
        limit=query.limit,
        offset=query.offset,
    )


@router.get("/filters", response_model=LocationFilterOptions)
async def read_location_filters(
    service: LocationServiceDep,
):
    return await service.list_filter_options()


@router.get("/radius", response_model=LocationWithinRadius)
async def read_locations_within_radius(
    service: LocationServiceDep,
    latitude: LatitudeQuery,
    longitude: LongitudeQuery,
    radius: RadiusQuery,
    limit: LimitQuery = 20,
    offset: OffsetQuery = 0,
):
    """Returns a paginated list of locations within the given radius."""
    return await service.list_locations_in_radius(
        latitude=latitude,
        longitude=longitude,
        radius=radius,
        limit=limit,
        offset=offset,
    )


@router.get("/{location_id}", response_model=LocationRead)
async def read_location(
    location_id: LocationIdPath,
    service: LocationServiceDep,
):
    return await service.get_location(location_id)
