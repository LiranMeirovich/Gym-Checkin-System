"""Special groups as JSON (design doc: "Special groups").

- ``GET /api/groups``: every group, by name, for the Settings panel and the
  customer page's picker (``customers.set_group``).
- ``POST /api/groups``: add one; ``PUT /api/groups/{id}``: rename one
  (``settings.edit``). Both answer with the updated list. A bad or taken
  name is a 400; nothing is saved.
- ``PUT /api/customers/{id}/group``: the customer's group, or none
  (``customers.set_group``). Answers with the customer.

Owner and managers only.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.responses import JSONResponse

from app.admin.api.customers import CustomerId, customer_or_404, details
from app.admin.api.schemas import (
    MAX_ID,
    CustomerConflict,
    CustomerDetails,
    CustomerGroupChoice,
    GroupAnswer,
    GroupList,
    GroupNameRequest,
    GroupRefused,
    NotLoggedIn,
)
from app.admin.security import StaffLogin, require_permission
from app.core.customers import CustomerInactiveError
from app.core.db import DbSession
from app.core.groups import (
    GroupNameTakenError,
    InvalidGroupNameError,
    add_group,
    list_groups,
    rename_group,
    set_group,
)
from app.core.models import CustomerGroup
from app.core.permissions import Permission

router = APIRouter(
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": NotLoggedIn},
        status.HTTP_403_FORBIDDEN: {},
    },
)

CanEdit = Annotated[StaffLogin, Depends(require_permission(Permission.SETTINGS_EDIT))]
CanSetGroup = Annotated[
    StaffLogin, Depends(require_permission(Permission.CUSTOMERS_SET_GROUP))
]
GroupId = Annotated[int, Path(ge=1, le=MAX_ID)]

NOT_FOUND = {status.HTTP_404_NOT_FOUND: {}}
REFUSED = {status.HTTP_400_BAD_REQUEST: {"model": GroupRefused}}


@router.get("/groups")
def groups(db: DbSession, _login: CanSetGroup) -> GroupList:
    return _list(db)


@router.post(
    "/groups",
    status_code=status.HTTP_201_CREATED,
    response_model=GroupList,
    responses=REFUSED,
)
def add(
    body: GroupNameRequest, db: DbSession, login: CanEdit
) -> GroupList | JSONResponse:
    try:
        add_group(db, body.name, by=login.staff)
    except (InvalidGroupNameError, GroupNameTakenError) as refused:
        return _refused(refused)
    return _list(db)


@router.put(
    "/groups/{group_id}",
    response_model=GroupList,
    responses={**NOT_FOUND, **REFUSED},
)
def rename(
    group_id: GroupId, body: GroupNameRequest, db: DbSession, login: CanEdit
) -> GroupList | JSONResponse:
    group = _group_or_404(db, group_id)
    try:
        rename_group(db, group, body.name, by=login.staff)
    except (InvalidGroupNameError, GroupNameTakenError) as refused:
        return _refused(refused)
    return _list(db)


@router.put(
    "/customers/{customer_id}/group",
    response_model=CustomerDetails,
    responses={**NOT_FOUND, status.HTTP_409_CONFLICT: {"model": CustomerConflict}},
)
def set_customer_group(
    customer_id: CustomerId,
    body: CustomerGroupChoice,
    db: DbSession,
    login: CanSetGroup,
) -> CustomerDetails | JSONResponse:
    customer = customer_or_404(db, customer_id)
    group = None if body.group_id is None else _group_or_404(db, body.group_id)
    try:
        set_group(db, customer, group, by=login.staff)
    except CustomerInactiveError:
        answer = CustomerConflict(error="customer_inactive")
        return JSONResponse(answer.model_dump(), status.HTTP_409_CONFLICT)
    return details(db, customer)


def _list(db: DbSession) -> GroupList:
    return GroupList(
        groups=[GroupAnswer(id=group.id, name=group.name) for group in list_groups(db)]
    )


def _group_or_404(db: DbSession, group_id: int) -> CustomerGroup:
    group = db.get(CustomerGroup, group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return group


def _refused(refused: InvalidGroupNameError | GroupNameTakenError) -> JSONResponse:
    # Answered, not raised: nothing was written.
    taken = isinstance(refused, GroupNameTakenError)
    answer = GroupRefused(error="name_taken" if taken else "invalid_name")
    return JSONResponse(answer.model_dump(), status.HTTP_400_BAD_REQUEST)
