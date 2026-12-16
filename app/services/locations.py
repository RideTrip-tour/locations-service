from __future__ import annotations

import logging
from decimal import Decimal

from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.locations import (
    admin_create_location,
    admin_delete_location_by_id_without_commit,
    admin_update_location,
    get_location_by_id,
    get_reference_options,
    list_location_filter_options,
    list_locations,
    list_locations_within_radius,
)
from app.db.database import get_async_session
from app.exceptions import CityNotFoundError
from app.publishers.dependencies import task_publisher
from app.schemas.admin import (
    AdminLocationCreate,
    AdminLocationRead,
    AdminLocationUpdate,
)
from app.schemas.locations import (
    LocationFilterOptions,
    LocationListResponse,
    LocationRead,
    LocationWithinRadius,
)

StrFilter = str | list[str]
IntFilter = int | list[int]

logger = logging.getLogger("location_service")

LOCATION_NOT_FOUND = "Location not found"


class LocationService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.task_publisher = task_publisher

    async def get_location(
        self,
        location_id: int,
    ) -> LocationRead:
        return await self._get_location(location_id)

    async def get_location_for_admin(
        self,
        location_id: int,
    ) -> LocationRead:
        return await self._get_location(location_id, only_active=False)

    async def list_locations(
        self,
        *,
        search: str | None = None,
        region: StrFilter | None = None,
        region_id: IntFilter | None = None,
        city: StrFilter | None = None,
        city_id: IntFilter | None = None,
        country: StrFilter | None = None,
        country_id: IntFilter | None = None,
        activity_id: IntFilter | None = None,
        styles: StrFilter | None = None,
        styles_id: IntFilter | None = None,
        levels: StrFilter | None = None,
        levels_id: IntFilter | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> LocationListResponse:
        return await self._list_locations(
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
            is_active=True,
            limit=limit,
            offset=offset,
        )

    async def list_all_locations(
        self,
        *,
        search: str | None = None,
        region: StrFilter | None = None,
        region_id: IntFilter | None = None,
        city: StrFilter | None = None,
        city_id: IntFilter | None = None,
        country: StrFilter | None = None,
        country_id: IntFilter | None = None,
        activity_id: IntFilter | None = None,
        styles: StrFilter | None = None,
        styles_id: IntFilter | None = None,
        levels: StrFilter | None = None,
        levels_id: IntFilter | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> LocationListResponse:
        return await self._list_locations(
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
            is_active=None,
            limit=limit,
            offset=offset,
        )

    async def list_filter_options(self) -> LocationFilterOptions:
        options = await list_location_filter_options(self.session)
        return LocationFilterOptions(**options)

    async def list_locations_in_radius(
        self,
        *,
        latitude: float,
        longitude: float,
        radius: float,
        limit: int = 20,
        offset: int = 0,
    ) -> LocationWithinRadius:
        locations, total = await list_locations_within_radius(
            self.session,
            latitude=latitude,
            longitude=longitude,
            radius=radius,
            limit=limit,
            offset=offset,
        )
        return LocationWithinRadius(
            total=total,
            limit=limit,
            offset=offset,
            radius=Decimal(str(radius)),
            items=[LocationRead.model_validate(location) for location in locations],
        )

    async def _get_location(self, location_id: int, *, only_active: bool = True):
        location = await get_location_by_id(
            self.session, location_id, only_active=only_active
        )
        if location is None:
            logger.warning("Location with id: %s not found", location_id)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=LOCATION_NOT_FOUND
            )
        return location

    async def _list_locations(
        self,
        *,
        search: str | None = None,
        region: StrFilter | None = None,
        region_id: IntFilter | None = None,
        city: StrFilter | None = None,
        city_id: IntFilter | None = None,
        country: StrFilter | None = None,
        country_id: IntFilter | None = None,
        activity_id: IntFilter | None = None,
        styles: StrFilter | None = None,
        styles_id: IntFilter | None = None,
        levels: StrFilter | None = None,
        levels_id: IntFilter | None = None,
        is_active: bool | None = True,
        limit: int = 20,
        offset: int = 0,
    ) -> LocationListResponse:
        locations, total = await list_locations(
            self.session,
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
            is_active=is_active,
            limit=limit,
            offset=offset,
        )
        return LocationListResponse(
            items=[LocationRead.model_validate(location) for location in locations],
            total=total,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def _missing_values(requested: list, existing: set[str] | set[int]) -> list:
        """Return values that are not present among the existing ones."""
        return [value for value in requested if value not in existing]

    async def _ensure_relations_exist(
        self, location_in: AdminLocationCreate | AdminLocationUpdate
    ) -> None:
        """Raise 422 if any requested activity, style or level is not yet in the DB."""
        relation_fields = {"styles", "levels"} & location_in.model_fields_set
        if not relation_fields:
            return
        options = await get_reference_options(self.session)

        missing = {
            field: self._missing_values(getattr(location_in, field), options[field])
            for field in relation_fields
        }
        missing = {field: values for field, values in missing.items() if values}
        if missing:
            logger.warning("Creation is failed, missing relations: %s", missing)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=missing
            )

    async def admin_create_location(
        self, location_in: AdminLocationCreate
    ) -> AdminLocationRead:
        await self._ensure_relations_exist(location_in)
        try:
            location = await admin_create_location(self.session, location_in)
            await self.commit()
        except CityNotFoundError as exc:
            logger.exception(
                "Location creation failed, city with id: %s not found", exc.city_id
            )
            await self.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"City with id {exc.city_id} not found.",
            ) from exc
        logger.info("Location with id %s was successfully created", location.id)
        return AdminLocationRead.model_validate(location)

    async def admin_update_location(
        self, location_id: int, location_in: AdminLocationUpdate
    ) -> AdminLocationRead:
        await self._ensure_relations_exist(location_in)
        try:
            updated_location = await admin_update_location(
                self.session, location_id, location_in
            )
            await self.commit()
        except CityNotFoundError as e:
            logger.exception(
                "Location update failed, city with id: %s not found", e.city_id
            )
            await self.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"City with id {e.city_id} not found.",
            ) from e

        if updated_location is None:
            logger.warning("Location with id %s not found for update", location_id)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=LOCATION_NOT_FOUND
            )
        logger.info("Location with id %s was successfully updated", location_id)
        return AdminLocationRead.model_validate(updated_location)

    async def admin_delete_location(self, location_id: int) -> None:
        try:
            deleted = await admin_delete_location_by_id_without_commit(
                self.session, location_id
            )
            if not deleted:
                logger.warning(
                    "Location with id %s is not found for deletion", location_id
                )
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail=LOCATION_NOT_FOUND
                )
            logger.info(
                "Location with id %s was deleted from session",
                location_id,
            )
            await self.commit()
            await self.task_publisher.delete_favorite_locations(location_id=location_id)
            logger.info(
                "Task for deleting favorite location %s was successfully published",
                location_id,
            )
        except Exception:
            await self.rollback()
            logger.exception(
                "Failed to delete location with id %s. Transaction rolled back",
                location_id,
            )
            raise
        logger.info("Location with id %s was successfully deleted", location_id)

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()


def get_location_service(
    session: AsyncSession = Depends(get_async_session),
) -> LocationService:
    return LocationService(session)
