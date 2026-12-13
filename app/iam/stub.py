"""S2-IAM integration stub.

Production replaces this module with the S2-IAM client; the contract is:
verify the bearer token, return the caller's user id, org id and permission codes.
The stub trusts the gateway headers X-User-Id / X-Org-Id / X-Perms / X-Roles,
which is why it must never be exposed without the gateway in front of it.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    org_id: uuid.UUID
    perms: frozenset[str]
    roles: tuple[str, ...] = ()


def _parse_uuid(value: str | None, header: str) -> uuid.UUID:
    if not value:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "missing_identity", "message": f"{header} is required"},
        )
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "bad_identity", "message": f"{header} is not a UUID"},
        ) from exc


def get_principal(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_perms: str | None = Header(default=None, alias="X-Perms"),
    x_roles: str | None = Header(default=None, alias="X-Roles"),
) -> Principal:
    perms = frozenset(item.strip() for item in (x_perms or "").split(",") if item.strip())
    roles = tuple(item.strip() for item in (x_roles or "").split(",") if item.strip())
    return Principal(
        user_id=_parse_uuid(x_user_id, "X-User-Id"),
        org_id=_parse_uuid(x_org_id, "X-Org-Id"),
        perms=perms,
        roles=roles,
    )


def require_perm(code: str):
    """FastAPI dependency factory; 403 when the permission code is absent."""

    def _guard(principal: Principal = Depends(get_principal)) -> Principal:
        if "*" in principal.perms or code in principal.perms:
            return principal
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "permission_denied", "message": f"{code} is required"},
        )

    return _guard