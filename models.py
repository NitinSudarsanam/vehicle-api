from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class Vehicle(BaseModel):
    """Vehicle record."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    vin: str = Field(min_length=17, max_length=17, pattern=r"^[A-Za-z0-9]+$")
    manufacturer_name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=1000)
    horse_power: int = Field(strict=True, gt=0, le=10_000)
    model_name: str = Field(min_length=1, max_length=100)
    model_year: int = Field(strict=True, ge=1886, le=2100)
    purchase_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    fuel_type: str = Field(min_length=1, max_length=50)

