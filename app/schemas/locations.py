from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.mixins import PaginationMixin


class LocationBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    city_id: int = Field(ge=1)
    description: str | None = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    activity_ids: list[int] = Field(default_factory=list)
    styles: list[str] = Field(default_factory=list)
    levels: list[str] = Field(default_factory=list)
    is_active: bool = True

    @model_validator(mode="after")
    def round_lat_lon(self):
        self.latitude = round(self.latitude, 6)
        self.longitude = round(self.longitude, 6)
        return self


class LocationRead(LocationBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    distance_to_city_km: Decimal | None = Field(
        default=None, ge=0, decimal_places=3, examples=["0.000"]
    )
    city: str = Field(min_length=1, max_length=255)
    region: str | None = Field(min_length=1, max_length=255)
    country: str | None = Field(max_length=120)
    created_at: datetime
    updated_at: datetime


class LocationListResponse(PaginationMixin, BaseModel):
    items: list[LocationRead]


class LocationFilterOptions(BaseModel):
    regions: list[str] = Field(default_factory=list)
    cities: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    activity_ids: list[int] = Field(default_factory=list)
    styles: list[str] = Field(default_factory=list)
    levels: list[str] = Field(default_factory=list)


class LocationWithinRadius(PaginationMixin, BaseModel):
    radius: Decimal | None = Field(
        default=None, ge=0, decimal_places=3, examples=["0.001"]
    )
    items: list[LocationRead]
