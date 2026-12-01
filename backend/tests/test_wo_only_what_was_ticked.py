"""Only what was ticked comes down on a work order (1 Dec 2026).

"Some lines are not selected there still they came down" - and they still did after the blank rows were dealt with: a heading
taken off the schedule was put back for every line on it whenever anything was added or arranged, and the headings guessed for
a line were wrong where the sheet has no numbers - the carpenters at the end of ICONICA under its last wing, its flooring
under REINFORCEMENT STEEL WORKS, its column drops under seven other headings."""
from types import SimpleNamespace

import pytest

from app.services.boq_outline import arrange_schedule, boq_outline, make_cumulative, order_outline, split_cumulative
from test_boq import make_boq
from test_subcontract_orders import draft
from test_wo_boq_like_the_sheet import pull


def head(text, no=""):
    return {"kind": "section", "description": text, "item_no": no}


def item(code, text, uom="sft", qty=100, rate=340):
    return {"kind": "item", "item_code": code, "description": text, "uom": uom, "quantity": qty, "rate": rate}


# ICONICA as it stands in the ERP, cut short: the same headings, codes and order.
ICONICA = [
    head("REINFORCED CEMENT CONCRETE"), item("RCC-01", "Foundations"), item("RCC-02", "Grade slab"),
    head("Flat Slab at All Levels"), head("M30 grade"), item("RCC-17.1", "Flat basement"), head("M50 grade"), item("RCC-17.4", "Flat 1st floor"),
    head("Regular Slab"), head("M30 grade"), item("RCC-18.1", "Regular basement"), head("M50 grade"), item("RCC-18.4", "Regular 1st floor"),
    head("Beams at all levels"), head("M30 grade"), item("RCC-19.1", "Beam basement"),
    head("Column Drops"), head("M30 grade"), item("RCC-28.1", "Drop basement"),
    head("REINFORCEMENT STEEL WORKS"), head("STEEL WORKS"), item("RFT-01", "Fe 500 steel", "MT"), item("RFT-02", "16mm dia", "Nos"),
    head("CONCRETE FLOORING WORKS"), item("CF-01", "100mm thick", "Cum"), item("CF-02", "Vacuum dewatered", "sqm"),
    head("MISCELLANEOUS WORKS"), head("SUB SOIL DRAINAGE SYSTEM"), item("MW-01", "Excavation", "Cum"), item("MW-02", "Aggregate", "Cum"),
    head("PLASTERING WORK"), item("PLW-01", "Plaster common area", "Sqm"),
    head("WING - B5"), item("WING.B5.28", "27th Floor - 28th Slab"), item("WING.B5.29", "28th Floor - 29th Slab"), item("000002", "Super Structure"),
    head("WING - D2"), item("WING.D2.28", "D2 27th Floor"), item("WING.D2.29", "D2 28th Floor"), item("WING.D2.44", "D2 grinding"),
    item("REINFORCEMENT", "L/C for cutting and bending"), item("NMR-01", "Skilled - CARPENTER", "No's"), item("NMR-02", "UNSkilled - CARPENTER", "No's"),
]


def objs(sheet):
    return [SimpleNamespace(key="k%d" % i, kind=r["kind"], item_no=r.get("item_no", ""), description=r["description"], group_code="", material="",
                            remarks="", item_code=r.get("item_code", ""), uom=r.get("uom", ""), rate=r.get("rate", 0), quantity=r.get("quantity", 0))
            for i, r in enumerate(sheet)]


def over(sheet, text, outline=order_outline):
    lines = objs(sheet)
    heads, path, _ = outline(lines)
    return [heads[k]["description"] for k in path[next(l.key for l in lines if l.description == text)]]


def names(rows):
    return [r["item_description"] for r in rows]


def numbered(rows):
    return [(r["activity_no"], r["item_description"]) for r in rows]


@pytest.fixture
def made(tenant):
    jid, boq = make_boq(tenant, job_name="ICONICA")
    res = tenant.put("/api/boqs/%d/lines" % boq["id"], json={"lines": ICONICA})
    assert res.status_code == 200, res.text
    lines = tenant.get("/api/boqs/%d/available" % boq["id"]).json()["lines"]
    return draft(tenant, job_id=jid), {l["description"]: l for l in lines}


def pick(by, *texts):
    return [{"key": by[t]["key"], "quantity": 1, "rate": 10} for t in texts]


def arrange(tenant, order, rows):
    res = tenant.post("/api/wo/orders/%d/schedule/arrange" % order["id"], json={"rows": rows, "renumber": True})
    assert res.status_code == 200, res.text
    return res.json()["rows"]


# --- the headings over a line are the ones over it --------------------------------------------------------------------------------

@pytest.mark.parametrize("text, want", [
    ("Skilled - CARPENTER", []), ("UNSkilled - CARPENTER", []), ("L/C for cutting and bending", []),
    ("D2 grinding", ["WING - D2"]), ("27th Floor - 28th Slab", ["WING - B5"]), ("Super Structure", ["WING - B5"]),
    ("100mm thick", ["CONCRETE FLOORING WORKS"]), ("Fe 500 steel", ["REINFORCEMENT STEEL WORKS", "STEEL WORKS"]),
    ("Plaster common area", ["PLASTERING WORK"]), ("Excavation", ["MISCELLANEOUS WORKS", "SUB SOIL DRAINAGE SYSTEM"]),
    ("Regular basement", ["Regular Slab", "M30 grade"]), ("Regular 1st floor", ["Regular Slab", "M50 grade"]),
    ("Beam basement", ["Beams at all levels", "M30 grade"]), ("Drop basement", ["Column Drops", "M30 grade"]),
    ("Flat 1st floor", ["Flat Slab at All Levels", "M50 grade"]),
])
def test_the_headings_over_a_line_of_iconica(text, want):
    assert over(ICONICA, text) == want


def test_a_sub_heading_whose_codes_differ_stays_under_its_main_heading():
    """Sreekalpa: the codes say sub- or superstructure, and a floor is still under REINFORCED CEMENT CONCRETE."""
    sheet = [head("REINFORCED CEMENT CONCRETE"), head("Basement"), item("SUBSTR-1", "Footings"), item("SUBSTR-2", "Columns"),
             head("Stilt"), item("SUPSTR-1", "Slab")]
    assert over(sheet, "Slab") == ["REINFORCED CEMENT CONCRETE", "Stilt"]


def test_one_odd_code_among_a_headings_lines_takes_nothing_out_of_it():
    sheet = [head("EARTH WORK"), item("EW-01", "Excavation"), item("DW-01", "Dewatering"), item("EW-02", "Filling"), item("EW-03", "Backfill")]
    assert over(sheet, "Dewatering") == ["EARTH WORK"] and over(sheet, "Backfill") == ["EARTH WORK"]
    sheet = [head("EARTH WORK"), item("EW-01", "Excavation"), item("EW-02", "Filling"), item("DW-01", "Dewatering"), item("EW-03", "Backfill")]
    assert over(sheet, "Dewatering") == ["EARTH WORK"], "its own kind of work comes back after it"
    sheet = [head("EARTH WORK"), item("EW-01", "Excavation"), item("DW-01", "Dewatering")]
    assert over(sheet, "Dewatering") == ["EARTH WORK"], "one line before it proves nothing"


def test_lines_with_no_code_or_a_bare_number_say_nothing():
    sheet = [head("WING"), item("WING.1", "A"), item("WING.2", "B"), item("", "C"), item("0007", "D")]
    assert over(sheet, "C") == ["WING"] and over(sheet, "D") == ["WING"]


def test_a_sheet_that_numbers_its_headings_goes_by_its_numbers():
    sheet = [head("MAIN", "1"), item("EW-1", "a"), item("EW-2", "b"), head("SUB", "1.1"), item("CF-1", "c"), item("CF-2", "d"), item("NMR-1", "e")]
    assert over(sheet, "c") == ["MAIN", "SUB"] and over(sheet, "e") == ["MAIN", "SUB"]


def test_budgeting_and_the_programme_keep_their_own_headings():
    """Where a line is filed there is not moved by this: only what comes down on an order is."""
    assert over(ICONICA, "Skilled - CARPENTER", boq_outline)[-1:] == ["WING - D2"]


# --- through the order ------------------------------------------------------------------------------------------------------------

def test_the_lines_in_the_photo_come_down_with_their_own_headings_and_nothing_else(tenant, made):
    order, by = made
    rows = pull(tenant, order, lines=pick(by, "Fe 500 steel", "27th Floor - 28th Slab", "Skilled - CARPENTER", "UNSkilled - CARPENTER"))["rows"]
    assert numbered(rows) == [("1", "REINFORCEMENT STEEL WORKS"), ("1.1", "STEEL WORKS"), ("1.1.1", "Fe 500 steel"), ("2", "WING - B5"),
                              ("2.1", "27th Floor - 28th Slab"), ("3", "Skilled - CARPENTER"), ("4", "UNSkilled - CARPENTER")]


def test_the_picker_files_the_carpenters_under_no_wing_so_ticking_the_wing_does_not_tick_them(made):
    _, by = made
    assert by["Skilled - CARPENTER"]["path"] == [] and by["D2 grinding"]["path"] == [by["WING - D2"]["key"]]


def test_a_heading_taken_off_the_schedule_is_not_put_back_by_adding_or_arranging(tenant, made):
    order, by = made
    rows = pull(tenant, order, lines=pick(by, "27th Floor - 28th Slab", "100mm thick"))["rows"]
    left = [r for r in rows if not r["is_header"]]
    more = pull(tenant, order, current=left, lines=pick(by, "Skilled - CARPENTER"))["rows"]
    assert sorted(names(more)) == ["100mm thick", "27th Floor - 28th Slab", "Skilled - CARPENTER"]
    assert numbered(arrange(tenant, order, left)) == [("1", "100mm thick"), ("2", "27th Floor - 28th Slab")]


def test_only_the_new_lines_bring_headings(tenant, made):
    order, by = made
    left = [r for r in pull(tenant, order, lines=pick(by, "100mm thick"))["rows"] if not r["is_header"]]
    rows = pull(tenant, order, current=left, lines=pick(by, "27th Floor - 28th Slab"))["rows"]
    assert names(rows) == ["100mm thick", "WING - B5", "27th Floor - 28th Slab"]


def test_a_heading_unticked_in_the_picker_does_not_come_and_what_is_under_it_is_numbered_as_it_stands(tenant, made):
    order, by = made
    main, sub = by["REINFORCEMENT STEEL WORKS"]["key"], by["STEEL WORKS"]["key"]
    out = pull(tenant, order, current=[], lines=pick(by, "Fe 500 steel"), leave_out=[main])
    assert numbered(out["rows"]) == [("1", "STEEL WORKS"), ("1.1", "Fe 500 steel")]
    assert out["rows"][0]["heading_level"] == 1 and names(out["headings"]) == ["STEEL WORKS"]
    assert numbered(pull(tenant, order, current=[], lines=pick(by, "Fe 500 steel"), leave_out=[main, sub])["rows"]) == [("1", "Fe 500 steel")]


def test_arranging_clears_a_wing_that_came_down_over_the_carpenters(tenant, made):
    order, by = made
    rows = [{"is_header": True, "boq_key": by["WING - D2"]["key"], "item_description": "WING - D2", "heading_level": 1},
            {"item_description": "Skilled - CARPENTER", "boq_key": by["Skilled - CARPENTER"]["key"], "quantity": 300, "unit_rate": 600}]
    got = arrange(tenant, order, rows)
    assert numbered(got) == [("1", "Skilled - CARPENTER")] and (got[0]["quantity"], got[0]["unit_rate"]) == (300, 600)


def test_no_quantity_rate_or_line_is_lost_by_arranging(tenant, made):
    order, by = made
    rows = pull(tenant, order, lines=[{"key": l["key"], "quantity": 7, "rate": 11} for l in by.values() if l["kind"] == "item"])["rows"]
    got = arrange(tenant, order, rows)
    work = [r for r in got if not r["is_header"]]
    assert len(work) == sum(1 for r in ICONICA if r["kind"] == "item") and {(r["quantity"], r["unit_rate"]) for r in work} == {(7, 11)}
    assert names(got) == names(rows) and len({r["activity_no"] for r in got}) == len(got)


def test_split_lines_bring_their_headings_back_and_stay_in_order(tenant, made):
    order, by = made
    rows = pull(tenant, order, lines=pick(by, "Fe 500 steel", "16mm dia", "100mm thick", "Vacuum dewatered"))["rows"]
    url = "/api/wo/orders/%d/schedule/cumulative" % order["id"]
    added = tenant.post(url, json={"rows": rows, "level": 1}).json()["rows"]
    back = tenant.post(url, json={"rows": added, "split": True}).json()["rows"]
    assert names(back) == names(rows) and not any("_split" in r for r in back)


def test_a_line_typed_in_by_hand_stays_under_the_line_it_was_typed_under():
    lines = objs(ICONICA)
    heads, path, place = order_outline(lines)
    key = {l.description: l.key for l in lines}
    rows = arrange_schedule([], heads, path, place, bring=[{"item_description": "100mm thick", "boq_key": key["100mm thick"]},
                                                           {"item_description": "Curing, by hand"},
                                                           {"item_description": "Skilled - CARPENTER", "boq_key": key["Skilled - CARPENTER"]}])
    assert numbered(rows) == [("1", "CONCRETE FLOORING WORKS"), ("1.1", "100mm thick"), ("1.2", "Curing, by hand"), ("2", "Skilled - CARPENTER")]
    assert names(split_cumulative(make_cumulative(rows, heads, path), {l.key: l for l in lines}))[-1] == "Skilled - CARPENTER"


# --- the photo, row for row --------------------------------------------------------------------------------------------------------

def live_iconica():
    """As it was on 30 Nov 2026: every "Super Structure" row a heading, and three wings ending in blank floors. The code of that
    morning laid it out as the photo has it - 2.1.1.1.4 for the 27th floor, then 2.1.2, 2.1.2.1, 2.1.2.1.1 ... over the carpenters."""
    def floors(wing, first, last):
        return [item("WING.%s.%d" % (wing, n + 1), "%dth Floor - %dth Slab" % (n, n + 1), "sft") for n in range(first, last)]

    def ends(wing, blank):
        tops = ["29th Floor - 30th Slab", "30th Floor - 31st Slab", "31st Floor - Terrace"]
        return ([head(t) for t in tops] if blank else [item("WING.%s.%d" % (wing, 30 + i), t, "sft") for i, t in enumerate(tops)]) + [
            item("WING.%s.33" % wing, "Above Trace floor (Head room,LMR)")]
    sheet = ICONICA[:ICONICA.index(head("WING - B5"))] + [head("Description"), head("Super Structure")]
    for wing, blank in (("B5", False), ("C", True), ("E", True), ("D2", True)):
        sheet += [head("WING - " + wing)] + floors(wing, 24, 29) + ends(wing, blank) + ([head("Super Structure")] if wing != "D2" else [])
    return sheet + [item("NMR-01", "Skilled - CARPENTER", "No's"), item("NMR-02", "UNSkilled - CARPENTER", "No's")]


def test_the_order_in_the_photo():
    lines = objs(live_iconica())
    heads, path, place = order_outline(lines)
    code = {l.item_code: l for l in lines if l.item_code}
    ticked = ["RFT-01", "WING.B5.25", "WING.B5.26", "WING.B5.27", "WING.B5.28", "NMR-01", "NMR-02"]
    rows = arrange_schedule([], heads, path, place, renumber=True, bring=[{"item_description": code[c].description, "boq_key": code[c].key} for c in ticked])
    assert [r["boq_key"] for r in rows if not r.get("is_header")] == [code[c].key for c in ticked]
    assert [r["item_description"] for r in rows if r.get("is_header")] == [
        "REINFORCEMENT STEEL WORKS", "STEEL WORKS", "Description", "Super Structure", "WING - B5"]
    assert numbered(rows)[-2:] == [("3", "Skilled - CARPENTER"), ("4", "UNSkilled - CARPENTER")]
