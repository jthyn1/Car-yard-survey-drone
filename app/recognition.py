"""A5 Recognition Service: the IF-04 contract, model adapters, abstention (PR-07), and retries (EX-07).

The model is reached through an adapter chosen by configuration (CH-09):
  MODEL_MODE=live     call an OpenAI-compatible endpoint (MODEL_BASE_URL, MODEL_NAME, MODEL_API_KEY)
  MODEL_MODE=record   call it and save every response under RECORDINGS_DIR
  MODEL_MODE=replay   answer from RECORDINGS_DIR only; no network (the default, used by tests and the demo)
"""
import base64
import hashlib
import json
import os
import time
from pathlib import Path

import httpx

from app import audit
from app.frameprep import redacted_dir
from app.status import CANDIDATE_TRANSITIONS, CandidateStatus, check_transition

SCHEMA_VERSION = "1.0"
PROMPT_VERSION = "p2"  # p2: IF-04 sent as a JSON Schema (p1 got ~50% flat values)
ACTOR = "service:recognition"

OCCUPANCY = {"OCCUPIED", "EMPTY", "NOT_DETERMINABLE"}
CONDITIONS = {"MOSTLY_INTACT", "PARTIALLY_STRIPPED", "HEAVILY_STRIPPED"}
COLORS = {"black", "white", "silver", "gray", "red", "blue", "green", "brown", "beige", "gold", "yellow", "orange"}
COMPONENT = {"PRESENT", "ABSENT", "NOT_DETERMINABLE"}
VEHICLE_FIELDS = ("make", "model", "year_range", "color", "condition")
COMPONENT_FIELDS = ("engine_bay", "transmission_area")
NO_CONFIDENCE = {"UNKNOWN", "NOT_DETERMINABLE"}
# The one "no value" token each field may use (IF-04): states use NOT_DETERMINABLE, vehicle fields use UNKNOWN.
NO_VALUE = {"occupancy": "NOT_DETERMINABLE", "engine_bay": "NOT_DETERMINABLE", "transmission_area": "NOT_DETERMINABLE"}

# PR-07 abstention level: a field whose confidence is below this becomes UNKNOWN. None = no abstention.
# Decided by the author on 2026-12-04 from the recordings: the model's self-reported confidence was 0.95-1.00 for
# right and wrong answers alike, so no level separates them, and REVIEW_ALL sends every candidate to a person anyway.
ABSTAIN_LEVEL = None

MAX_ATTEMPTS = 3


class ContractBreach(Exception):
    """The response breaks an IF-04 rule. Retrying would not help (temperature 0), so the candidate errors."""


class ModelUnavailable(Exception):
    """Timeout, connection failure, HTTP error, or no recording. Retried with backoff."""


# --- IF-04 contract ---

def _field(resp, name, allowed=None, check=None):
    fv = resp.get(name)
    if not isinstance(fv, dict) or "value" not in fv:
        raise ContractBreach(f"{name}: missing")
    value, conf = fv["value"], fv.get("confidence")
    no_value = NO_VALUE.get(name, "UNKNOWN")
    if isinstance(value, str) and value in NO_CONFIDENCE and value != no_value:
        raise ContractBreach(f"{name}: {value} is not allowed here (use {no_value})")
    if value == no_value:
        if conf is not None:
            raise ContractBreach(f"{name}: {value} must carry no confidence")
        return {"value": value, "confidence": None}
    if allowed is not None and value not in allowed:
        raise ContractBreach(f"{name}: {value!r} is not an allowed value")
    if check is not None and not check(value):
        raise ContractBreach(f"{name}: {value!r} is malformed")
    if not isinstance(conf, (int, float)) or isinstance(conf, bool) or not 0 <= conf <= 1:
        raise ContractBreach(f"{name}: confidence must be a number in [0, 1]")
    return {"value": value, "confidence": float(conf)}


def _text(v):
    return isinstance(v, str) and v.strip() != ""


def _years(v):
    return (isinstance(v, dict) and set(v) == {"from", "to"} and all(isinstance(v[k], int) for k in v)
            and 1900 <= v["from"] <= v["to"] <= 2100)


def validate(resp, components_requested):
    """Return the IF-04 fields if every rule holds, else raise ContractBreach (EX-07)."""
    if not isinstance(resp, dict):
        raise ContractBreach("response is not a JSON object")
    fields = {"occupancy": _field(resp, "occupancy", OCCUPANCY)}
    occupied = fields["occupancy"]["value"] == "OCCUPIED"
    if not occupied:
        extra = [f for f in VEHICLE_FIELDS + COMPONENT_FIELDS if f in resp]
        if extra:
            raise ContractBreach(f"vehicle fields on a stall that is not OCCUPIED: {extra}")
        return fields
    fields["make"] = _field(resp, "make", check=_text)
    fields["model"] = _field(resp, "model", check=_text)
    fields["year_range"] = _field(resp, "year_range", check=_years)
    fields["color"] = _field(resp, "color", COLORS)
    fields["condition"] = _field(resp, "condition", CONDITIONS)
    for name in COMPONENT_FIELDS:  # PR-06: only judged when an engine_bay view exists
        if components_requested:
            fields[name] = _field(resp, name, COMPONENT)
        else:
            fields[name] = {"value": "NOT_DETERMINABLE", "confidence": None}
    return fields


def normalize(raw):
    """Make harmless spelling fixes before validation: enum case, color case, confidence on UNKNOWN dropped.
    Anything else wrong is left for validate() to reject."""
    if not isinstance(raw, dict):
        return raw
    out = {}
    for name, fv in raw.items():
        if isinstance(fv, dict) and isinstance(fv.get("value"), str):
            value = fv["value"].strip()
            if value.upper() in NO_CONFIDENCE | OCCUPANCY | CONDITIONS | COMPONENT:
                value = value.upper()
            elif name == "color":
                value = value.lower()
            fv = {**fv, "value": value}
            if value in NO_CONFIDENCE:
                fv["confidence"] = None
        out[name] = fv
    return out


def abstain(fields, level):
    """PR-07: below the abstention level a field becomes UNKNOWN (occupancy becomes NOT_DETERMINABLE)."""
    if level is None:
        return fields
    out = {}
    for name, fv in fields.items():
        if fv["confidence"] is not None and fv["confidence"] < level:
            fv = {"value": NO_VALUE.get(name, "UNKNOWN"), "confidence": None}
        out[name] = fv
    if out["occupancy"]["value"] != "OCCUPIED":
        out = {"occupancy": out["occupancy"]}
    return out


# --- adapters ---

PROMPT = """You are shown photos of ONE parking stall in a vehicle salvage yard, taken by a survey drone.
Faces and license plates may be blacked out; ignore black boxes.
Answer with ONE JSON object and nothing else.

First decide "occupancy": OCCUPIED (one vehicle in the stall), EMPTY, or NOT_DETERMINABLE.
If occupancy is not OCCUPIED, return only the "occupancy" field.
If OCCUPIED, also return:
- "make" and "model": e.g. "Honda" and "Civic"
- "year_range": {{"from": first model year, "to": last model year}} you think it could be
- "color": main body paint, one of: {colors}
- "condition", judged by which parts are still on the vehicle, not by dents or paint:
  MOSTLY_INTACT (body panels, glass, lights, wheels, bumpers present),
  PARTIALLY_STRIPPED (some obvious parts gone, most of the vehicle still there),
  HEAVILY_STRIPPED (most removable parts gone; a shell or close to it){components}

Every field is {{"value": ..., "confidence": number from 0 to 1}}.
If you cannot tell a field, use {{"value": "UNKNOWN", "confidence": null}}. Do not guess.
"""

COMPONENTS_PROMPT = """
- "engine_bay" and "transmission_area": PRESENT, ABSENT, or NOT_DETERMINABLE, from the open-hood photo"""


def build_prompt(components_requested):
    return PROMPT.format(colors=", ".join(sorted(COLORS)),
                         components=COMPONENTS_PROMPT if components_requested else "")


def build_schema(components_requested):
    """IF-04 as a JSON Schema, so the runtime constrains the shape of its output. Meaning is still checked by
    validate(): the schema cannot express rules like "no vehicle fields unless OCCUPIED"."""
    def fv(value_schema):
        return {"type": "object", "required": ["value", "confidence"],
                "properties": {"value": value_schema, "confidence": {"type": ["number", "null"]}}}

    def choice(values):
        return {"type": "string", "enum": sorted(values | {"UNKNOWN"})}

    props = {
        "occupancy": fv({"type": "string", "enum": sorted(OCCUPANCY)}),
        "make": fv({"type": "string"}),
        "model": fv({"type": "string"}),
        "year_range": fv({"anyOf": [{"type": "object", "required": ["from", "to"],
                                     "properties": {"from": {"type": "integer"}, "to": {"type": "integer"}}},
                                    {"type": "string", "enum": ["UNKNOWN"]}]}),
        "color": fv(choice(COLORS)),
        "condition": fv(choice(CONDITIONS)),
    }
    if components_requested:
        props.update({name: fv({"type": "string", "enum": sorted(COMPONENT)}) for name in COMPONENT_FIELDS})
    return {"type": "object", "required": ["occupancy"], "properties": props}


def request_key(model_version, images, components_requested):
    """Identifies one IF-04 request: same model, prompt, and image bytes give the same key."""
    h = hashlib.sha256(json.dumps({"model_version": model_version, "components": components_requested,
                                   "images": {v: hashlib.sha256(b).hexdigest() for v, b in sorted(images.items())}},
                                  sort_keys=True).encode())
    return h.hexdigest()


def recordings_dir(model_version):
    root = Path(os.environ.get("RECORDINGS_DIR", "fixtures/recordings"))
    return root / model_version.replace(":", "_").replace("/", "_")


def parse(raw):
    """Adapters return the runtime's raw outcome {content, finish_reason}; this turns it into a JSON object."""
    if raw.get("finish_reason") == "length":
        raise ContractBreach("TRUNCATED: the model ran out of tokens before finishing its answer")
    try:
        return json.loads(raw["content"])
    except ValueError as e:
        raise ContractBreach("response is not JSON") from e


class LiveAdapter:
    def __init__(self, base_url, model, api_key="", timeout=300.0):
        self.base_url, self.model, self.api_key, self.timeout = base_url.rstrip("/"), model, api_key, timeout
        self.model_version = f"{model}+{PROMPT_VERSION}"

    def recognize(self, images, components_requested):
        content = [{"type": "text", "text": build_prompt(components_requested)}]
        for view, data in sorted(images.items()):
            content.append({"type": "text", "text": f"View: {view}"})
            content.append({"type": "image_url",
                            "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(data).decode()}})
        body = {"model": self.model, "messages": [{"role": "user", "content": content}],
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "if04", "schema": build_schema(components_requested)}},
                "temperature": 0}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout)
            r.raise_for_status()
            choice = r.json()["choices"][0]
            return {"content": choice["message"].get("content") or "", "finish_reason": choice.get("finish_reason")}
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise ModelUnavailable(str(e)) from e


class RecordingAdapter:
    def __init__(self, live):
        self.live, self.model_version = live, live.model_version

    def recognize(self, images, components_requested):
        start = time.monotonic()
        raw = self.live.recognize(images, components_requested)
        folder = recordings_dir(self.model_version)
        folder.mkdir(parents=True, exist_ok=True)
        record = {"model_version": self.model_version, "views": sorted(images),
                  "components_requested": components_requested,
                  "inference_ms": round((time.monotonic() - start) * 1000), "response": raw}
        key = request_key(self.model_version, images, components_requested)
        (folder / f"{key}.json").write_text(json.dumps(record, indent=2, sort_keys=True))
        return raw


class ReplayAdapter:
    def __init__(self, model_version):
        self.model_version = model_version

    def recognize(self, images, components_requested):
        path = recordings_dir(self.model_version) / f"{request_key(self.model_version, images, components_requested)}.json"
        if not path.exists():
            raise ModelUnavailable(f"no recording for this request ({path.name})")
        return json.loads(path.read_text())["response"]


def adapter_from_env():
    model = os.environ.get("MODEL_NAME", "qwen3.5-4b-16k")  # qwen3.5:4b with num_ctx 16384 (D18)
    mode = os.environ.get("MODEL_MODE", "replay")
    if mode == "replay":
        return ReplayAdapter(f"{model}+{PROMPT_VERSION}")
    live = LiveAdapter(os.environ.get("MODEL_BASE_URL", "http://localhost:11434/v1"), model,
                       os.environ.get("MODEL_API_KEY", ""))
    return RecordingAdapter(live) if mode == "record" else live


# --- the service ---

def _set_status(conn, candidate_id, old, new, **cols):
    check_transition(CANDIDATE_TRANSITIONS, old, new)
    sets = ", ".join(f"{c} = ?" for c in cols)
    conn.execute(f"UPDATE candidate SET status = ?, {sets} WHERE candidate_id = ?",
                 (new, *cols.values(), candidate_id))


def recognize(conn, candidate_id, adapter):
    """Run IF-04 for one prepared candidate. Either all AI fields are written, or none (EX-07)."""
    cand = conn.execute("SELECT * FROM candidate WHERE candidate_id = ?", (candidate_id,)).fetchone()
    if cand["status"] != CandidateStatus.PREPARED:
        return
    crops = json.loads(cand["crop_refs"])
    images = {view: (redacted_dir() / f"{image_id}.jpg").read_bytes() for view, image_id in crops.items()}
    components = "engine_bay" in crops
    backoff_s = float(os.environ.get("RECOGNITION_BACKOFF_S", 2.0))
    fields, error, start = None, None, time.monotonic()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            raw = adapter.recognize(images, components)
            fields = abstain(validate(normalize(parse(raw)), components), ABSTAIN_LEVEL)
            error = None
            break
        except ContractBreach as e:
            error = f"CONTRACT_BREACH: {e}"
            break
        except ModelUnavailable as e:
            error = f"MODEL_UNAVAILABLE after {attempt} attempts: {e}"
            if attempt < MAX_ATTEMPTS:
                time.sleep(backoff_s * 2 ** (attempt - 1))
    ms = round((time.monotonic() - start) * 1000)
    with conn:
        if error is None:
            _set_status(conn, candidate_id, cand["status"], CandidateStatus.RECOGNIZED, ai_fields=json.dumps(fields),
                        model_version=adapter.model_version, inference_ms=ms)
            audit.append(conn, "candidate", candidate_id, "RECOGNIZE", f"{ACTOR}/{adapter.model_version}",
                         after={"ai_fields": fields, "model_version": adapter.model_version})
        else:
            _set_status(conn, candidate_id, cand["status"], CandidateStatus.RECOGNITION_ERROR,
                        model_version=adapter.model_version, recognition_error=error, inference_ms=ms)
            audit.append(conn, "candidate", candidate_id, "RECOGNITION_ERROR", f"{ACTOR}/{adapter.model_version}",
                         after={"error": error})
