"""P1 portal and P3 console pages: same rules as the API (whitelist, login, blind items, version check)."""
import re

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app, get_conn
from tests.test_review import REVIEWER, act, queue, survey


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGING_DIR", str(tmp_path / "staging"))
    monkeypatch.setenv("REDACTED_DIR", str(tmp_path / "redacted"))
    monkeypatch.setenv("DEVICE_KEYS", "GS-01:dev-key")
    monkeypatch.setenv("ROLE_TOKENS", "reviewer:r1:rev-token,administrator:admin1:admin-token")
    conn = connect(":memory:")
    app.dependency_overrides[get_conn] = lambda: conn
    c = TestClient(app)
    survey(c, "survey-1", {"A-01": "V01", "A-02": "J02"}, "11-01")
    yield c
    app.dependency_overrides.clear()


def signed_in(client, token="rev-token"):
    client.post("/console/login", data={"token": token}, follow_redirects=False)
    return client


def test_portal_shows_only_reviewed_vehicles_and_no_internal_fields(client):
    assert "No vehicles match" in client.get("/").text
    act(client, queue(client)["A-01"], "APPROVE")
    page = client.get("/?make=honda").text
    assert "Civic" in page and "Row A, Stall 01" in page and "2026-11-01" in page and "Year (estimated)" in page
    for internal in ("confidence", "reviewer", "pending", "human-approved", "0.95"):
        assert internal not in page.lower()


def test_console_requires_a_reviewer_token(client):
    assert client.get("/console", follow_redirects=False).headers["location"] == "/console/login"
    r = client.post("/console/login", data={"token": "admin-token"}, follow_redirects=False)
    assert "error" in r.headers["location"]                      # administrators do not review
    signed_in(client)
    assert "Review queue" in client.get("/console").text


def test_approving_through_the_form(client):
    signed_in(client)
    item = queue(client)["A-01"]
    page = client.get(f"/console/proposals/{item['proposal_id']}").text
    assert "Honda" in page and "Approve" in page
    action_id = re.search(r'name="action_id" value="([^"]+)"', page).group(1)
    form = {"action": "APPROVE", "action_id": action_id, "expected_version": item["version"]}
    r = client.post(f"/console/proposals/{item['proposal_id']}", data=form, follow_redirects=False)
    assert r.headers["location"].startswith("/console?message=APPROVE")
    r = client.post(f"/console/proposals/{item['proposal_id']}", data=form, follow_redirects=False)
    assert "message=APPROVE" in r.headers["location"]            # double submit: same action_id, applied once
    assert len(client.get("/public/vehicles").json()["results"]) == 1


def test_reject_without_reason_shows_the_error(client):
    signed_in(client)
    item = queue(client)["A-01"]
    form = {"action": "REJECT", "action_id": "x-1", "expected_version": item["version"]}
    r = client.post(f"/console/proposals/{item['proposal_id']}", data=form, follow_redirects=True)
    assert "needs a reason" in r.text


def test_correct_through_the_form(client):
    signed_in(client)
    item = queue(client)["A-02"]                                 # recognition failed
    assert "Recognition failed" in client.get(f"/console/proposals/{item['proposal_id']}").text
    form = {"action": "CORRECT", "action_id": "x-2", "expected_version": item["version"], "make": "Chevrolet",
            "model": "Cavalier", "year_from": "1995", "year_to": "2002", "color": "blue",
            "condition": "PARTIALLY_STRIPPED"}
    client.post(f"/console/proposals/{item['proposal_id']}", data=form)
    assert client.get("/public/vehicles").json()["results"][0]["model"] == "Cavalier"


def test_blind_item_page_does_not_show_ai_values(client):
    survey(client, "survey-2", {"A-11": "V03"}, "11-15")         # A-11 is blind in survey-2
    signed_in(client)
    item = queue(client)["A-11"]
    page = client.get(f"/console/proposals/{item['proposal_id']}").text
    assert "Blind item" in page and "F-150" not in page and "Ford" not in page


def test_images_need_a_reviewer_and_a_uuid(client):
    item = queue(client)["A-01"]
    image_id = item["images"]["overhead"]
    assert client.get(f"/console/images/{image_id}").status_code == 401
    signed_in(client)
    r = client.get(f"/console/images/{image_id}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert client.get("/console/images/..%2F..%2Fapp.db").status_code == 404


def test_api_still_uses_header_tokens(client):
    assert client.get("/review/queue", headers=REVIEWER).status_code == 200


# --- CH-16: public detail page and photos ---

def _photo_ids(client):
    return [i["images"] for i in client.get("/review/queue", headers=REVIEWER).json()["items"]]


def test_published_vehicle_has_a_public_page_with_its_photo(client):
    item = queue(client)["A-01"]
    photo = "/public/photos/" + item["images"]["overhead"]
    assert client.get(photo).status_code == 404                 # not reviewed yet: the photo is private
    act(client, item, "APPROVE")
    (listing,) = client.get("/public/vehicles").json()["results"]
    assert listing["photos"] == [{"view": "Survey photo", "url": photo}]
    page = client.get(f"/vehicles/{listing['vehicle_id']}").text.split("</style>")[1]   # content, not CSS names
    assert "Civic" in page and photo in page and "Row A, Stall 01" in page and "Year (estimated)" in page
    for internal in ("confidence", "reviewer", "comment", "flag", "0.9"):
        assert internal not in page.lower()
    r = client.get(photo)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert f'href="/vehicles/{listing["vehicle_id"]}"' in client.get("/").text


def test_rejected_and_hidden_vehicles_lose_their_page_and_photo(client):
    q = queue(client)
    act(client, q["A-01"], "APPROVE")
    vid = client.get("/public/vehicles").json()["results"][0]["vehicle_id"]
    photo = "/public/photos/" + q["A-01"]["images"]["overhead"]
    survey(client, "survey-2", {"A-01": "E02"}, "11-15")       # the stall looks empty: the car is hidden
    assert client.get(f"/vehicles/{vid}").status_code == 404
    assert client.get(photo).status_code == 404
    act(client, q["A-02"], "REJECT", reason_code="NOT_A_VEHICLE")
    for refs in [q["A-02"]["images"]]:
        for image_id in refs.values():
            assert client.get(f"/public/photos/{image_id}").status_code == 404


@pytest.mark.parametrize("bad", ["..%2F..%2Fapp.db", "not-a-uuid", "00000000-0000-0000-0000-000000000000"])
def test_public_photo_route_refuses_anything_else(client, bad):
    assert client.get(f"/public/photos/{bad}").status_code == 404
    assert client.get(f"/vehicles/{bad}").status_code == 404
