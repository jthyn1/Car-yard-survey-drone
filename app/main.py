"""API layer: authentication, schema validation, error envelope. No business logic here."""
import hmac
import os

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import auth, checker, db, history, ingest, pipeline, publication, review, views
from app.db import get_conn  # noqa: F401  (tests override this dependency)
from app.errors import ApiError

app = FastAPI(title="Car Yard Survey")
app.include_router(views.router)  # P1 customer portal and P3 review console (HTML)


@app.exception_handler(ApiError)
def _api_error(request, exc: ApiError):
    return JSONResponse(exc.body, status_code=exc.status)


@app.exception_handler(RequestValidationError)
def _schema_error(request, exc):
    return JSONResponse({"error_code": "SCHEMA_INVALID", "message": str(exc.errors()), "retryable": False},
                        status_code=422)


def device_id(x_device_key: str = Header(None)):
    """Each ground station has its own key. DEVICE_KEYS looks like 'GS-01:secret1,GS-02:secret2'."""
    for pair in os.environ.get("DEVICE_KEYS", "").split(","):
        dev, _, key = pair.partition(":")
        if x_device_key and key and hmac.compare_digest(key, x_device_key):
            return dev
    raise ApiError(401, "UNAUTHENTICATED", "unknown device key")


def staff(x_role_token: str = Header(None)):
    """CH-08 simple role tokens (app/auth.py). Returns (role, user_id); the user ID becomes the audit actor (DD-10)."""
    who = auth.role_for_token(x_role_token)
    if who is None:
        raise ApiError(401, "UNAUTHENTICATED", "unknown role token")
    return who


def reviewer(who=Depends(staff)):
    if who[0] != "reviewer":
        raise ApiError(403, "FORBIDDEN", "reviewer role required")
    return f"reviewer:{who[1]}"


@app.get("/health")
def health():
    return {"status": "ok"}


# --- IF-03 Edge API ---

SAFE_ID = r"^[A-Za-z0-9_-]+$"  # IDs become file names in staging


class FrameMeta(BaseModel):
    frame_id: str = Field(pattern=SAFE_ID)
    stall_id: str = Field(pattern=SAFE_ID)
    view_type: str = Field(pattern="^(overhead|oblique|engine_bay)$")
    capture_ts: str
    sha256: str
    bytes: int
    pose: dict | None = None


class Manifest(BaseModel):
    schema_version: str
    mission_id: str = Field(pattern=SAFE_ID)
    section_id: str
    device_id: str
    frame_count: int
    frames: list[FrameMeta]


@app.post("/edge/missions/{mission_id}/uploads")
def create_upload(mission_id: str, manifest: Manifest, dev=Depends(device_id), conn=Depends(get_conn)):
    if manifest.mission_id != mission_id:
        raise ApiError(422, "SCHEMA_INVALID", "mission_id in path and body differ")
    return {"upload_id": ingest.create_upload(conn, dev, manifest.model_dump())}


@app.put("/edge/uploads/{upload_id}/frames/{frame_id}")
async def put_frame(upload_id: str, frame_id: str, request: Request, x_content_sha256: str = Header(...),
                    dev=Depends(device_id), conn=Depends(get_conn)):
    return {"result": ingest.put_frame(conn, dev, upload_id, frame_id, await request.body(), x_content_sha256)}


@app.post("/edge/uploads/{upload_id}/commit")
def commit_upload(upload_id: str, dev=Depends(device_id), conn=Depends(get_conn)):
    result = ingest.commit(conn, dev, upload_id)
    pipeline.run(conn, upload_id)  # PR-02: processing starts only after commit
    return {"result": result}

# --- IF-06 / IF-08 review (P3) ---

class Change(BaseModel):
    field: str
    new_value: str | int | None


class ReviewAction(BaseModel):
    schema_version: str
    action_id: str = Field(min_length=1)
    expected_version: int
    action: str = Field(pattern="^(APPROVE|CORRECT|REJECT|CONFIRM_REMOVAL|REVERT_HIDE)$")
    changes: list[Change] = []
    reason_code: str | None = None
    comment: str | None = None


@app.get("/review/queue")
def review_queue(who=Depends(reviewer), conn=Depends(get_conn)):
    return {"items": review.queue(conn)}


@app.get("/review/proposals/{proposal_id}")
def review_detail(proposal_id: str, who=Depends(reviewer), conn=Depends(get_conn)):
    return review.detail(conn, proposal_id)


@app.post("/review/proposals/{proposal_id}/actions")
def review_action(proposal_id: str, body: ReviewAction, who=Depends(reviewer), conn=Depends(get_conn)):
    return review.act(conn, proposal_id, body.model_dump(), who)


@app.get("/review/stalls/{stall_id}/history")
def stall_history(stall_id: str, who=Depends(reviewer), conn=Depends(get_conn)):
    """E-07: every audited event for one stall, oldest first."""
    return {"stall_id": stall_id, "events": history.stall_history(conn, stall_id)}


# --- administration (P4 subset) ---

class ModeChange(BaseModel):
    mode: str


@app.post("/admin/publication-mode")
def change_mode(body: ModeChange, who=Depends(staff), conn=Depends(get_conn)):
    checker.set_publication_mode(conn, body.mode, f"{who[0]}:{who[1]}", who[0])
    return {"publication_mode": checker.publication_mode(conn)}


# --- IF-07 public availability (P1) ---

@app.get("/public/vehicles")
def public_vehicles(make: str | None = None, model: str | None = None, year: int | None = None,
                    conn=Depends(get_conn)):
    return {"results": publication.public_search(conn, make, model, year)}

# verified 2026-12-04