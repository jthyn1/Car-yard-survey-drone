"""Server-rendered pages (D8): P1 Customer Availability Portal and P3 Review Console.

The pages call the same service functions as the JSON API, so every rule (whitelist, version check, reasons, blind
items) applies here too. The console keeps the reviewer's role token in an HttpOnly, SameSite=Strict cookie.
"""
import re
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app import auth, publication, review
from app.db import get_conn
from app.errors import ApiError
from app.frameprep import redacted_dir
from app.recognition import COLORS, CONDITIONS

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).with_name("templates"))
COOKIE = "role_token"
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class LoginRequired(Exception):
    pass


def console_reviewer(request: Request):
    who = auth.role_for_token(request.cookies.get(COOKIE))
    if who is None or who[0] != "reviewer":
        raise LoginRequired()
    return f"reviewer:{who[1]}"


# --- P1 customer portal (IF-07 whitelist only) ---

@router.get("/", response_class=HTMLResponse)
def portal(request: Request, make: str = "", model: str = "", year: str = "", conn=Depends(get_conn)):
    year_int = int(year) if year.isdigit() else None
    results = publication.public_search(conn, make or None, model or None, year_int)
    return templates.TemplateResponse(request, "portal.html",
                                      {"results": results, "make": make, "model": model, "year": year})


@router.get("/vehicles/{vehicle_id}", response_class=HTMLResponse)
def vehicle_page(request: Request, vehicle_id: str, conn=Depends(get_conn)):
    """Read-only detail page for one published vehicle (CH-16). No reviewer comments, confidences, or flags."""
    vehicle = publication.public_vehicle(conn, vehicle_id)
    if vehicle is None:
        return HTMLResponse("This vehicle is not listed (it may have been removed).", status_code=404)
    return templates.TemplateResponse(request, "vehicle.html", {"v": vehicle})


@router.get("/public/photos/{image_id}")
def public_photo(image_id: str, conn=Depends(get_conn)):
    """A redacted photo, only if it belongs to a vehicle customers can see. The ID must be a UUID: no path tricks."""
    path = redacted_dir() / f"{image_id}.jpg"
    if not UUID_RE.match(image_id) or not publication.photo_is_public(conn, image_id) or not path.exists():
        return HTMLResponse("Not found", status_code=404)
    return FileResponse(path, media_type="image/jpeg")


# --- P3 review console ---

@router.get("/console/login", response_class=HTMLResponse)
def login_form(request: Request, error: str = ""):
    return templates.TemplateResponse(request, "login.html", {"error": error})


@router.post("/console/login")
def login(token: str = Form(...)):
    who = auth.role_for_token(token)
    if who is None or who[0] != "reviewer":
        return RedirectResponse("/console/login?error=Unknown+reviewer+token", status_code=303)
    resp = RedirectResponse("/console", status_code=303)
    resp.set_cookie(COOKIE, token, httponly=True, samesite="strict")
    return resp


@router.post("/console/logout")
def logout():
    resp = RedirectResponse("/console/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


@router.get("/console", response_class=HTMLResponse)
def console_queue(request: Request, message: str = "", conn=Depends(get_conn)):
    try:
        who = console_reviewer(request)
    except LoginRequired:
        return RedirectResponse("/console/login", status_code=303)
    return templates.TemplateResponse(request, "queue.html",
                                      {"items": review.queue(conn), "who": who, "message": message})


@router.get("/console/proposals/{proposal_id}", response_class=HTMLResponse)
def console_item(request: Request, proposal_id: str, error: str = "", conn=Depends(get_conn)):
    try:
        who = console_reviewer(request)
    except LoginRequired:
        return RedirectResponse("/console/login", status_code=303)
    item = review.detail(conn, proposal_id)
    ai = item["ai_fields"] or {}
    prefill = review.ai_vehicle(ai) or {}
    return templates.TemplateResponse(request, "item.html", {
        "item": item, "who": who, "error": error, "allowed": sorted(review.ALLOWED[item["classification"]]),
        "ai": ai, "prefill": prefill, "colors": sorted(COLORS), "conditions": sorted(CONDITIONS),
        "action_id": str(uuid.uuid4()),  # one per page load, so a double submit is applied once
    })


@router.post("/console/proposals/{proposal_id}")
def console_act(request: Request, proposal_id: str, action: str = Form(...), action_id: str = Form(...),
                expected_version: int = Form(...), reason_code: str = Form(""), comment: str = Form(""),
                make: str = Form(""), model: str = Form(""), year_from: str = Form(""), year_to: str = Form(""),
                color: str = Form(""), condition: str = Form(""), conn=Depends(get_conn)):
    try:
        who = console_reviewer(request)
    except LoginRequired:
        return RedirectResponse("/console/login", status_code=303)
    fields = {"make": make, "model": model, "year_from": year_from, "year_to": year_to, "color": color,
              "condition": condition}
    changes = [{"field": f, "new_value": v.strip()} for f, v in fields.items() if action == "CORRECT" and v.strip()]
    try:
        review.act(conn, proposal_id, {"action_id": action_id, "expected_version": expected_version,
                                       "action": action, "changes": changes, "reason_code": reason_code,
                                       "comment": comment or None}, who)
    except ApiError as e:
        return RedirectResponse(f"/console/proposals/{proposal_id}?error={quote(e.body['message'])}",
                                status_code=303)
    return RedirectResponse(f"/console?message={quote(f'{action} recorded for stall')}", status_code=303)


@router.get("/console/images/{image_id}")
def console_image(request: Request, image_id: str):
    """Redacted images only, and only for a signed-in reviewer. The ID must be a UUID, so no path tricks."""
    try:
        console_reviewer(request)
    except LoginRequired:
        return HTMLResponse("Sign in first", status_code=401)
    path = redacted_dir() / f"{image_id}.jpg"
    if not UUID_RE.match(image_id) or not path.exists():
        return HTMLResponse("Not found", status_code=404)
    return FileResponse(path, media_type="image/jpeg")
