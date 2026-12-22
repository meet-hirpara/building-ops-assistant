"""The tools the model can call, their JSON schemas, and a forgiving executor.

Every tool returns a small dict. Errors are returned (not raised) so the model can
read them and try again: that is how wrong arguments and unknown buildings are handled.
"""
import inspect
import json
import re
from dataclasses import dataclass, field

from . import config
from .data import METRIC_ALIASES, METRICS, DataError, Store
from .rules import PRIORITY_ORDER, RULES, SOP_METRIC, severity_key
from .storage import Storage


@dataclass
class ToolContext:
    store: Store
    storage: Storage
    session_id: str = ""
    work_order_requested: bool = False     # set by the agent from the user's latest message
    created: list = field(default_factory=list)


# ---------------------------------------------------------------- tools

def get_building(ctx: ToolContext, building: str) -> dict:
    """Building details: type, size, facility manager, HVAC and plumbing teams."""
    found = ctx.store.resolve_buildings(building)
    return {"buildings": found}


def query_readings(ctx: ToolContext, building: str, metric: str, date: str | None = None,
                   start_date: str | None = None, end_date: str | None = None) -> dict:
    """Totals, averages, minimum and maximum for one metric. Never returns the raw rows."""
    store = ctx.store
    buildings = store.resolve_buildings(building)
    m = store.resolve_metric(metric)
    d1, d2 = store.resolve_range(start_date, end_date, date)
    summed = m in ("energy_kwh", "water_kl")      # a total of temperatures would be meaningless

    def summarise(b, with_daily):
        rows = store.series(b["building_id"], m, d1, d2)
        if not rows:
            return {"building_id": b["building_id"], "error": "No readings for this range."}
        vals = [r.value for r in rows]
        lo = min(rows, key=lambda r: r.value)
        hi = max(rows, key=lambda r: r.value)
        out = {"building_id": b["building_id"], "building": b["name"], "hours": len(rows)}
        if summed:
            out["total"] = round(sum(vals), 2)
        out["average"] = round(sum(vals) / len(vals), 2)
        out["min"] = {"value": lo.value, "time": lo.ts.strftime("%Y-%m-%d %H:%M")}
        out["max"] = {"value": hi.value, "time": hi.ts.strftime("%Y-%m-%d %H:%M")}
        if with_daily and d1 != d2:
            daily = []
            for day in sorted({r.ts.date() for r in rows}):
                dv = [r.value for r in rows if r.ts.date() == day]
                entry = {"date": day.isoformat(), "max": max(dv)}
                entry["total" if summed else "average"] = round(sum(dv) if summed else sum(dv) / len(dv), 2)
                daily.append(entry)
            out["daily"] = daily
        return out

    unit = f"{METRICS[m]} per hour (hourly readings); total in {METRICS[m]}" if summed else METRICS[m]
    result = {"metric": m, "unit": unit,
              "range": d1.isoformat() if d1 == d2 else f"{d1.isoformat()} to {d2.isoformat()}"}
    if len(buildings) == 1:
        result.update(summarise(buildings[0], with_daily=True))
    else:
        result["buildings"] = [summarise(b, with_daily=False) for b in buildings]
    return result


def detect_issues(ctx: ToolContext, building: str = "all", metric: str = "all",
                  start_date: str | None = None, end_date: str | None = None) -> dict:
    """Applies the SOP thresholds to the readings and lists every breach found."""
    store = ctx.store
    buildings = store.resolve_buildings(building)
    metrics = list(RULES) if str(metric).strip().lower() in ("all", "any", "") else [store.resolve_metric(metric)]
    d1, d2 = store.resolve_range(start_date, end_date)

    incidents, clear, not_applicable = [], [], []
    for b in buildings:
        for m in metrics:
            sop_id, check = RULES[m]
            found = check(store, b, d1, d2)
            if found:
                incidents.extend(_collapse(found))
                continue
            if sop_id == "SOP-W01" and b["type"] == "residential":
                not_applicable.append(f"{sop_id} night-flow rule does not apply to residential {b['building_id']}.")
            elif sop_id == "SOP-E04" and b["type"] != "commercial office":
                not_applicable.append(f"{sop_id} applies to office buildings only, not {b['building_id']}.")
            else:
                rows = store.series(b["building_id"], m, d1, d2)
                hi = max(rows, key=lambda r: r.value)
                clear.append({"building_id": b["building_id"], "sop_id": sop_id, "metric": m,
                              "status": "within SOP limits",
                              "max": hi.value, "max_time": hi.ts.strftime("%Y-%m-%d %H:%M")})
    incidents.sort(key=severity_key)
    short = len(incidents) > 3      # keep the result small enough for a small model's context
    if short:
        incidents = [_brief(i) for i in incidents]
    out = {"range": f"{d1.isoformat()} to {d2.isoformat()}", "incidents_found": len(incidents),
           "incidents": incidents}
    if short:
        out["hint"] = "Short form. Call detect_issues for one building and metric to get full details."
    if clear:
        out["no_issue"] = clear
    if not_applicable:
        out["not_applicable"] = not_applicable
    return out


def _brief(i: dict) -> dict:
    wo = i["sop_work_order"]
    keep = ("sop_id", "building_id", "first_hour", "last_hour", "hours", "peak", "unit", "occurrences")
    out = {k: i[k] for k in keep if k in i}
    out["sop_work_order"] = f"{wo['priority']} to {wo['team']} (not raised)" if wo["required"] else "not required"
    return out


def _collapse(found: list[dict]) -> list[dict]:
    """The same rule firing many times (e.g. every night) is shown once, worst first, with a count."""
    if len(found) <= 3:
        return found
    worst = dict(sorted(found, key=severity_key)[0])
    worst["occurrences"] = len(found)
    worst["dates"] = sorted({i["first_hour"][:10] for i in found})
    return [worst]


def search_sops(ctx: ToolContext, query: str) -> dict:
    """Finds the standard operating procedure(s) relevant to the query and returns their full text."""
    q = str(query).lower()
    words = set(re.findall(r"[a-z0-9.]+", q)) - _STOP
    scored = []
    for sop in ctx.store.sops:
        if sop["sop_id"].lower() in q or sop["sop_id"].lower().removeprefix("sop-") in words:
            scored.append((100, sop))
            continue
        title = set(re.findall(r"[a-z0-9.]+", sop["title"].lower()))
        body = re.findall(r"[a-z0-9.]+", sop["text"].lower())
        score = sum(3 for w in words if w in title) + sum(1 for w in body if w in words)
        metric = SOP_METRIC[sop["sop_id"]]
        if any(re.search(rf"\b{re.escape(a)}\b", q) for a in METRIC_ALIASES[metric] + [metric]):
            score += 4
        scored.append((score, sop))
    scored.sort(key=lambda x: -x[0])
    best = scored[0][0]
    if best == 0:
        return {"results": [], "note": "No SOP matches. Available SOPs: " +
                ", ".join(f"{s['sop_id']} ({s['title']})" for s in ctx.store.sops)}
    keep = [s for score, s in scored if score >= 0.6 * best][:2]
    return {"results": [{"sop_id": s["sop_id"], "title": s["title"], "text": s["text"]} for s in keep]}


_STOP = {"the", "and", "for", "what", "does", "our", "say", "should", "about", "with", "sop", "sops",
         "procedure", "standard", "operating", "do", "we", "is", "a", "of", "to", "in", "on", "it", "at"}


def create_work_order(ctx: ToolContext, building: str, sop_id: str, priority: str | None = None,
                      note: str | None = None) -> dict:
    """Raises a work order. The team, priority and evidence come from the SOP and the readings."""
    if not ctx.work_order_requested:
        return {"error": "Not created. The operator has not asked for a work order in this message. "
                         "Report what you found and ask whether they want a work order raised."}
    store = ctx.store
    found = store.resolve_buildings(building)
    if len(found) != 1:
        raise DataError(f"'{building}' matches {len(found)} buildings. Give exactly one building id.")
    b = found[0]
    sop = _resolve_sop(store, sop_id)
    metric = SOP_METRIC[sop["sop_id"]]
    team = b["plumbing_team"] if sop["sop_id"] == "SOP-W01" else b["hvac_team"]

    _, check = RULES[metric]
    needing = [i for i in check(store, b, store.first_date, store.last_date) if i["sop_work_order"]["required"]]
    evidence = sorted(needing, key=severity_key)[0] if needing else None

    warnings = []
    if evidence:
        sop_priority = evidence["sop_work_order"]["priority"]
        if priority and str(priority).upper() != sop_priority:
            warnings.append(f"Priority set to {sop_priority} as the SOP requires (model asked for {priority}).")
        priority = sop_priority
    else:
        priority = str(priority or "").upper()
        if priority not in PRIORITY_ORDER:
            raise DataError("No reading breaches this SOP for this building, so the SOP gives no priority. "
                            "Pass priority as P1, P2 or P3 if the operator still wants a work order.")
        warnings.append("No reading in the data breaches this SOP for this building.")

    existing = ctx.storage.find_open_work_order(b["building_id"], sop["sop_id"],
                                                evidence["first_hour"] if evidence else None)
    if existing:
        return {"status": "already_exists", "work_order": _public(existing),
                "note": "An open work order already covers this incident, so no duplicate was raised."}

    wo = ctx.storage.create_work_order({
        "session_id": ctx.session_id,
        "building_id": b["building_id"],
        "building": b["name"],
        "sop_id": sop["sop_id"],
        "priority": priority,
        "team": team,
        "title": f"{sop['title']} at {b['name']}",
        "description": _describe(evidence, note),
        "notify": evidence.get("facility_manager_to_notify") if evidence else None,
        "incident_start": evidence["first_hour"] if evidence else None,
        "evidence": evidence,
    })
    ctx.created.append(wo["id"])
    out = {"status": "created", "work_order": _public(wo)}
    if wo.get("notify"):
        out["notification"] = (f"None sent: this assistant cannot notify people. "
                               f"Please contact {wo['notify']} directly.")
    if warnings:
        out["warnings"] = warnings
    return out


def _public(wo: dict) -> dict:
    return {k: wo[k] for k in
            ("id", "priority", "team", "building_id", "sop_id", "title", "description", "notify", "created_at")}


def _resolve_sop(store: Store, sop_id: str) -> dict:
    s = re.sub(r"[^a-z0-9]", "", str(sop_id).lower()).removeprefix("sop")
    for sop in store.sops:
        if sop["sop_id"].lower().replace("-", "").removeprefix("sop") == s:
            return sop
    known = ", ".join(f"{x['sop_id']} ({x['title']})" for x in store.sops)
    raise DataError(f"Unknown SOP '{sop_id}'. Known SOPs: {known}.")


def _describe(e: dict | None, note: str | None) -> str:
    """Work-order text built from the incident, so it holds exactly what the SOP asks for."""
    parts = []
    if e:
        parts.append(e["finding"])
        if "hours_above_9c" in e:
            parts.append(f"Hours above 9.0 °C: {e['hours_above_9c']}.")
        parts.extend(e.get("actions", []))
        if e.get("facility_manager_to_notify"):
            parts.append(f"Facility manager to notify: {e['facility_manager_to_notify']}.")
    if note:
        parts.append(f"Operator note: {note}")
    return " ".join(parts)


def list_work_orders(ctx: ToolContext) -> dict:
    """Work orders stored so far (read-only)."""
    wos = ctx.storage.list_work_orders()
    return {"count": len(wos), "note": "Read-only. This assistant cannot delete or change work orders.",
            "work_orders": [
        {k: w[k] for k in ("id", "priority", "team", "building_id", "sop_id", "title", "status", "created_at")}
        for w in wos]}


# ---------------------------------------------------------------- schemas for the model

_B = {"type": "string", "description": "Building id (GIFT-T1, GIFT-T2, GIFT-R1, GIFT-D1), name, or 'all'"}
_M = {"type": "string", "enum": list(METRICS), "description": "energy_kwh, water_kl, chw_supply_temp_c (chilled water) or pm25_ugm3 (indoor air)"}
_D = {"type": "string", "description": "Date as YYYY-MM-DD"}


def _schema(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": required}}}


TOOL_SCHEMAS = [
    _schema("get_building", "Look up a building: type, floors, facility manager, HVAC and plumbing teams.",
            {"building": _B}, ["building"]),
    _schema("query_readings", "Total, average, min and max of one sensor metric for a building and date range. "
            "Use for 'how much' or 'what was the reading' questions.",
            {"building": _B, "metric": _M, "start_date": _D, "end_date": _D}, ["building", "metric"]),
    _schema("detect_issues", "Check readings against the SOP thresholds and list problems found, with the SOP "
            "priority and team. Use for 'was anything wrong', 'worst', 'left running' questions.",
            {"building": _B, "metric": {**_M, "enum": list(METRICS) + ["all"]}, "start_date": _D, "end_date": _D},
            []),
    _schema("search_sops", "Search the standard operating procedures and return their text.",
            {"query": {"type": "string", "description": "What the procedure is about, e.g. 'chilled water temperature'"}},
            ["query"]),
    _schema("create_work_order", "Raise a work order. Only when the operator explicitly asks for one.",
            {"building": _B, "sop_id": {"type": "string", "description": "SOP-W01, SOP-H02, SOP-A03 or SOP-E04"},
             "note": {"type": "string", "description": "Optional short note"}}, ["building", "sop_id"]),
    _schema("list_work_orders", "List the work orders already raised.", {}, []),
]

TOOLS = {f.__name__: f for f in (get_building, query_readings, detect_issues, search_sops,
                                 create_work_order, list_work_orders)}

# Names small models often use instead of ours.
ARG_ALIASES = {
    "building_id": "building", "building_name": "building", "site": "building", "buildings": "building",
    "metric_name": "metric", "sensor": "metric", "measure": "metric", "type": "metric",
    "start": "start_date", "from": "start_date", "from_date": "start_date", "since": "start_date",
    "end": "end_date", "to": "end_date", "to_date": "end_date", "until": "end_date",
    "day": "date", "on": "date", "on_date": "date",
    "q": "query", "text": "query", "keywords": "query", "topic": "query",
    "sop": "sop_id", "sop_name": "sop_id", "procedure": "sop_id",
    "notes": "note", "description": "note", "details": "note", "summary": "note",
}


def execute(name: str, args, ctx: ToolContext) -> dict:
    """Runs one tool call and always returns a dict (an error dict on any failure)."""
    if name not in TOOLS:
        return {"error": f"Unknown tool '{name}'. Available tools: {', '.join(TOOLS)}."}
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            return {"error": f"Arguments for {name} were not valid JSON: {args[:200]}"}
    if not isinstance(args, dict):
        return {"error": f"Arguments for {name} must be a JSON object."}

    func = TOOLS[name]
    params = {p.name: p for p in inspect.signature(func).parameters.values() if p.name != "ctx"}
    clean, ignored = {}, []
    for key, value in args.items():
        k = ARG_ALIASES.get(str(key).lower(), str(key).lower())
        if k == "date" and "date" not in params:
            k = "start_date"
        if k not in params:
            ignored.append(key)
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        clean[k] = value if isinstance(value, str) else (", ".join(map(str, value)) if isinstance(value, list) else str(value))
    missing = [p for p, spec in params.items() if spec.default is inspect.Parameter.empty and p not in clean]
    if missing:
        return {"error": f"Missing required argument(s) for {name}: {', '.join(missing)}.",
                "expected_arguments": list(params)}
    try:
        result = func(ctx, **clean)
    except DataError as e:
        result = {"error": str(e)}
    except Exception as e:  # a bug in a tool must not crash the chat
        result = {"error": f"{name} failed: {type(e).__name__}: {e}"}
    if ignored:
        result["ignored_arguments"] = ignored
    return result


def to_message_content(result: dict) -> str:
    """JSON for the model, cut down if a result is unexpectedly large."""
    text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    if len(text) > config.TOOL_RESULT_MAX_CHARS:
        text = text[: config.TOOL_RESULT_MAX_CHARS] + '..."(truncated: ask for a narrower building, metric or date range)"'
    return text
