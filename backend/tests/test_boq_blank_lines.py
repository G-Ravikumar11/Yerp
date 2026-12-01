"""A line of work left blank in the BOQ is not a heading (30 Nov 2026).

The ICONICA sheet lists its floors under every wing. Three wings stop at the 29th floor, and their last rows - 29th Floor -
30th Slab, 30th Floor - 31st Slab, 31st Floor - Terrace - have no quantity and no rate. They read as headings, nested one
inside another seven deep, and came down on a contractor's order with lines that had nothing to do with them."""
from types import SimpleNamespace

from app.services.boq_outline import arrange_schedule, boq_outline, unpriced_lines
from test_boq import make_boq
from test_subcontract_orders import draft
from test_wo_boq_like_the_sheet import pull

BLANK = ["29th Floor - 30th Slab", "30th Floor - 31st Slab", "31st Floor - Terrace"]
TOP = ["Above Terrace floor (Head room, LMR)", "Structural Steel works", "Block work"]


def floors(upto):
    return ["%dth Floor - %dth Slab" % (n, n + 1) for n in range(25, upto)]


def wing(name, full):
    rows = [{"kind": "section", "description": name}]
    item = lambda d, q=100: {"kind": "item", "description": d, "uom": "sft", "quantity": q, "rate": 340}
    rows += [item(d) for d in floors(29)]
    rows += [item(d) for d in BLANK] if full else [{"kind": "section", "description": d} for d in BLANK]
    return rows + [item(d) for d in TOP]


SHEET = ([{"kind": "section", "description": "SUPER STRUCTURE"}] + wing("Wing B1", True) + wing("Wing B5", False) + wing("Wing B6", False)
         + wing("Wing B7", False) + [{"kind": "section", "description": "MANPOWER"},
                                     {"kind": "item", "description": "Skilled - CARPENTER", "uom": "No's", "quantity": 10000, "rate": 1000},
                                     {"kind": "item", "description": "UNSkilled - CARPENTER", "uom": "No's", "quantity": 10000, "rate": 800}])
# The same sheet with nothing to say the manpower is a section of its own, as ICONICA's had: the lines just follow the last wing.
LOOSE = [r for r in SHEET if r["description"] != "MANPOWER"]


def boq_of(tenant, sheet):
    jid, boq = make_boq(tenant, job_name="ICONICA")
    res = tenant.put("/api/boqs/%d/lines" % boq["id"], json={"lines": sheet, "issue_codes": True})
    assert res.status_code == 200, res.text
    return jid, boq, tenant.get("/api/boqs/%d/available" % boq["id"]).json()["lines"]


def key(lines, text, nth=0):
    return [l for l in lines if l["description"] == text][nth]["key"]


def names(rows):
    return [r["item_description"] for r in rows]


def line(i, kind, text, uom="sft", rate=340, no=""):
    return SimpleNamespace(key="k%d" % i, kind=kind, item_no=no, description=text, group_code="", material="", remarks="", item_code="",
                           uom=uom if kind == "item" else "", rate=rate if kind == "item" else 0)


def rows_of(*specs):
    return [line(i, *s) if isinstance(s, tuple) else line(i, "item", s) for i, s in enumerate(specs)]


def found(*specs):
    rows = rows_of(*specs)
    got = unpriced_lines(rows)
    return [r.description for r in rows if r.key in got]


H = lambda text: ("section", text)  # noqa: E731


# --- what the user saw -------------------------------------------------------------------------------------------------------

def test_only_the_lines_ticked_come_down_with_their_own_headings(tenant):
    jid, _, lines = boq_of(tenant, SHEET)
    out = pull(tenant, draft(tenant, job_id=jid), lines=[{"key": key(lines, "Skilled - CARPENTER"), "quantity": 300, "rate": 600},
                                                        {"key": key(lines, "UNSkilled - CARPENTER"), "quantity": 500, "rate": 500}])
    assert names(out["rows"]) == ["MANPOWER", "Skilled - CARPENTER", "UNSkilled - CARPENTER"]
    assert names(out["headings"]) == ["MANPOWER"]


def test_the_iconica_sheet_itself_where_the_lines_just_follow_the_last_wing(tenant):
    jid, _, lines = boq_of(tenant, LOOSE)
    out = pull(tenant, draft(tenant, job_id=jid), lines=[{"key": key(lines, "Skilled - CARPENTER"), "quantity": 300, "rate": 600}])
    assert not set(names(out["rows"])) & set(BLANK)
    assert [r["activity_no"] for r in out["rows"]] == ["1", "1.1", "1.1.1"], "not eight deep"


def test_a_floor_that_is_really_there_still_comes_when_it_is_ticked(tenant):
    jid, _, lines = boq_of(tenant, SHEET)
    k = [l["key"] for l in lines if l["description"] == BLANK[0] and l["kind"] == "item"]
    assert len(k) == 1, "priced in Wing B1 only"
    out = pull(tenant, draft(tenant, job_id=jid), lines=[{"key": k[0], "quantity": 100, "rate": 163}])
    assert names(out["rows"]) == ["SUPER STRUCTURE", "Wing B1", BLANK[0]]


def test_the_picker_neither_shows_them_nor_offers_them_as_a_heading(tenant):
    _, _, lines = boq_of(tenant, SHEET)
    assert not [l for l in lines if l["kind"] == "section" and l["description"] in BLANK]
    assert [l["description"] for l in lines if l["kind"] == "section"] == ["SUPER STRUCTURE", "Wing B1", "Wing B5", "Wing B6", "Wing B7", "MANPOWER"]
    last = [l for l in lines if l["description"] == "Block work"][-1]
    assert len(last["path"]) == 2, "Wing B7 under SUPER STRUCTURE, and not the floors as well"


# --- an order that already has them ---------------------------------------------------------------------------------------------

def stray(lines_all, boq_id):
    import main
    with main.SessionLocal() as db:
        rev = db.query(main.models.DBBoqRevision).filter_by(boq_id=boq_id).one()
        return [(l.key, l.description) for l in db.query(main.models.DBBoqLine).filter_by(revision_id=rev.id, kind="section").order_by(
            main.models.DBBoqLine.display_order).all() if l.description in BLANK]


def spoilt(tenant):
    """An order as it stood: the floors down as headings, seven deep, over the lines that were ticked."""
    jid, boq, lines = boq_of(tenant, LOOSE)
    order = draft(tenant, job_id=jid)
    heads = [{"is_header": True, "boq_key": k, "item_description": d, "heading_level": min(9, n + 2), "activity_no": "2.1.%d" % n}
             for n, (k, d) in enumerate(stray(lines, boq["id"])[-7:])]
    work = [{"item_description": d, "boq_key": key(lines, d), "uom": "No's", "quantity": 300, "unit_rate": 600}
            for d in ("Skilled - CARPENTER", "UNSkilled - CARPENTER")]
    return order, lines, heads, work


def test_arrange_and_number_clears_them_off_an_order_that_has_them(tenant):
    order, _, heads, work = spoilt(tenant)
    assert len(heads) == 7
    res = tenant.post("/api/wo/orders/%d/schedule/arrange" % order["id"], json={"rows": heads + work, "renumber": True})
    got = res.json()["rows"]
    assert not set(names(got)) & set(BLANK) and names(got)[-2:] == ["Skilled - CARPENTER", "UNSkilled - CARPENTER"]


def test_so_does_saving_it_and_the_lines_and_their_value_stay(tenant):
    order, _, heads, work = spoilt(tenant)
    res = tenant.put("/api/wo/orders/%d/boq" % order["id"], json={"lines": heads + work})
    assert res.status_code == 200, res.text
    kept = tenant.get("/api/wo/orders/%d" % order["id"]).json()
    kept = kept.get("order", kept)["items"]
    assert names(kept) == ["Skilled - CARPENTER", "UNSkilled - CARPENTER"]
    assert res.json()["order"]["gross_amount"] == 360000


def test_so_does_adding_another_line(tenant):
    order, lines, heads, work = spoilt(tenant)
    out = pull(tenant, order, current=heads + work, lines=[{"key": key(lines, "Structural Steel works"), "quantity": 5, "rate": 10}])
    assert not set(names(out["rows"])) & set(BLANK)


def test_and_making_it_cumulative(tenant):
    order, _, heads, work = spoilt(tenant)
    res = tenant.post("/api/wo/orders/%d/schedule/cumulative" % order["id"], json={"rows": heads + work, "level": 0})
    assert res.status_code == 200 and not set(names(res.json()["rows"])) & set(BLANK)


# --- headings left with nothing under them ------------------------------------------------------------------------------------------

def test_a_boq_heading_whose_lines_were_taken_off_goes_with_them(tenant):
    jid, _, lines = boq_of(tenant, SHEET)
    order = draft(tenant, job_id=jid)
    rows = pull(tenant, order, lines=[{"key": key(lines, "Skilled - CARPENTER"), "quantity": 1, "rate": 1},
                                      {"key": key(lines, "Block work"), "quantity": 1, "rate": 1}])["rows"]
    assert names(rows) == ["SUPER STRUCTURE", "Wing B1", "Block work", "MANPOWER", "Skilled - CARPENTER"]
    left = [r for r in rows if r["item_description"] != "Block work"]
    got = tenant.post("/api/wo/orders/%d/schedule/arrange" % order["id"], json={"rows": left, "renumber": True}).json()["rows"]
    assert names(got) == ["MANPOWER", "Skilled - CARPENTER"]


def test_a_heading_typed_in_by_hand_stays_though_it_is_empty():
    rows = rows_of(H("CONCRETE"), "Footings")
    heads, path, place = boq_outline(rows)
    got = arrange_schedule([{"is_header": True, "item_description": "Extra works"}, {"item_description": "Footings", "boq_key": "k1"}], heads, path, place)
    assert "Extra works" in names(got)


def test_a_boq_heading_kept_by_a_line_typed_in_under_it_and_the_headings_above_it():
    rows = rows_of(H("CONCRETE"), H("Basement"), "Footings")
    heads, path, place = boq_outline(rows)
    head = lambda k, n: {"is_header": True, "boq_key": k, "item_description": heads[k]["description"], "heading_level": n}
    got = arrange_schedule([head("k0", 1), head("k1", 2), {"item_description": "Curing, by hand", "quantity": 1}], heads, path, place)
    assert names(got) == ["CONCRETE", "Basement", "Curing, by hand"]


def test_a_heading_added_up_as_one_line_keeps_the_headings_above_it():
    rows = rows_of(H("CONCRETE"), H("Basement"), "Footings")
    heads, path, place = boq_outline(rows)
    got = arrange_schedule([], heads, path, place, bring=[{"item_description": "Basement - all", "boq_key": "k1", "boq_parts": [{"key": "k2", "qty": 1}]}])
    assert names(got) == ["CONCRETE", "Basement - all"]


# --- a real heading is never lost -----------------------------------------------------------------------------------------------------

def test_a_blank_line_is_known_by_the_same_words_in_the_same_place_elsewhere():
    assert found(H("W1"), "A", "B", "C", H("W2"), "A", H("B"), "C") == ["B"]


def test_the_row_before_it_is_enough():
    assert found(H("W1"), "A", "B", "C", H("W2"), "A", H("B"), "Something else") == ["B"]


def test_a_number_carried_on_is_from_the_line_straight_above_and_not_across_a_heading():
    assert found(H("CONCRETE"), "Floor 1", H("SHUTTERING"), H("Floor 2"), "Beams") == []


def test_the_same_words_again_with_no_number_in_them_carry_nothing_on():
    assert found(H("CONCRETE"), "Walls", H("Walls"), "Beams") == []


def test_the_first_floors_of_a_wing_are_known_by_what_follows_them():
    assert found(H("W1"), "Stilt", "Podium", "Roof", H("W2"), H("Stilt"), "Podium", "Roof") == ["Stilt"]


def test_a_blank_line_is_known_by_carrying_on_the_line_above_it():
    assert found(H("W1"), "27th Floor - 28th Slab", H("28th Floor - 29th Slab"), H("29th Floor - 30th Slab"), "Parapet") == [
        "28th Floor - 29th Slab", "29th Floor - 30th Slab"]


def test_the_same_words_in_another_place_are_a_heading():
    """"Basement 02" is priced under shuttering, and is the heading over the concrete of basement 02."""
    assert found(H("SHUTTERING"), "Basement 03", "Basement 02", "Basement 01", H("CONCRETE"), "Raft", H("Basement 02"), "Walls", "Slab") == []


def test_headings_that_differ_only_by_a_number_are_headings():
    assert found(H("CONCRETE"), H("Basement 02"), "Walls", "Slab", H("Basement 01"), "Walls", "Slab") == []
    assert found(H("TOWER 1"), "Walls", H("TOWER 2"), "Walls", H("TOWER 3"), "Walls") == []


def test_a_wing_heading_whose_columns_slipped_on_import_proves_nothing():
    """ICONICA's "Super Structure" rows came in with the rate as their unit and the amount as their quantity: the same words
    as a heading elsewhere must not take that heading away."""
    slipped = ("item", "Super Structure", "340", 0)
    assert found("Grinding", slipped, "1st Floor", "Grinding", H("Super Structure"), "1st Floor") == []
    assert found("Grinding", ("item", "Super Structure", "LS", 0), "1st Floor", "Grinding", H("Super Structure"), "1st Floor") == []
    assert found("Grinding", ("item", "Super Structure", "", 340), "1st Floor", "Grinding", H("Super Structure"), "1st Floor") == []


def test_a_heading_with_a_number_of_its_own_is_a_heading():
    assert found(H("W1"), "A", "B", "C", H("W2"), "A", ("section", "B", "", 0, "2.1"), "C") == []


def test_a_note_between_them_changes_nothing():
    rows = rows_of(H("W1"), "A", "B", "C", H("W2"), "A", ("note", "as per drawing"), H("B"), "Something else")
    assert [r.description for r in rows if r.key in unpriced_lines(rows)] == ["B"]


def test_a_sheet_with_nothing_priced_has_only_headings():
    assert found(H("A"), H("B"), H("C")) == []
    assert unpriced_lines([]) == set()


# --- everything else that reads the headings --------------------------------------------------------------------------------------------

def test_the_boqs_totals_by_section_stay_with_the_real_section(tenant):
    _, boq, _ = boq_of(tenant, SHEET)
    got = tenant.get("/api/boqs/%d" % boq["id"]).json()
    by = {}
    for l in got["lines"]:
        if l["kind"] == "section":
            by.setdefault(l["description"], []).append(l.get("subtotal"))
    assert by["Wing B5"] == [7 * 34000.0], "its four floors and its three top lines, not only the floors before the blanks"
    assert all(v == 0 for d in BLANK for v in by.get(d, []))
    from app.services import boq as boq_service
    import main
    with main.SessionLocal() as db:
        s = boq_service.boq_summary(db, boq_service.boq_revision_of(db, db.get(main.models.DBBoq, boq["id"])))
    titles = {x["title"]: x["amount"] for x in s["sections"]}
    assert not set(titles) & set(BLANK) and titles["Wing B5"] == 7 * 34000.0
    assert abs(sum(titles.values()) - s["total"]) < 0.01, "and nothing is lost from the total"


def test_budgeting_puts_the_lines_after_them_under_their_own_wing(tenant):
    jid, _, _ = boq_of(tenant, SHEET)
    b = tenant.get("/api/jobs/%d/budget" % jid).json()
    title = {h["key"]: h["description"] for h in b["headings"]}
    assert not set(title.values()) & set(BLANK)
    assert [title[r["under"]] for r in b["rows"] if r["description"] == "Block work"] == ["Wing B1", "Wing B5", "Wing B6", "Wing B7"]


def test_the_programme_does_not_file_work_under_them():
    from app.services.programme_boq import boq_tree
    rows = rows_of(H("SUPER STRUCTURE"), H("Wing B1"), *floors(29), *BLANK, *TOP, H("Wing B5"), *floors(29), *[H(b) for b in BLANK], *TOP)
    for r in rows:
        r.quantity, r.amount, r.rate_only = (10, 3400, False) if r.kind == "item" else (0, 0, False)
    tree = boq_tree(rows)
    names_ = [n["name"] for n in tree if n["heading"]]
    assert names_ == ["SUPER STRUCTURE", "Wing B1", "Wing B5"]
    assert max(n["level"] for n in tree) == 2


def test_activities_drawn_by_section_are_the_real_sections(tenant):
    from app.services.projects import schedule_from_boq
    import main
    jid, _, _ = boq_of(tenant, SHEET)
    with main.SessionLocal() as db:
        job = db.get(main.models.DBJob, jid)
        schedule_from_boq(db, job.client_id, job, "2026-12-01", "2027-06-30", "section")
        db.flush()
        got = [a.name for a in db.query(main.models.DBScheduleActivity).filter_by(job_id=jid).all()]
        db.rollback()
    assert len(got) == 5 and not any(b in g for g in got for b in BLANK), got
