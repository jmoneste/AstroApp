"""Bounded support traces containing structured events without request payloads."""
from collections import deque
from datetime import datetime, timezone
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
import json

from .security import require_session, session

router = APIRouter(prefix="/api/diagnostics/trace")
lock = Lock()
events = deque(maxlen=12000)
started = None
dropped = 0


def record(source, event, **fields):
    global dropped
    with lock:
        if started is None:
            return
        if len(events) == events.maxlen:
            dropped += 1
        events.append(dict(at=timestamp(), source=source, event=event, **fields))


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def administrator(digest=Depends(require_session)):
    account = session(digest)
    if not account or account["role"] != "administrator":
        raise HTTPException(403, "Administrator permission required")


@router.get("", dependencies=[Depends(administrator)])
def status():
    with lock:
        return {"started_at": started, "events": len(events)}


@router.post("", dependencies=[Depends(administrator)])
def start():
    global started, dropped
    with lock:
        if started is None:
            started = timestamp()
            dropped = 0
            events.clear()
        return {"started_at": started, "events": len(events)}


@router.post("/collect", dependencies=[Depends(administrator)])
def collect():
    global started
    with lock:
        if started is None:
            raise HTTPException(409, "Enable traces before collecting logs")
        report = dict(started_at=started, stopped_at=timestamp(), dropped_events=dropped, events=list(events))
        started = None
        events.clear()
    return Response(json.dumps(report, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="astroapp-trace.json"'})
