"""Vendor-side request/response schemas (/vendors).

Requests forbid unknown fields, so ``status``, ``user_id``, ``approved_by`` and the
like are a 422: the client can never set an application's status.
"""

from datetime import datetime
from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    StringConstraints,
    model_validator,
)

from app.models.enums import VendorStatus
from app.models.vendor import GSTIN_PATTERN


def _normalise_gst(value: object) -> object:
    # Upper-case BEFORE the pattern runs: pydantic checks StringConstraints' pattern
    # before its own to_upper, so "27aapfu0939f1zv" would otherwise be refused.
    return value.strip().upper() if isinstance(value, str) else value


GstNumber = Annotated[
    str, BeforeValidator(_normalise_gst), StringConstraints(pattern=GSTIN_PATTERN)
]
ShopName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=160)]
BusinessAddress = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VendorApplyRequest(_Strict):
    shop_name: ShopName
    business_address: BusinessAddress
    gst_number: GstNumber | None = None  # optional (decision A34)


class _VendorChanges(_Strict):
    """Partial store details: only the fields sent change. ``gst_number: null`` removes
    the GST number; shop name and address can be changed but not removed."""

    shop_name: ShopName | None = None
    business_address: BusinessAddress | None = None
    gst_number: GstNumber | None = None

    @model_validator(mode="after")
    def _no_null_required_fields(self) -> "_VendorChanges":
        for name in ("shop_name", "business_address"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class VendorUpdateRequest(_VendorChanges):
    @model_validator(mode="after")
    def _not_empty(self) -> "VendorUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("Send at least one field to update")
        return self


class VendorResubmitRequest(_VendorChanges):
    """Optional corrections applied in the same transaction as the resubmission.
    An empty body (or none) resubmits the details as they are."""


class VendorRead(BaseModel):
    """The vendor's own view of their application. Admin ids are not shown to the
    vendor; the times and the reason are."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    shop_name: str
    business_address: str
    gst_number: str | None
    status: VendorStatus
    rejection_reason: str | None
    approved_at: datetime | None
    rejected_at: datetime | None
    created_at: datetime
    updated_at: datetime


class VendorApplyResponse(BaseModel):
    message: str
    vendor: VendorRead
