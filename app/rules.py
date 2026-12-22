"""The four SOPs written as code.

A 3B model cannot reliably work out "4 or more consecutive after-hours hours above
45% of the weekday daytime average" from raw numbers, so the thresholds are applied
here, deterministically, and the model only explains the result.
"""
from datetime import date, timedelta

from .data import METRICS, Reading, Store, fmt_ts

PRIORITY_ORDER = {"P1": 1, "P2": 2, "P3": 3}


def consecutive_runs(series: list[Reading], keep) -> list[list[Reading]]:
    """Groups of back-to-back hourly readings for which keep(reading) is true."""
    runs, current = [], []
    for r in series:
        if keep(r) and current and r.ts - current[-1].ts == timedelta(hours=1):
            current.append(r)
        elif keep(r):
            if current:
                runs.append(current)
            current = [r]
        else:
            if current:
                runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def _wo(priority: str | None = None, team: str | None = None) -> dict:
    """What the SOP asks for. "raised": False makes plain to the model that nothing has been created yet."""
    if priority is None:
        return {"required": False}
    return {"required": True, "priority": priority, "team": team, "raised": False}


def _base(sop_id: str, b: dict, metric: str, run: list[Reading]) -> dict:
    peak = max(run, key=lambda r: r.value)
    return {
        "sop_id": sop_id,
        "building_id": b["building_id"],
        "building": b["name"],
        "metric": metric,
        "unit": METRICS[metric],
        "first_hour": fmt_ts(run[0].ts),
        "last_hour": fmt_ts(run[-1].ts),
        "hours": len(run),
        "peak": peak.value,
        "peak_time": fmt_ts(peak.ts),
    }


def _when(inc: dict) -> str:
    """'from 2026-12-12 14:00 to 2026-12-12 17:00 (4 hours), peaking at 11.2 °C at 2026-12-12 16:00'."""
    span = (f"at {inc['first_hour']}" if inc["hours"] == 1 else
            f"from {inc['first_hour']} to {inc['last_hour']} ({inc['hours']} hours)")
    return f"{span}, peaking at {inc['peak']} {inc['unit']} at {inc['peak_time']}"


def check_chiller(store: Store, b: dict, d1: date, d2: date) -> list[dict]:
    """SOP-H02. Normal 6.0-7.5 °C. 7.5-9.0: log, P3 if 3+ hours. Above 9.0: P1 data centre, else P2."""
    series = store.series(b["building_id"], "chw_supply_temp_c", d1, d2)
    incidents = []
    for run in consecutive_runs(series, lambda r: r.value > 7.5):
        inc = _base("SOP-H02", b, "chw_supply_temp_c", run)
        above_9 = sum(1 for r in run if r.value > 9.0)
        inc["hours_above_9c"] = above_9
        if above_9 and b["type"] == "data centre":
            inc["finding"] = f"Chilled-water supply was above 9.0 °C for {above_9} hour(s) {_when(inc)}. Critical at a data centre."
            inc["sop_work_order"] = _wo("P1", b["hvac_team"])
            inc["facility_manager_to_notify"] = b["facility_manager"]
            inc["actions"] = ["Notify the facility manager immediately.",
                              "Check the standby chiller and start it if the duty chiller has tripped."]
        elif above_9:
            inc["finding"] = f"Chilled-water supply was above 9.0 °C for {above_9} hour(s) {_when(inc)}."
            inc["sop_work_order"] = _wo("P2", b["hvac_team"])
        elif len(run) >= 3:
            inc["finding"] = f"Chilled-water supply was between 7.5 and 9.0 °C {_when(inc)}: 3 hours or more."
            inc["sop_work_order"] = _wo("P3", b["hvac_team"])
        else:
            inc["finding"] = (f"Chilled-water supply was between 7.5 and 9.0 °C {_when(inc)}. Log it and keep monitoring; "
                              "no work order is needed.")
            inc["sop_work_order"] = _wo()
        incidents.append(inc)
    return incidents


def check_air(store: Store, b: dict, d1: date, d2: date) -> list[dict]:
    """SOP-A03. 60-100 advisory. Above 100 for 2+ consecutive hours: P2. Above 150: also notify FM."""
    series = store.series(b["building_id"], "pm25_ugm3", d1, d2)
    incidents = []
    for run in consecutive_runs(series, lambda r: r.value > 60):
        inc = _base("SOP-A03", b, "pm25_ugm3", run)
        longest_above_100 = max((len(x) for x in consecutive_runs(run, lambda r: r.value > 100)), default=0)
        inc["consecutive_hours_above_100"] = longest_above_100
        if longest_above_100 >= 2:
            inc["finding"] = f"PM2.5 was above 100 µg/m³ for {longest_above_100} consecutive hours, {_when(inc)}."
            inc["sop_work_order"] = _wo("P2", b["hvac_team"])
            inc["actions"] = ["Inspect the AHU filters and fresh-air dampers."]
        else:
            inc["finding"] = (f"PM2.5 was in the 60 to 100 µg/m³ advisory band {_when(inc)}. Advisory only: mention it in "
                              "the daily report, no work order.")
            inc["sop_work_order"] = _wo()
        if inc["peak"] > 150:
            inc["facility_manager_to_notify"] = b["facility_manager"]
            inc.setdefault("actions", []).append("Tell residents or occupants to keep windows closed.")
        incidents.append(inc)
    return incidents


def check_water(store: Store, b: dict, d1: date, d2: date) -> list[dict]:
    """SOP-W01. Above 1.0 kl/h for 2+ consecutive hours between 00:00 and 06:00. Not residential."""
    if b["type"] == "residential":
        return []
    series = store.series(b["building_id"], "water_kl", d1, d2)
    incidents = []
    for run in consecutive_runs(series, lambda r: r.ts.hour < 6 and r.value > 1.0):
        if len(run) < 2:
            continue
        inc = _base("SOP-W01", b, "water_kl", run)
        inc["finding"] = f"Night water flow was above 1.0 kl/h {_when(inc)}: suspected leak."
        inc["sop_work_order"] = _wo("P1", b["plumbing_team"])
        inc["facility_manager_to_notify"] = b["facility_manager"]
        inc["actions"] = ["Facility manager to check the meter readings for each floor on site within 4 hours."]
        if inc["peak"] > 3.0:
            inc["actions"].append("Flow is above 3.0 kl/h: isolate the riser valves floor by floor until the leak is found.")
        incidents.append(inc)
    return incidents


def daytime_average(store: Store, b: dict) -> float:
    """Average energy for weekday hours 08:00-20:00 over all the data we have."""
    day = [r.value for r in store.series(b["building_id"], "energy_kwh", store.first_date, store.last_date)
           if r.ts.weekday() < 5 and 8 <= r.ts.hour < 20]
    return sum(day) / len(day) if day else 0.0


def check_after_hours(store: Store, b: dict, d1: date, d2: date) -> list[dict]:
    """SOP-E04. Offices only. 4+ consecutive hours 20:00-06:00 above 45% of weekday daytime average."""
    if b["type"] != "commercial office":
        return []
    daytime = daytime_average(store, b)
    threshold = 0.45 * daytime
    series = store.series(b["building_id"], "energy_kwh", d1, d2)
    incidents = []
    after_hours = lambda r: r.ts.hour >= 20 or r.ts.hour < 6  # noqa: E731
    for run in consecutive_runs(series, lambda r: after_hours(r) and r.value > threshold):
        if len(run) < 4:
            continue
        inc = _base("SOP-E04", b, "energy_kwh", run)
        avg = sum(r.value for r in run) / len(run)
        inc["average_kwh"] = round(avg, 1)
        inc["weekday_daytime_average_kwh"] = round(daytime, 1)
        inc["threshold_kwh"] = round(threshold, 1)
        inc["percent_of_daytime"] = round(100 * avg / daytime, 1)
        inc["finding"] = (f"After-hours energy was above 45% of the weekday daytime average ({inc['threshold_kwh']} kWh) "
                          f"{_when(inc)}. It averaged {inc['average_kwh']} kWh per hour, {inc['percent_of_daytime']}% "
                          f"of the weekday daytime average of {inc['weekday_daytime_average_kwh']} kWh: equipment "
                          f"likely left running.")
        inc["sop_work_order"] = _wo("P3", b["hvac_team"])
        inc["actions"] = ["Check the BMS schedules and equipment left running."]
        incidents.append(inc)
    return incidents


RULES = {
    "chw_supply_temp_c": ("SOP-H02", check_chiller),
    "pm25_ugm3": ("SOP-A03", check_air),
    "water_kl": ("SOP-W01", check_water),
    "energy_kwh": ("SOP-E04", check_after_hours),
}
SOP_METRIC = {sop: metric for metric, (sop, _) in RULES.items()}


def severity_key(inc: dict) -> tuple:
    wo = inc["sop_work_order"]
    return (PRIORITY_ORDER.get(wo.get("priority"), 9) if wo["required"] else 9, -inc["peak"])
