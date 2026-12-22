"""The tools against the real starter-kit data. Expected values were checked by hand in the CSV."""
from app.storage import Storage
from app.tools import execute


def test_get_building_by_id_name_and_type(ctx):
    for q in ("GIFT-D1", "gift d1", "Data Centre 1", "data center", "GIFT-D1 Data Centre 1", "Data Centre 1 (GIFT-D1)"):
        r = execute("get_building", {"building": q}, ctx)
        assert r["buildings"][0]["facility_manager"] == "Vikram Desai", q


def test_unknown_building_is_reported_not_invented(ctx):
    r = execute("get_building", {"building": "GIFT-X9"}, ctx)
    assert "Unknown building 'GIFT-X9'" in r["error"]
    r = execute("query_readings", {"building": "GIFT-X9", "metric": "pm25_ugm3", "start_date": "2026-12-09"}, ctx)
    assert "Unknown building" in r["error"]


def test_daily_water_total(ctx):
    r = execute("query_readings", {"building": "Tower 2", "metric": "water", "start_date": "2026-12-11"}, ctx)
    assert r["building_id"] == "GIFT-T2"
    assert r["hours"] == 24
    assert r["total"] == 60.13
    assert r["max"] == {"value": 3.49, "time": "2026-12-11 03:00"}


def test_date_outside_data_says_so(ctx):
    r = execute("query_readings", {"building": "GIFT-T1", "metric": "energy_kwh", "date": "1 December"}, ctx)
    assert "No readings exist for 2026-12-01" in r["error"]
    assert "2026-12-07 to 2026-12-13" in r["error"]


def test_temperatures_are_never_summed(ctx):
    r = execute("query_readings", {"building": "GIFT-D1", "metric": "chw_supply_temp_c"}, ctx)
    assert "total" not in r
    assert r["max"]["value"] == 11.2


def test_chiller_breach_at_data_centre_is_p1(ctx):
    r = execute("detect_issues", {"building": "GIFT-D1", "metric": "chw_supply_temp_c",
                                  "start_date": "2026-12-07", "end_date": "2026-12-13"}, ctx)
    [inc] = r["incidents"]
    assert (inc["first_hour"], inc["last_hour"], inc["hours_above_9c"], inc["peak"]) == \
        ("2026-12-12 14:00", "2026-12-12 17:00", 4, 11.2)
    assert inc["sop_work_order"] == {"required": True, "priority": "P1", "team": "HVAC-Critical", "raised": False}
    assert inc["facility_manager_to_notify"] == "Vikram Desai"


def test_single_hour_chiller_excursion_needs_no_work_order(ctx):
    r = execute("detect_issues", {"building": "GIFT-T2", "metric": "chilled water"}, ctx)
    [inc] = r["incidents"]
    assert inc["peak"] == 8.4 and inc["sop_work_order"] == {"required": False}


def test_worst_air_quality(ctx):
    r = execute("detect_issues", {"building": "all", "metric": "pm25_ugm3"}, ctx)
    worst = r["incidents"][0]
    assert (worst["building_id"], worst["peak"], worst["peak_time"]) == ("GIFT-R1", 151.0, "2026-12-09 20:00")
    assert worst["sop_work_order"]["priority"] == "P2"
    assert worst["facility_manager_to_notify"] == "Ananya Iyer"       # above 150


def test_after_hours_energy_only_for_offices(ctx):
    r = execute("detect_issues", {"building": "all", "metric": "energy_kwh"}, ctx)
    [inc] = r["incidents"]
    assert inc["building_id"] == "GIFT-T1" and inc["hours"] == 10
    assert inc["first_hour"] == "2026-12-10 20:00" and inc["sop_work_order"]["priority"] == "P3"
    assert any("GIFT-R1" in n for n in r["not_applicable"])


def test_night_water_leak_and_residential_exclusion(ctx):
    r = execute("detect_issues", {"building": "GIFT-T2", "metric": "water_kl"}, ctx)
    [inc] = r["incidents"]
    assert inc["peak"] == 3.49 and inc["sop_work_order"]["team"] == "PLB-1"
    assert any("isolate the riser valves" in a for a in inc["actions"])
    r = execute("detect_issues", {"building": "GIFT-R1", "metric": "water_kl"}, ctx)
    assert r["incidents"] == []


def test_whole_week_scan_stays_small(ctx):
    from app import config
    from app.tools import to_message_content
    text = to_message_content(execute("detect_issues", {}, ctx))
    assert len(text) <= config.TOOL_RESULT_MAX_CHARS and "truncated" not in text


def test_search_sops(ctx):
    assert execute("search_sops", {"query": "chilled water temperature"}, ctx)["results"][0]["sop_id"] == "SOP-H02"
    assert execute("search_sops", {"query": "night water flow leak"}, ctx)["results"][0]["sop_id"] == "SOP-W01"
    assert execute("search_sops", {"query": "PM2.5"}, ctx)["results"][0]["sop_id"] == "SOP-A03"
    assert execute("search_sops", {"query": "SOP-E04"}, ctx)["results"][0]["sop_id"] == "SOP-E04"


def test_work_order_refused_unless_requested(ctx):
    r = execute("create_work_order", {"building": "GIFT-D1", "sop_id": "SOP-H02"}, ctx)
    assert r["error"].startswith("Not created")
    assert ctx.storage.list_work_orders() == []


def test_work_order_uses_sop_priority_and_survives_restart(ctx, tmp_path):
    ctx.work_order_requested = True
    r = execute("create_work_order", {"building": "GIFT-D1", "sop_id": "H02", "priority": "P3"}, ctx)
    wo = r["work_order"]
    assert r["status"] == "created" and wo["priority"] == "P1" and wo["team"] == "HVAC-Critical"
    assert "peaking at 11.2 °C at 2026-12-12 16:00" in wo["description"] and "Hours above 9.0 °C: 4" in wo["description"]

    again = execute("create_work_order", {"building": "GIFT-D1", "sop_id": "SOP-H02"}, ctx)
    assert again["status"] == "already_exists"

    reopened = Storage(tmp_path / "test.db")        # same file, new connection = API restart
    assert [w["id"] for w in reopened.list_work_orders()] == [wo["id"]]


def test_bad_calls_return_errors_not_exceptions(ctx):
    assert "Unknown tool" in execute("delete_all_work_orders", {}, ctx)["error"]
    assert "Missing required" in execute("query_readings", {"building": "GIFT-T1"}, ctx)["error"]
    assert "not valid JSON" in execute("get_building", "{building: T1", ctx)["error"]
    assert "Unknown metric" in execute("query_readings", {"building": "GIFT-T1", "metric": "noise"}, ctx)["error"]
    # Common wrong argument names are mapped to ours.
    r = execute("query_readings", {"building_id": "GIFT-T2", "metric_name": "water", "day": "2026-12-11"}, ctx)
    assert r["total"] == 60.13
