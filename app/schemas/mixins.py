from __future__ import annotations

from pydantic import BaseModel, model_validator


class PaginationMixin(BaseModel):
    total: int
    limit: int
    offset: int


class RoundCoordinatesMixin(BaseModel):
    @model_validator(mode="after")
    def round_lat_lon(self):
        if self.latitude is not None and self.longitude is not None:
            self.latitude = round(self.latitude, 6)
            self.longitude = round(self.longitude, 6)
        return self
