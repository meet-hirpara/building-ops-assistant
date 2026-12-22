"""Loads the starter-kit files once and answers simple lookups.

Readings are only 2,688 rows, so they live in memory as one sorted list per
(building, metric). Nothing here talks to the model.
"""
import csv
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

METRICS = {
    "energy_kwh": "kWh",
    "water_kl": "kl",
    "chw_supply_temp_c": "°C",
    "pm25_ugm3": "µg/m³",
}

# Words a small model (or an operator) may use for a metric.
METRIC_ALIASES = {
    "energy_kwh": ["energy", "electricity", "power", "kwh", "energy use"],
    "water_kl": ["water", "water flow", "water use", "kl", "water_kl"],
    "chw_supply_temp_c": ["chilled water", "chilled-water", "chw", "chiller", "chw temp",
                          "chilled water temperature", "supply temperature", "temperature"],
    "pm25_ugm3": ["pm2.5", "pm25", "pm 2.5", "air", "air quality", "indoor air", "iaq", "particulates"],
}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


class DataError(ValueError):
    """A problem with the user's or model's request that the model should see."""


@dataclass
class Reading:
    ts: datetime
    value: float


class Store:
    def __init__(self, data_dir: Path):
        self.buildings = json.loads((data_dir / "buildings.json").read_text(encoding="utf-8"))
        self.by_id = {b["building_id"]: b for b in self.buildings}

        self.readings: dict[tuple[str, str], list[Reading]] = {}
        with open(data_dir / "readings.csv", newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                key = (row["building_id"], row["metric"])
                self.readings.setdefault(key, []).append(
                    Reading(datetime.fromisoformat(row["timestamp"]), float(row["value"])))
        for series in self.readings.values():
            series.sort(key=lambda r: r.ts)

        all_ts = [r.ts for s in self.readings.values() for r in s]
        self.first_date: date = min(all_ts).date()
        self.last_date: date = max(all_ts).date()

        self.sops = []
        for path in sorted((data_dir / "sops").glob("*.md")):
            text = path.read_text(encoding="utf-8").strip().replace("**", "")   # bold marks only add noise
            first = text.splitlines()[0].lstrip("# ").strip()          # "SOP-H02: High chilled-water ..."
            sop_id, _, title = first.partition(":")
            self.sops.append({"sop_id": sop_id.strip(), "title": title.strip(), "text": text})

    # ---------- lookups ----------

    def coverage(self) -> str:
        return f"{self.first_date.isoformat()} to {self.last_date.isoformat()}"

    def resolve_buildings(self, text: str | None) -> list[dict]:
        """Turn 'Tower 2', 'GIFT-T2', 't2', 'data centre', 'offices' or 'all' into buildings.

        Raises DataError if nothing matches, so the model is told the building does not exist.
        """
        if text is None or not str(text).strip():
            raise DataError("A building is required. Use a building id such as GIFT-T1, a name, or 'all'.")
        parts = [p for p in re.split(r",|;|\band\b|&", str(text)) if p.strip()]
        if len(parts) > 1:                                      # "GIFT-T1, GIFT-T2"
            seen = {}
            for p in parts:
                for b in self.resolve_buildings(p):
                    seen[b["building_id"]] = b
            return list(seen.values())
        q = _norm(str(text))
        if q in {"all", "allbuildings", "every", "everybuilding", "any", "anybuilding"}:
            return list(self.buildings)
        if q in {"office", "offices", "officetower", "officetowers", "towers", "commercialoffice"}:
            return [b for b in self.buildings if b["type"] == "commercial office"]

        matches = []
        for b in self.buildings:
            bid = _norm(b["building_id"])                       # "GIFT-T1" -> "giftt1"
            keys = {bid, bid.removeprefix("gift"), _norm(b["name"]), _norm(b["type"])}
            if b["type"] == "data centre":
                keys |= {"datacenter", "datacentre", "dc", "datacenter1"}
            if b["type"] == "residential":
                keys |= {"residences", "riverfront", "residence"}
            if q in keys:
                matches.append(b)
        if not matches:                 # "GIFT-T1 Tower 1", "Tower 1 (GIFT-T1)": look for an id or name inside
            for b in self.buildings:
                pattern = re.escape(b["building_id"]).replace(r"\-", r"[-\s]?")
                if re.search(rf"\b{pattern}\b", str(text), re.I) or \
                        re.search(rf"\b{re.escape(b['name'])}\b", str(text), re.I):
                    matches.append(b)
        if not matches:
            known = ", ".join(f"{b['building_id']} ({b['name']})" for b in self.buildings)
            raise DataError(f"Unknown building '{text}'. It is not in the system. Known buildings: {known}.")
        return matches

    def resolve_metric(self, text: str | None) -> str:
        if text is None or not str(text).strip():
            raise DataError(f"A metric is required: one of {', '.join(METRICS)}.")
        q = str(text).strip().lower()
        if q in METRICS:
            return q
        for metric, aliases in METRIC_ALIASES.items():
            if q in aliases or q.replace("_", " ") in aliases:
                return metric
        raise DataError(f"Unknown metric '{text}'. Use one of: {', '.join(METRICS)}.")

    def resolve_range(self, start: str | None, end: str | None, day: str | None = None) -> tuple[date, date]:
        """No dates means the whole week; a start date alone means that one day.

        Errors if the range has no data at all; a range that only partly overlaps is clipped.
        """
        if day:
            start = end = day
        if start and not end:
            end = start
        d1 = parse_date(start) if start else self.first_date
        d2 = parse_date(end) if end else self.last_date
        if d2 < d1:
            d1, d2 = d2, d1
        if d2 < self.first_date or d1 > self.last_date:
            raise DataError(f"No readings exist for {_fmt_range(d1, d2)}. "
                            f"The data only covers {self.coverage()} (IST).")
        return max(d1, self.first_date), min(d2, self.last_date)

    def series(self, building_id: str, metric: str, d1: date, d2: date) -> list[Reading]:
        return [r for r in self.readings.get((building_id, metric), []) if d1 <= r.ts.date() <= d2]


def parse_date(text: str) -> date:
    """Accepts 2026-12-09, 2026-12-09T10:00, '9 December', 'Dec 9 2026', '09/12/2026' (day first)."""
    s = str(text).strip().lower()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return _mk_date(int(m[1]), int(m[2]), int(m[3]), text)
    m = re.match(r"^(\d{1,2})[/.](\d{1,2})[/.](\d{4})$", s)
    if m:
        return _mk_date(int(m[3]), int(m[2]), int(m[1]), text)
    m = re.match(r"^(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]+),?\s*(\d{4})?$", s)       # 9 December 2026
    if m and m[2][:3] in MONTHS:
        return _mk_date(int(m[3] or 2026), MONTHS[m[2][:3]], int(m[1]), text)
    m = re.match(r"^([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})?$", s)                # December 9, 2026
    if m and m[1][:3] in MONTHS:
        return _mk_date(int(m[3] or 2026), MONTHS[m[1][:3]], int(m[2]), text)
    raise DataError(f"Could not read the date '{text}'. Use YYYY-MM-DD, for example 2026-12-09.")


def _mk_date(y: int, m: int, d: int, original: str) -> date:
    try:
        return date(y, m, d)
    except ValueError:
        raise DataError(f"'{original}' is not a valid date. Use YYYY-MM-DD.") from None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _fmt_range(d1: date, d2: date) -> str:
    return d1.isoformat() if d1 == d2 else f"{d1.isoformat()} to {d2.isoformat()}"


def fmt_ts(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d %H:%M")
