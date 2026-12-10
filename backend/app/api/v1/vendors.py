"""/api/v1/vendors routes: a user's own vendor application and store.

``VendorDep`` admits any VENDOR, whatever the application status, so pending and
rejected vendors can see their status and fix their details. Selling routes will use
``ApprovedVendorDep`` instead. The profile is always looked up from the logged-in
user, never from an id in the request.
"""

from typing import Annotated

from fastapi import APIRouter, Body, Request, status

from app.core.dependencies import VendorDep, VerifiedUserDep
from app.core.rate_limit import VENDOR_APPLY_LIMIT, limiter
from app.db.session import SessionDep
from app.schemas.vendor import (
    VendorApplyRequest,
    VendorApplyResponse,
    VendorRead,
    VendorResubmitRequest,
    VendorUpdateRequest,
)
from app.services import vendor_service

router = APIRouter(prefix="/vendors", tags=["vendors"])


@router.get("/me", response_model=VendorRead, responses={404: {"description": "No profile"}})
async def get_my_vendor(user: VendorDep, session: SessionDep) -> VendorRead:
    return VendorRead.model_validate(await vendor_service.get_my_vendor(session, user))


@router.patch(
    "/me", response_model=VendorRead, responses={409: {"description": "GST number taken"}}
)
async def update_my_vendor(
    body: VendorUpdateRequest, user: VendorDep, session: SessionDep
) -> VendorRead:
    return VendorRead.model_validate(await vendor_service.update_my_vendor(session, user, body))


@router.post(
    "/apply",
    status_code=status.HTTP_201_CREATED,
    response_model=VendorApplyResponse,
    responses={
        403: {"description": "Admin, inactive or unverified account"},
        409: {"description": "Already applied, or GST number taken"},
    },
)
@limiter.limit(VENDOR_APPLY_LIMIT)
async def apply(
    request: Request,  # required by slowapi
    body: VendorApplyRequest,
    user: VerifiedUserDep,  # active and email-verified
    session: SessionDep,
) -> VendorApplyResponse:
    vendor = await vendor_service.apply(session, user, body)
    return VendorApplyResponse(
        message="Application submitted. An admin will review it.",
        vendor=VendorRead.model_validate(vendor),
    )


@router.patch(
    "/me/submit-for-review",
    response_model=VendorRead,
    responses={409: {"description": "Not REJECTED, or GST number taken"}},
)
async def submit_for_review(
    user: VendorDep,
    session: SessionDep,
    body: Annotated[VendorResubmitRequest | None, Body()] = None,
) -> VendorRead:
    return VendorRead.model_validate(await vendor_service.resubmit(session, user, body))
