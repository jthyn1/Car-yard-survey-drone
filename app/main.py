"""API layer: authentication, schema validation, error envelope. No business logic here."""
import hmac
import os

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import db, ingest, pipeline
from app.errors import ApiError

app = FastAPI(title="Car Yard Survey")


@app.exception_handler(ApiError)
def _api_error(request, exc: ApiError):
    return JSONResponse(exc.body, status_code=exc.status)


@app.exception_handler(RequestValidationError)
def _schema_error(request, exc):
    return JSONResponse({"error_code": "SCHEMA_INVALID", "message": str(exc.errors()), "retryable": False},
                        status_code=422)


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def device_id(x_device_key: str = Header(None)):
    """Each ground station has its own key. DEVICE_KEYS looks like 'GS-01:secret1,GS-02:secret2'."""
    for pair in os.environ.get("DEVICE_KEYS", "").split(","):
        dev, _, key = pair.partition(":")
        if x_device_key and key and hmac.compare_digest(key, x_device_key):
            return dev
    raise ApiError(401, "UNAUTHENTICATED", "unknown device key")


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
# verified 2026-12-04