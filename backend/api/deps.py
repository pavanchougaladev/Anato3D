"""FastAPI dependencies: settings, sessions, API-key guard, audit helper."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.database.models import AuditEvent
from backend.database.session import get_session_factory


def get_db() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]


def get_app_settings() -> Settings:
    return get_settings()


def require_api_key(
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    """Optional bearer-style guard: enforced only when ANATO3D_API_KEY is set.

    TRD section 10 prefers local-only operation; when hosted, set the key and
    TLS-terminate in front. Every case/artifact route goes through this.
    """
    if settings.api_key is None:
        return
    if x_api_key != settings.api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or invalid X-API-Key",
        )


AuthDep = Annotated[None, Depends(require_api_key)]


def audit(session: Session, case_id: str | None, action: str, details: dict | None = None) -> None:
    """Append an audit event for case access/changes (doc 05 section 3)."""
    session.add(
        AuditEvent(case_id=case_id, actor_id="local-user", action=action, details=details or {})
    )
    session.commit()
