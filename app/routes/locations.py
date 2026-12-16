from fastapi import APIRouter

from app.routes.query_params import (
    ActivityIdQuery,
    LatitudeQuery,
    LimitQuery,
    LocationIdPath,
    LocationServiceDep,
    LongitudeQuery,
    OffsetQuery,
    RadiusQuery,
    ReferenceIdQuery,
    SearchQuery,
    StringListQuery,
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
    search: SearchQuery = None,
    region: StringListQuery = None,
    city: StringListQuery = None,
    country: StringListQuery = None,
    styles: StringListQuery = None,
    levels: StringListQuery = None,
    city_id: ReferenceIdQuery = None,
    region_id: ReferenceIdQuery = None,
    country_id: ReferenceIdQuery = None,
    activity_id: ActivityIdQuery = None,
    styles_id: ReferenceIdQuery = None,
    levels_id: ReferenceIdQuery = None,
    limit: LimitQuery = 20,
    offset: OffsetQuery = 0,
):
    """Return locations using multi-value filters with OR inside each field."""
    filters = build_location_filters(
        search=search,
        region=region,
        region_id=region_id,
        city=city,
        city_id=city_id,
        country=country,
        country_id=country_id,
        activity_id=activity_id,
        styles=styles,
        styles_id=styles_id,
        levels=levels,
        levels_id=levels_id,
    )
    return await service.list_locations(
        filters,
        limit=limit,
        offset=offset,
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
