from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypedDict

StrFilter = str | Sequence[str]
IntFilter = int | Sequence[int]


@dataclass(frozen=True, slots=True)
class LocationFilters:
    search: str | None = None
    region: StrFilter | None = None
    region_id: IntFilter | None = None
    city: StrFilter | None = None
    city_id: IntFilter | None = None
    country: StrFilter | None = None
    country_id: IntFilter | None = None
    activity_id: IntFilter | None = None
    styles: StrFilter | None = None
    styles_id: IntFilter | None = None
    levels: StrFilter | None = None
    levels_id: IntFilter | None = None


class LocationFilterOptions(TypedDict):
    regions: list[str]
    cities: list[str]
    countries: list[str]
    activity_ids: list[int]
    styles: list[str]
    levels: list[str]
