"""Validated, source-relative regions for the optional split-screen layout."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Region(BaseModel):
    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)
    width: float = Field(ge=0.01, le=1, allow_inf_nan=False)
    height: float = Field(ge=0.01, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def within_frame(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("Region must fit within the source frame.")
        return self


class SplitLayout(BaseModel):
    mode: Literal["split"] = "split"
    facecam: Region
    gameplay: Region
    top_fraction: float = Field(default=0.4, ge=0.2, le=0.6, allow_inf_nan=False)
