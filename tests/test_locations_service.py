import asyncio
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from asyncpg.exceptions import UniqueViolationError as AsyncpgUniqueError
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import UniqueConstraint, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.crud.locations import (  # noqa E402
    admin_create_location,
    admin_update_location as crud_admin_update_location,
    apply_location_filters,
    list_location_filter_options,
    _normalize_int_values,
    _normalize_text_values,
    get_location_by_id,
    get_reference_options,
    _get_distance_to_city_km,
    admin_delete_location_by_id_without_commit,
)
from app.db.models import Location, LocationActivity, LocationLevel, LocationStyle
from app.filters import LocationFilters
from app.routes.query_params import (
    LocationListQuery,
    _parse_int_ids,
    _parse_location_id,
    _split_query_values,
)
from app.routes.admin import router as admin_location_router
from app.routes.locations import (
    read_locations,
    router,
)
from app.schemas.admin import (
    AdminLocationCreate,
    AdminLocationRead,
    AdminLocationUpdate,
)
from app.services.locations import LocationService, get_location_service

from app.exceptions import CityNotFoundError
from tests.fakes import make_location, make_location_execute_mock, FakeSession
from app.crud.common import filter_within_radius


def test_normalize_text_values_handles_scalar_list_and_csv():
    assert _normalize_text_values("Ski") == ["ski"]
    assert _normalize_text_values("ski, Freeride") == ["ski", "freeride"]
    assert _normalize_text_values(["Ski", "Freeride"]) == ["ski", "freeride"]
    assert _normalize_text_values(None) == []
    assert _normalize_text_values("  ") == []


def test_normalize_int_values_handles_scalar_list_and_csv():
    assert _normalize_int_values(12) == [12]
    assert _normalize_int_values("12, 15") == [12, 15]
    assert _normalize_int_values([12, 15]) == [12, 15]
    assert _normalize_int_values(None) == []


def test_normalize_int_values_raises_on_invalid_csv():
    with pytest.raises(ValueError):
        _normalize_int_values("12, abc")


@pytest.mark.asyncio
async def test_get_location_by_id_returns_none_when_missing(monkeypatch):
    session = FakeSession()

    async def fake_execute(statement):
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    monkeypatch.setattr(session, "execute", fake_execute)

    result = await get_location_by_id(session, 1, only_active=False)
    assert result is None


@pytest.mark.asyncio
async def test_get_location_by_id_filters_only_active(monkeypatch):
    session = FakeSession()
    captured = {}

    async def fake_execute(statement):
        captured["sql"] = str(statement.compile(dialect=postgresql.dialect()))
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    monkeypatch.setattr(session, "execute", fake_execute)

    await get_location_by_id(session, 1, only_active=True)
    assert "locations.is_active IS true" in captured["sql"]

    await get_location_by_id(session, 1, only_active=False)
    assert "locations.is_active IS true" not in captured["sql"]


@pytest.mark.asyncio
async def test_get_reference_options_returns_sets(monkeypatch):
    session = FakeSession()

    async def fake_execute(statement):
        compiled = str(statement.compile(dialect=postgresql.dialect()))
        if "styles" in compiled:
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: ["mountain", "freeride"])
            )
        if "levels" in compiled:
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: ["beginner"])
            )
        raise AssertionError(compiled)

    monkeypatch.setattr(session, "execute", fake_execute)

    result = await get_reference_options(session)

    assert result == {
        "styles": {"mountain", "freeride"},
        "levels": {"beginner"},
    }


@pytest.mark.asyncio
async def test_get_distance_to_city_km_returns_none_when_no_row(monkeypatch):
    session = FakeSession()

    async def fake_execute(statement):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: None))

    monkeypatch.setattr(session, "execute", fake_execute)

    result = await _get_distance_to_city_km(
        session, location_coords="coords", city_id=1
    )
    assert result is None


@pytest.mark.asyncio
async def test_get_location_raises_not_found(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        assert only_active is True

    monkeypatch.setattr(
        "app.services.locations.get_location_by_id", fake_get_location_by_id
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.get_location(1)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Location not found"


def test_get_location_for_admin_includes_inactive_locations(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        assert db is session
        assert location_id == 1
        assert only_active is False
        return make_location(id=location_id, is_active=False)

    monkeypatch.setattr(
        "app.services.locations.get_location_by_id", fake_get_location_by_id
    )

    result = asyncio.run(service.get_location_for_admin(1))

    assert result.id == 1
    assert result.is_active is False


def test_get_location_returns_resolved_geo_fields(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        assert db is session
        assert location_id == 1
        assert only_active is True
        return make_location(
            id=1,
            city="Сочи",
            region="Краснодарский край",
            country="Russia",
        )

    monkeypatch.setattr(
        "app.services.locations.get_location_by_id", fake_get_location_by_id
    )

    result = asyncio.run(service.get_location(1))

    assert result.city == "Сочи"
    assert result.region == "Краснодарский край"
    assert result.country == "Russia"


def test_get_location_for_admin_returns_resolved_geo_fields(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        assert db is session
        assert location_id == 1
        assert only_active is False
        return make_location(
            id=1,
            city="Сочи",
            region="Краснодарский край",
            country="Russia",
        )

    monkeypatch.setattr(
        "app.services.locations.get_location_by_id", fake_get_location_by_id
    )

    result = asyncio.run(service.get_location_for_admin(1))

    assert result.city == "Сочи"
    assert result.region == "Краснодарский край"
    assert result.country == "Russia"


def test_list_locations_passes_multi_value_filters(monkeypatch):
    session = FakeSession()
    service = LocationService(session)
    location = make_location(id=1)

    async def fake_list_locations(db, filters, **kwargs):
        assert db is session
        assert filters.region == ["Краснодарский край", "Карачаево-Черкесия"]
        assert filters.styles == ["ski", "freeride"]
        assert filters.activity_id == [12, 15]
        assert kwargs["is_active"] is True
        return [location], 1

    monkeypatch.setattr("app.services.locations.list_locations", fake_list_locations)

    result = asyncio.run(
        service.list_locations(
            LocationFilters(
                region=["Краснодарский край", "Карачаево-Черкесия"],
                styles=["ski", "freeride"],
                activity_id=[12, 15],
            )
        )
    )

    assert result.total == 1


def test_list_all_locations_does_not_filter_by_active_state(monkeypatch):
    session = FakeSession()
    service = LocationService(session)
    location = make_location(id=1, is_active=False)

    async def fake_list_locations(db, filters, **kwargs):
        assert db is session
        assert isinstance(filters, LocationFilters)
        assert kwargs["is_active"] is None
        return [location], 1

    monkeypatch.setattr("app.services.locations.list_locations", fake_list_locations)

    result = asyncio.run(service.list_all_locations(LocationFilters()))

    assert result.total == 1
    assert result.items[0].is_active is False


def test_read_locations_preserves_repeated_query_values():
    service = SimpleNamespace()

    async def fake_list_locations(filters, **kwargs):
        service.filters = filters
        service.kwargs = kwargs
        return SimpleNamespace()

    service.list_locations = fake_list_locations

    asyncio.run(
        read_locations(
            query=LocationListQuery(
                region=["Краснодарский край", "Карачаево-Черкесия"],
                activity_id=[12, 15],
                styles=["ski", "freeride"],
            ),
            service=service,
        )
    )

    assert service.filters.region == ["Краснодарский край", "Карачаево-Черкесия"]
    assert service.filters.activity_id == [12, 15]
    assert service.filters.styles == ["ski", "freeride"]


def test_list_filter_options(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_list_location_filter_options(db):
        assert db is session
        return {
            "regions": ["Краснодарский край"],
            "cities": ["Сочи"],
            "countries": ["Russia"],
            "activity_ids": [12],
            "styles": ["mountain"],
            "levels": ["beginner"],
        }

    monkeypatch.setattr(
        "app.services.locations.list_location_filter_options",
        fake_list_location_filter_options,
    )

    result = asyncio.run(service.list_filter_options())

    assert result.activity_ids == [12]


def test_split_query_values_supports_repeated_and_csv_values():
    assert _split_query_values(["ski, freeride", "mountain"]) == [
        "ski",
        "freeride",
        "mountain",
    ]
    assert _split_query_values(["  "]) is None


def test_split_query_values_rejects_long_values():
    with pytest.raises(HTTPException) as exc_info:
        _split_query_values(["freeride"], max_length=3)

    assert exc_info.value.status_code == 422


def test_parse_int_ids_supports_repeated_and_csv_values():
    assert _parse_int_ids(["12, 15", "18"]) == [12, 15, 18]


def test_parse_int_ids_ignores_values_above_int32():
    assert _parse_int_ids(["2147483648"]) == []
    assert _parse_int_ids(["12", "2147483648"]) == [12]


def test_parse_int_ids_rejects_invalid_values():
    with pytest.raises(ValueError) as exc_info:
        _parse_int_ids(["12, abc"])

    assert str(exc_info.value) == "id must be an integer"


def test_parse_location_id_rejects_values_above_int32_as_not_found():
    with pytest.raises(HTTPException) as exc_info:
        _parse_location_id("2147483648")

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Location not found"


@pytest.mark.parametrize(
    ("path", "method_name"),
    [
        ("/api/locations", "list_locations"),
        ("/api/admin/locations/", "list_all_locations"),
    ],
)
def test_location_routes_parse_and_forward_multi_value_id_filters(path, method_name):
    captured = {}

    class FakeLocationService:
        async def _list(self, filters, **kwargs):
            captured["filters"] = filters
            captured.update(kwargs)
            return {"items": [], "total": 0, "limit": 20, "offset": 0}

        async def list_locations(self, filters, **kwargs):
            return await self._list(filters, **kwargs)

        async def list_all_locations(self, filters, **kwargs):
            return await self._list(filters, **kwargs)

    app = FastAPI()
    app.include_router(
        router if method_name == "list_locations" else admin_location_router
    )
    app.dependency_overrides[get_location_service] = FakeLocationService

    response = TestClient(app).get(
        path,
        params=[
            ("region", "North, South"),
            ("city", "Ski City"),
            ("country", "Russia"),
            ("styles", "ski, freeride"),
            ("levels", "beginner"),
            ("city_id", "1, 2"),
            ("city_id", "3"),
            ("region_id", "4"),
            ("country_id", "5,6"),
            ("activity_id", "7,8"),
            ("styles_id", "9, 10"),
            ("levels_id", "11"),
        ],
    )

    assert response.status_code == 200
    assert captured == {
        "filters": LocationFilters(
            region=["North", "South"],
            region_id=[4],
            city=["Ski City"],
            city_id=[1, 2, 3],
            country=["Russia"],
            country_id=[5, 6],
            activity_id=[7, 8],
            styles=["ski", "freeride"],
            styles_id=[9, 10],
            levels=["beginner"],
            levels_id=[11],
        ),
        "limit": 20,
        "offset": 0,
    }


@pytest.mark.parametrize(
    "query",
    ["city_id=0", "region_id=-1", "styles_id=abc", "levels_id=1,nope"],
)
def test_location_id_filters_reject_invalid_values_with_422(query):
    app = FastAPI()
    app.include_router(router)

    response = TestClient(app).get(f"/api/locations?{query}")

    assert response.status_code == 422


def test_apply_location_filters_supports_geo_and_reference_ids():
    statement = apply_location_filters(
        select(Location),
        LocationFilters(
            region_id=[1, 2],
            city_id=[3, 4],
            country_id=[5],
            styles_id=[6, 7],
            levels_id=[8, 9],
        ),
    )
    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "regions.id IN" in compiled
    assert "locations.city_id IN" in compiled
    assert "countries.id IN" in compiled
    assert "styles.id IN" in compiled
    assert "levels.id IN" in compiled
    assert "location_styles" in compiled
    assert "location_levels" in compiled


def test_locations_openapi_keeps_activity_id_as_integer_array():
    app = FastAPI()
    app.include_router(router)

    parameters = app.openapi()["paths"]["/api/locations"]["get"]["parameters"]
    activity_id_schema = next(
        parameter["schema"]
        for parameter in parameters
        if parameter["name"] == "activity_id"
    )

    assert activity_id_schema["anyOf"][0]["type"] == "array"
    assert activity_id_schema["anyOf"][0]["items"]["type"] == "integer"


def test_apply_location_filters_uses_case_insensitive_filters_joins_geo():
    statement = apply_location_filters(
        select(Location),
        LocationFilters(
            region=["Краснодарский край", "Карачаево-Черкесия"],
            activity_id=[1, 2],
            styles=["mountain"],
            levels=["Любитель"],
        ),
        is_active=True,
    )

    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "cities" in compiled
    assert "regions" in compiled
    assert "countries" in compiled
    assert "regions.id = cities.region_id" in compiled
    assert "countries.id = regions.country_id" in compiled
    assert "lower(regions.name) IN" in compiled
    assert "cities.id = locations.city_id" in compiled
    assert "location_activities" in compiled
    assert "location_styles" in compiled
    assert "styles" in compiled
    assert "lower(styles.name) IN" in compiled
    assert "location_levels" in compiled
    assert "levels" in compiled
    assert "lower(levels.name) IN" in compiled
    assert "locations.is_active IS true" in compiled
    assert " AND " in compiled


def test_apply_style_filter_joins_styles():
    statement = apply_location_filters(
        select(Location),
        LocationFilters(styles=["mountain", "freeride"]),
    )

    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "location_styles" in compiled
    assert "styles" in compiled
    assert "styles.id = location_styles.style_id" in compiled
    assert "lower(styles.name) IN" in compiled


def test_apply_level_filter_joins_levels():
    statement = apply_location_filters(
        select(Location),
        LocationFilters(levels=["Любитель"]),
    )

    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "location_levels" in compiled
    assert "levels" in compiled
    assert "levels.id = location_levels.level_id" in compiled
    assert "lower(levels.name) IN" in compiled


def test_apply_location_filters_empty_activity_ids_skip_filter():
    statement = apply_location_filters(
        select(Location), LocationFilters(activity_id=[]), is_active=True
    )

    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "location_activities" not in compiled


def test_apply_location_filters_empty_styles_skip_filter():
    statement = apply_location_filters(
        select(Location), LocationFilters(styles=[]), is_active=True
    )

    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "location_styles" not in compiled
    assert "styles" not in compiled


def test_apply_location_filters_empty_levels_skip_filter():
    statement = apply_location_filters(
        select(Location), LocationFilters(levels=[]), is_active=True
    )

    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "location_levels" not in compiled
    assert "levels" not in compiled


def test_apply_location_filters_empty_lists_keep_other_filters():
    statement = apply_location_filters(
        select(Location),
        LocationFilters(activity_id=[], styles=[], levels=[]),
        is_active=False,
    )

    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "location_activities" not in compiled
    assert "location_styles" not in compiled
    assert "location_levels" not in compiled
    assert "locations.is_active IS false" in compiled


def test_list_location_filter_options_joins_geo_channels(monkeypatch):
    session = FakeSession()

    async def fake_execute(statement):
        compiled = str(statement.compile(dialect=postgresql.dialect()))
        if "styles" in compiled:
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: ["mountain", "freeride"])
            )
        if "levels" in compiled:
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: ["beginner"])
            )
        if "location_activities" in compiled:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [12]))
        if "regions" in compiled and "regions.name" in compiled:
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: ["Краснодарский край"])
            )
        if "cities" in compiled and "cities.name" in compiled:
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: ["Сочи"])
            )
        if "countries" in compiled and "countries.name" in compiled:
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: ["Russia"])
            )
        raise AssertionError(f"unexpected statement: {compiled}")

    monkeypatch.setattr(session, "execute", fake_execute)

    result = asyncio.run(list_location_filter_options(session))

    assert result["styles"] == ["mountain", "freeride"]
    assert result["levels"] == ["beginner"]
    assert result["activity_ids"] == [12]
    assert result["regions"] == ["Краснодарский край"]
    assert result["cities"] == ["Сочи"]
    assert result["countries"] == ["Russia"]


def test_admin_create_location_links_styles_and_levels(monkeypatch):
    session = FakeSession()
    location_in = SimpleNamespace(
        model_dump=lambda exclude_unset: {
            "name": "Роза Хутор",
            "city_id": 1,
            "latitude": 43.68,
            "longitude": 40.29,
            "activity_ids": [12],
            "styles": ["mountain"],
            "levels": ["beginner"],
        }
    )

    style = SimpleNamespace(id=1)
    level = SimpleNamespace(id=2)
    city = SimpleNamespace(id=1, region_id=1, region=SimpleNamespace(country_id=1))

    new_location = Location(
        id=7,
        slug="rosa-khutor",
        name="Роза Хутор",
        city_id=1,
    )
    new_location.activities_rel = [LocationActivity(activity_id=12)]
    new_location.styles_rel = [LocationStyle(style_id=1)]
    new_location.levels_rel = [LocationLevel(level_id=2)]

    fake_execute = make_location_execute_mock(
        city=city,
        new_location=new_location,
        distance_m=0,
        styles=[style],
        levels=[level],
    )

    monkeypatch.setattr(session, "execute", fake_execute)
    monkeypatch.setattr(session, "add", lambda obj: None)
    monkeypatch.setattr(session, "flush", session.flush)

    result = asyncio.run(admin_create_location(session, location_in))

    assert isinstance(result, Location)
    assert result.city_id == 1
    assert result.styles_rel[0].style_id == 1
    assert result.levels_rel[0].level_id == 2
    assert session.flushes == 1


def test_admin_create_location_with_empty_lists(monkeypatch):
    session = FakeSession()
    location_in = SimpleNamespace(
        model_dump=lambda exclude_unset: {
            "name": "Роза Хутор",
            "city_id": 1,
            "latitude": 43.68,
            "longitude": 40.29,
            "activity_ids": [],
            "styles": [],
            "levels": [],
        }
    )

    city = SimpleNamespace(id=1, region_id=1, region=SimpleNamespace(country_id=1))
    new_location = Location(
        id=8,
        slug="rosa",
        name="Роза Хутор",
        city_id=1,
    )

    fake_execute = make_location_execute_mock(
        city=city,
        new_location=new_location,
        distance_m=0,
    )

    monkeypatch.setattr(session, "execute", fake_execute)
    monkeypatch.setattr(session, "add", lambda obj: None)
    monkeypatch.setattr(session, "flush", session.flush)

    result = asyncio.run(admin_create_location(session, location_in))

    assert isinstance(result, Location)
    assert result.city_id == 1
    assert result.activities_rel == []
    assert result.styles_rel == []
    assert result.levels_rel == []
    assert session.flushes == 1


def test_location_name_is_unique_within_city():
    constraint = next(
        constraint
        for constraint in Location.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
        and constraint.name == "uq_city_id_name"
    )

    assert [column.name for column in constraint.columns] == ["name", "city_id"]


@pytest.mark.asyncio
async def test_admin_create_location_returns_400_and_rolls_back_on_duplicate_name(
    monkeypatch,
):
    session = FakeSession()
    service = LocationService(session)
    location_in = AdminLocationCreate(
        name="Тест",
        city_id=1,
        latitude=43.6,
        longitude=40.3,
        activity_ids=[],
        styles=[],
        levels=[],
    )

    async def fake_ensure_relations(location_in):
        return None

    async def fake_admin_create_location(db, location_in):
        raise IntegrityError("INSERT", None, AsyncpgUniqueError())

    monkeypatch.setattr(service, "_ensure_relations_exist", fake_ensure_relations)
    monkeypatch.setattr(
        "app.services.locations.admin_create_location", fake_admin_create_location
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.admin_create_location(location_in)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Location with name 'Тест' already exists"
    assert session.rollbacks == 1


@pytest.mark.asyncio
async def test_admin_create_location_service_raises_404_when_city_missing(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    location_in = AdminLocationCreate(
        name="Тест",
        city_id=999,
        latitude=43.6,
        longitude=40.3,
        activity_ids=[],
        styles=[],
        levels=[],
    )

    async def fake_ensure_relations(location_in):
        return None

    monkeypatch.setattr(service, "_ensure_relations_exist", fake_ensure_relations)

    async def fake_admin_create_location(db, location_in):
        raise CityNotFoundError(999)

    monkeypatch.setattr(
        "app.services.locations.admin_create_location",
        fake_admin_create_location,
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.admin_create_location(location_in)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "City with id 999 not found."


def test_admin_location_create_requires_city_id():
    with pytest.raises(ValidationError) as exc_info:
        AdminLocationCreate(
            name="Роза Хутор",
            activity_ids=[],
            styles=[],
            levels=[],
        )

    assert "city_id" in exc_info.value.errors()[0]["loc"]


VALID_ADMIN_LOCATION_CREATE = {
    "name": "Роза Хутор",
    "city_id": 1,
    "description": "Горнолыжный курорт",
    "latitude": 43.1234567891,
    "longitude": 40.9876543219,
}


def test_admin_location_create_strips_name_and_rounds_coordinates():
    location = AdminLocationCreate(
        **{**VALID_ADMIN_LOCATION_CREATE, "name": "  Роза Хутор  "}
    )

    assert location.name == "Роза Хутор"
    assert location.latitude == 43.123457
    assert location.longitude == 40.987654


def test_admin_location_create_accepts_boundary_values():
    location = AdminLocationCreate(
        **{
            **VALID_ADMIN_LOCATION_CREATE,
            "name": "а" * 255,
            "city_id": 2_147_483_647,
            "description": "а" * 255,
            "latitude": 90.0,
            "longitude": -180.0,
        }
    )

    assert location.city_id == 2_147_483_647
    assert len(location.description) == 255
    assert location.latitude == 90.0
    assert location.longitude == -180.0


@pytest.mark.parametrize(
    ("field", "value", "error_type"),
    [
        ("name", "   ", "string_too_short"),
        ("name", "Роза Хутор!", "string_pattern_mismatch"),
        ("name", "а" * 256, "string_too_long"),
        ("city_id", "1", "int_type"),
        ("city_id", True, "int_type"),
        ("city_id", 0, "greater_than_equal"),
        ("city_id", 2_147_483_648, "less_than_equal"),
        ("description", "а" * 256, "string_too_long"),
        ("latitude", "90", "float_type"),
        ("longitude", "40", "float_type"),
        ("latitude", -90.5, "greater_than_equal"),
        ("longitude", 180.5, "less_than_equal"),
    ],
)
def test_admin_location_create_rejects_invalid_fields(field, value, error_type):
    with pytest.raises(ValidationError) as exc_info:
        AdminLocationCreate(**{**VALID_ADMIN_LOCATION_CREATE, field: value})

    assert [(error["loc"], error["type"]) for error in exc_info.value.errors()] == [
        ((field,), error_type)
    ]


@pytest.mark.parametrize(
    ("field", "value", "error_type"),
    [
        ("name", "   ", "string_too_short"),
        ("name", "Роза Хутор!", "string_pattern_mismatch"),
        ("city_id", "1", "int_type"),
        ("city_id", True, "int_type"),
        ("city_id", 2_147_483_648, "less_than_equal"),
        ("description", "а" * 256, "string_too_long"),
        ("latitude", "90", "float_type"),
        ("longitude", "40", "float_type"),
        ("unexpected", "field", "extra_forbidden"),
    ],
)
def test_admin_location_update_rejects_invalid_fields(field, value, error_type):
    with pytest.raises(ValidationError) as exc_info:
        AdminLocationUpdate(**{field: value})

    assert [(error["loc"], error["type"]) for error in exc_info.value.errors()] == [
        ((field,), error_type)
    ]


class FakeAdminLocationCreateService:
    def __init__(self):
        self.created = None

    async def admin_create_location(self, location_data):
        self.created = location_data
        return AdminLocationRead(
            id=1,
            name=location_data.name,
            city_id=location_data.city_id,
            description=location_data.description,
            latitude=location_data.latitude,
            longitude=location_data.longitude,
            city="Сочи",
            created_at=datetime(2024, 1, 1, tzinfo=UTC),
            updated_at=datetime(2024, 1, 1, tzinfo=UTC),
        )


def _admin_location_create_app(service):
    app = FastAPI()
    app.include_router(admin_location_router)
    app.dependency_overrides[get_location_service] = lambda: service
    return app


def test_admin_location_create_endpoint_returns_201_with_created_location():
    service = FakeAdminLocationCreateService()

    response = TestClient(_admin_location_create_app(service)).post(
        "/api/admin/locations/", json=VALID_ADMIN_LOCATION_CREATE
    )

    assert response.status_code == 201
    assert service.created.name == "Роза Хутор"
    assert service.created.latitude == 43.123457
    assert service.created.longitude == 40.987654
    body = response.json()
    assert body["name"] == "Роза Хутор"
    assert body["city_id"] == 1
    assert body["latitude"] == 43.123457
    assert body["longitude"] == 40.987654


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "   "),
        ("name", "Роза Хутор!"),
        ("city_id", "1"),
        ("city_id", True),
        ("city_id", 2_147_483_648),
        ("description", "а" * 256),
        ("latitude", "90"),
        ("longitude", "40"),
    ],
)
def test_admin_location_create_endpoint_returns_422_for_invalid_payload(field, value):
    service = FakeAdminLocationCreateService()

    response = TestClient(_admin_location_create_app(service)).post(
        "/api/admin/locations/",
        json={**VALID_ADMIN_LOCATION_CREATE, field: value},
    )

    assert response.status_code == 422
    assert service.created is None


def test_admin_location_update_schema_accepts_partial_data_and_pairs_coordinates():
    update = AdminLocationUpdate(name="Updated name")
    assert update.model_dump(exclude_unset=True) == {"name": "Updated name"}

    with pytest.raises(ValidationError):
        AdminLocationUpdate(latitude=43.0)

    with pytest.raises(ValidationError):
        AdminLocationUpdate(longitude=40.0)

    update = AdminLocationUpdate(latitude=43.0, longitude=40.0)
    assert update.latitude == 43.0
    assert update.longitude == 40.0


def test_admin_location_update_rounds_coordinates():
    update = AdminLocationUpdate(latitude=43.1234567891, longitude=40.9876543219)

    assert update.latitude == 43.123457
    assert update.longitude == 40.987654


def test_admin_location_update_openapi_exposes_patch_endpoint():
    app = FastAPI()
    app.include_router(admin_location_router)

    operation = app.openapi()["paths"]["/api/admin/locations/{location_id}"]["patch"]
    schema_ref = operation["requestBody"]["content"]["application/json"]["schema"][
        "$ref"
    ]
    update_schema = app.openapi()["components"]["schemas"][
        schema_ref.rsplit("/", maxsplit=1)[-1]
    ]

    assert update_schema.get("required", []) == []
    assert operation["responses"]["200"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("AdminLocationRead")


@pytest.mark.asyncio
async def test_admin_update_location_crud_updates_inactive_location(monkeypatch):
    session = FakeSession()
    location = make_location(name="Old name", is_active=False)

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        assert db is session
        assert location_id == 17
        assert only_active is False
        return location

    async def fake_execute(statement):
        return SimpleNamespace(scalar_one=lambda: location)

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )
    monkeypatch.setattr(session, "execute", fake_execute)

    result = await crud_admin_update_location(
        session, 17, AdminLocationUpdate(name="Updated name")
    )

    assert result is location
    assert location.name == "Updated name"
    assert session.flushes == 1


@pytest.mark.asyncio
async def test_admin_update_location_refreshes_city_fields_after_city_change(
    monkeypatch,
):
    session = FakeSession()
    old_city = SimpleNamespace(name="Старый город")
    new_city = SimpleNamespace(name="Боярка")
    location = make_location(city_id=1, city_rel=old_city, coords="location-coords")
    executed_statements = []

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        assert only_active is False
        return location

    async def fake_execute(statement):
        executed_statements.append(statement)
        if len(executed_statements) == 1:
            return SimpleNamespace(scalar_one_or_none=lambda: new_city)
        return SimpleNamespace(scalar_one=lambda: location)

    async def fake_distance_to_city_km(db, *, location_coords, city_id):
        assert location_coords == location.coords
        assert city_id == 67
        return Decimal("4.500")

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )
    monkeypatch.setattr(session, "execute", fake_execute)
    monkeypatch.setattr(
        "app.crud.locations._get_distance_to_city_km", fake_distance_to_city_km
    )

    result = await crud_admin_update_location(
        session, 8, AdminLocationUpdate(city_id=67)
    )

    assert result.city_rel.name == "Боярка"
    assert result.city_id == 67
    assert executed_statements[-1].get_execution_options()["populate_existing"] is True
    assert session.flushes == 1


@pytest.mark.asyncio
async def test_admin_update_location_service_returns_updated_location(monkeypatch):
    session = FakeSession()
    service = LocationService(session)
    location = make_location(name="Updated name")
    update = AdminLocationUpdate(name="Updated name")

    async def fake_admin_update_location(db, location_id, location_in):
        assert db is session
        assert location_id == location.id
        assert location_in is update
        return location

    monkeypatch.setattr(
        "app.services.locations.admin_update_location", fake_admin_update_location
    )

    result = await service.admin_update_location(location.id, update)

    assert result.id == location.id
    assert result.name == "Updated name"


@pytest.mark.asyncio
async def test_admin_update_location_service_raises_404_when_location_missing(
    monkeypatch,
):
    service = LocationService(FakeSession())

    async def fake_admin_update_location(db, location_id, location_in):
        return None

    monkeypatch.setattr(
        "app.services.locations.admin_update_location", fake_admin_update_location
    )
    update = AdminLocationUpdate(name="Updated")

    with pytest.raises(HTTPException) as exc_info:
        await service.admin_update_location(999, update)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Location not found"


@pytest.mark.asyncio
async def test_admin_update_location_returns_location_when_fields_set_is_empty(
    monkeypatch,
):
    session = FakeSession()
    location = make_location(id=1)

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        assert only_active is False
        return location

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )

    result = await crud_admin_update_location(session, 1, AdminLocationUpdate())

    assert result is location
    assert session.flushes == 0


@pytest.mark.asyncio
async def test_admin_update_location_returns_none_when_missing(monkeypatch):
    session = FakeSession()

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        return None

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )

    result = await crud_admin_update_location(
        session, 999, AdminLocationUpdate(name="X")
    )
    assert result is None
    assert session.flushes == 0


@pytest.mark.asyncio
async def test_admin_update_location_updates_only_provided_fields(monkeypatch):
    session = FakeSession()
    location = make_location(id=1, name="Old", description="Old desc")

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        return location

    async def fake_execute(statement):
        return SimpleNamespace(scalar_one=lambda: location)

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )
    monkeypatch.setattr(session, "execute", fake_execute)

    result = await crud_admin_update_location(
        session, 1, AdminLocationUpdate(name="New")
    )

    assert result.name == "New"
    assert result.description == "Old desc"
    assert session.flushes == 1


@pytest.mark.asyncio
async def test_admin_update_location_updates_activity_ids_when_provided(monkeypatch):
    session = FakeSession()
    location = make_location(id=1)
    location.activities_rel = []

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        return location

    async def fake_execute(statement):
        compiled = str(statement.compile(dialect=postgresql.dialect()))
        if "location_styles" in compiled or "styles" in compiled:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=list))
        if "levels" in compiled:
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=list))
        return SimpleNamespace(scalar_one=lambda: location)

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )
    monkeypatch.setattr(session, "execute", fake_execute)

    await crud_admin_update_location(
        session, 1, AdminLocationUpdate(activity_ids=[1, 2])
    )

    assert [a.activity_id for a in location.activities_rel] == [1, 2]


@pytest.mark.asyncio
async def test_admin_update_location_recomputes_distance_when_coords_change(
    monkeypatch,
):
    session = FakeSession()
    location = make_location(id=1, coords="old-coords", distance_to_city_km=10)
    location.city_id = 1

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        return location

    async def fake_execute(statement):
        return SimpleNamespace(scalar_one=lambda: location)

    async def fake_distance(db, *, location_coords, city_id):
        return Decimal("4.500")

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )
    monkeypatch.setattr(session, "execute", fake_execute)
    monkeypatch.setattr("app.crud.locations._get_distance_to_city_km", fake_distance)

    await crud_admin_update_location(
        session, 1, AdminLocationUpdate(latitude=43.6, longitude=40.3)
    )

    assert location.distance_to_city_km == Decimal("4.500")


@pytest.mark.asyncio
async def test_admin_update_location_recomputes_distance_when_city_changes(
    monkeypatch,
):
    session = FakeSession()
    location = make_location(id=1, coords="coords", distance_to_city_km=10)
    location.city_id = 1

    new_city = SimpleNamespace(id=2, name="New city")

    async def fake_get_location_by_id(db, location_id, *, only_active=True):
        return location

    async def fake_execute(statement):
        return SimpleNamespace(
            scalar_one_or_none=lambda: new_city,
            scalar_one=lambda: location,
        )

    async def fake_distance(db, *, location_coords, city_id):
        assert city_id == 2
        return Decimal("7.000")

    monkeypatch.setattr(
        "app.crud.locations.get_location_by_id", fake_get_location_by_id
    )
    monkeypatch.setattr(session, "execute", fake_execute)
    monkeypatch.setattr("app.crud.locations._get_distance_to_city_km", fake_distance)

    await crud_admin_update_location(session, 1, AdminLocationUpdate(city_id=2))

    assert location.city_id == 2
    assert location.distance_to_city_km == Decimal("7.000")


def test_admin_create_location_computes_distance(monkeypatch):
    session = FakeSession()
    location_in = SimpleNamespace(
        model_dump=lambda exclude_unset: {
            "name": "Роза Хутор",
            "city_id": 1,
            "latitude": 43.68,
            "longitude": 40.29,
            "activity_ids": [],
            "styles": [],
            "levels": [],
        }
    )

    city = SimpleNamespace(id=1, region_id=1, region=SimpleNamespace(country_id=1))
    new_location = Location(
        id=8,
        slug="rosa",
        name="Роза Хутор",
        city_id=1,
        distance_to_city_km=Decimal("1681.346"),
    )

    fake_execute = make_location_execute_mock(
        city=city,
        new_location=new_location,
        distance_m=1681346.123,
    )

    monkeypatch.setattr(session, "execute", fake_execute)
    monkeypatch.setattr(session, "add", lambda obj: None)
    monkeypatch.setattr(session, "flush", session.flush)

    result = asyncio.run(admin_create_location(session, location_in))

    assert isinstance(result, Location)
    assert result.distance_to_city_km == Decimal("1681.346")


def test_filter_within_radius_works_for_location():
    statement = select(Location)
    result = filter_within_radius(
        statement,
        coords_column=Location.coords,
        latitude=54.79,
        longitude=56.03,
        radius=100,
    )

    compiled = str(result.compile(dialect=postgresql.dialect()))
    assert "ST_DWithin" in compiled
    assert "locations.coords" in compiled


@pytest.mark.asyncio
async def test_ensure_relations_returns_early_when_no_relation_fields(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    called = {"options": 0}

    async def fake_get_reference_options(db):
        called["options"] += 1
        return {}

    monkeypatch.setattr(
        "app.services.locations.get_reference_options", fake_get_reference_options
    )

    await service._ensure_relations_exist(AdminLocationUpdate(name="Only name"))

    assert called["options"] == 0


@pytest.mark.asyncio
async def test_ensure_relations_passes_when_all_values_exist(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_get_reference_options(db):
        return {"styles": {"mountain", "freeride"}, "levels": {"beginner"}}

    monkeypatch.setattr(
        "app.services.locations.get_reference_options", fake_get_reference_options
    )

    location_in = AdminLocationUpdate(styles=["mountain"], levels=["beginner"])
    await service._ensure_relations_exist(location_in)


@pytest.mark.asyncio
async def test_ensure_relations_raises_422_with_missing_styles_and_levels(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_get_reference_options(db):
        return {"styles": {"mountain"}, "levels": {"beginner"}}

    monkeypatch.setattr(
        "app.services.locations.get_reference_options", fake_get_reference_options
    )

    location_in = AdminLocationUpdate(
        styles=["mountain", "unknown_style"],
        levels=["unknown_level"],
    )

    with pytest.raises(HTTPException) as exc_info:
        await service._ensure_relations_exist(location_in)

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == {
        "styles": ["unknown_style"],
        "levels": ["unknown_level"],
    }


@pytest.mark.asyncio
async def test_ensure_relations_ignores_fields_not_in_model_fields_set(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_get_reference_options(db):
        return {"styles": {"mountain"}, "levels": {"beginner"}}

    monkeypatch.setattr(
        "app.services.locations.get_reference_options", fake_get_reference_options
    )

    await service._ensure_relations_exist(AdminLocationUpdate(name="Just name"))


from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_admin_delete_location_success(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_delete(db, location_id):
        assert db is session
        assert location_id == 42
        return True

    publish_mock = AsyncMock()

    monkeypatch.setattr(
        "app.services.locations.admin_delete_location_by_id_without_commit",
        fake_delete,
    )
    monkeypatch.setattr(
        service.task_publisher,
        "delete_favorite_locations",
        publish_mock,
    )

    await service.admin_delete_location(42)

    publish_mock.assert_awaited_once_with(location_id=42)


@pytest.mark.asyncio
async def test_admin_delete_location_raises_404_when_not_found(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    async def fake_delete(db, location_id):
        return False

    monkeypatch.setattr(
        "app.services.locations.admin_delete_location_by_id_without_commit", fake_delete
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.admin_delete_location(999)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Location not found"


@pytest.mark.asyncio
async def test_admin_delete_location_returns_false_when_missing(monkeypatch):
    session = FakeSession()

    async def fake_execute(statement):
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    monkeypatch.setattr(session, "execute", fake_execute)

    result = await admin_delete_location_by_id_without_commit(session, 999)
    assert result is False


@pytest.mark.asyncio
async def test_admin_update_location_service_raises_404_when_city_missing(monkeypatch):
    session = FakeSession()
    service = LocationService(session)

    update = AdminLocationUpdate(city_id=999)

    async def fake_ensure_relations(location_in):
        return None

    monkeypatch.setattr(service, "_ensure_relations_exist", fake_ensure_relations)

    async def fake_crud_update(db, location_id, location_in):
        raise CityNotFoundError(999)

    monkeypatch.setattr(
        "app.services.locations.admin_update_location", fake_crud_update
    )

    with pytest.raises(HTTPException) as exc_info:
        await service.admin_update_location(1, update)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "City with id 999 not found."


@pytest.mark.asyncio
async def test_list_locations_in_radius_returns_wrapped_response(monkeypatch):
    session = FakeSession()
    service = LocationService(session)
    location = make_location(id=1)

    async def fake_list_within_radius(db, **kwargs):
        assert db is session
        assert kwargs["latitude"] == 43.6
        assert kwargs["longitude"] == 40.3
        assert kwargs["radius"] == 5.0
        assert kwargs["limit"] == 10
        assert kwargs["offset"] == 0
        return [location], 1

    monkeypatch.setattr(
        "app.services.locations.list_locations_within_radius",
        fake_list_within_radius,
    )

    result = await service.list_locations_in_radius(
        latitude=43.6, longitude=40.3, radius=5.0, limit=10, offset=0
    )

    assert result.total == 1
    assert result.radius == 5.0
    assert result.limit == 10
    assert len(result.items) == 1
