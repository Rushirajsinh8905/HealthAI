"""Verify Supabase sessions and fetch only the authenticated profile's history."""

import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID

import httpx
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .forecasting import PARTS, Observation

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Session:
    user_id: str
    token: str = field(repr=False)


def client(token):
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = (
        os.getenv("SUPABASE_PUBLISHABLE_KEY")
        or os.getenv("SUPABASE_ANON_KEY")
        or os.getenv("SUPABASE_SERVICE_KEY")
    )
    if not (url and key):
        raise HTTPException(503, "Supabase is not configured")
    return httpx.AsyncClient(
        base_url=url,
        timeout=8.0,
        headers={
            "apikey": key,
            "Authorization": "Bearer " + token,
        },
    )


async def verify(
    credentials: HTTPAuthorizationCredentials | None, claimed: str | None
) -> Session:
    if credentials is None:
        raise HTTPException(401, "Sign in to access saved history")
    token = credentials.credentials
    try:
        async with client(token) as http:
            response = await http.get("/auth/v1/user")
            if response.status_code in (400, 401, 403):
                raise HTTPException(401, "Invalid or expired session")
            response.raise_for_status()
            uid = str(UUID(response.json()["id"]))
    except (httpx.HTTPError, TypeError, ValueError, KeyError) as exc:
        raise HTTPException(503, "Could not verify the session") from exc
    if claimed is not None and uid != claimed:
        raise HTTPException(403, "User ID does not match the signed-in account")
    return Session(uid, token)


async def previous_days(session: Session, today: date) -> list[Observation]:
    fields = [part.lower() for part in PARTS]
    params = {
        "select": ",".join(["user_id", "date", *fields]),
        "user_id": f"eq.{session.user_id}",
        "and": f"(date.gte.{today - timedelta(days=27)},date.lt.{today})",
        "order": "date.desc",
        "limit": "27",
    }
    try:
        async with client(session.token) as http:
            response = await http.get("/rest/v1/daily_logs", params=params)
            response.raise_for_status()
            records = response.json()
        seen = set()
        result = []
        for row in records:
            if row["user_id"] != session.user_id:
                raise ValueError("Unexpected profile")
            day = date.fromisoformat(row["date"])
            if day in seen or day >= today or day < today - timedelta(days=27):
                raise ValueError("Unexpected history date")
            seen.add(day)
            if all(row[key] is not None for key in fields):
                result.append(
                    Observation(day, tuple(float(row[key]) for key in fields))
                )
        return result
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(503, "Unable to read consistent daily history") from exc
