"""R/o no longer wipes a quantity, a save that would take quantities off says so first, and lost quantities can be put back from
a sheet (5 Dec 2026). On ICONICA the Form Work lines had been made rate only and back again, and lost about Rs 98 lakh."""
import io

import openpyxl
import pytest

from test_boq import make_boq

LINES = [
    {"kind": "section", "description": "FORM WORK"},
    {"kind": "item", "item_code": "FW-01", "description": "Foundations for all vertical elements", "uom": "Sqm", "quantity": 2276, "rate": 550},
    {"kind": "item", "item_code": "FW-04", "description": "Retaining Wall", "uom": "Sqm", "quantity": 9824.843, "rate": 600},
    {"kind": "item", "item_code": "", "description": "Grade slab", "uom": "Sqm", "quantity": 412.8, "rate": 550},
    {"kind": "item", "item_code": "FW-25", "description": "Extra over for staging", "uom": "Sqm", "quantity": 8820, "rate": 134},
]


@pytest.fixture
def boq(tenant):
    _, b = make_boq(tenant, job_name="ICONICA")
    res = tenant.put("/api/boqs/%d/lines" % b["id"], json={"lines": LINES})
    assert res.status_code == 200, res.text
    return b


def lines(tenant, boq):
    return tenant.get("/api/boqs/%d" % boq["id"]).json()["lines"]


def by_words(tenant, boq):
    return {l["description"]: l for l in lines(tenant, boq)}


def save(tenant, boq, rows, drop=False):
    return tenant.put("/api/boqs/%d/lines" % boq["id"], json={"lines": rows, "drop_quantities": drop})


def value(tenant, boq):
    return tenant.get("/api/boqs/%d" % boq["id"]).json()["total"]


def changed(tenant, boq, words, **over):
    return [dict(l, **over) if l["description"] == words else l for l in lines(tenant, boq)]


# --- R/o keeps the quantity -------------------------------------------------------------------------------------------------------

def test_made_rate_only_a_line_counts_for_nothing_but_keeps_its_quantity(tenant, boq):
    before = value(tenant, boq)
    assert save(tenant, boq, changed(tenant, boq, "Retaining Wall", rate_only=True), drop=True).status_code == 200
    l = by_words(tenant, boq)["Retaining Wall"]
    assert (l["rate_only"], l["quantity"], l["amount"], l["ro_quantity"]) == (True, 0, 0, 9824.843)
    assert value(tenant, boq) == pytest.approx(before - 9824.843 * 600, abs=0.01)
    # R/o taken off again: the quantity is back, and so is the value
    rows = [dict(r, rate_only=False, quantity=r["ro_quantity"]) if r["description"] == "Retaining Wall" else r for r in lines(tenant, boq)]
    assert save(tenant, boq, rows).status_code == 200
    l = by_words(tenant, boq)["Retaining Wall"]
    assert (l["rate_only"], l["quantity"], l["ro_quantity"]) == (False, 9824.843, 0) and value(tenant, boq) == pytest.approx(before, abs=0.01)


def test_a_kept_quantity_goes_into_a_new_revision(tenant, boq):
    save(tenant, boq, changed(tenant, boq, "Retaining Wall", rate_only=True), drop=True)
    assert tenant.post("/api/boqs/%d/revisions" % boq["id"], json={"label": "R1", "note": "issue"}).status_code == 200
    assert by_words(tenant, boq)["Retaining Wall"]["ro_quantity"] == 9824.843


def test_a_rate_only_line_from_a_clients_sheet_has_nothing_kept(tenant, boq):
    rows = lines(tenant, boq) + [{"kind": "item", "description": "Core cutting", "uom": "Nos", "quantity": 0, "rate": 1200, "rate_only": True}]
    assert save(tenant, boq, rows).status_code == 200
    l = by_words(tenant, boq)["Core cutting"]
    assert (l["quantity"], l["ro_quantity"], l["amount"]) == (0, 0, 0)


# --- a save that takes quantities off -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", [{"rate_only": True}, {"quantity": 0}, {"quantity": None}])
def test_a_save_that_would_take_a_quantity_off_is_refused_until_it_is_confirmed(tenant, boq, how):
    before = value(tenant, boq)
    res = save(tenant, boq, changed(tenant, boq, "Foundations for all vertical elements", **how))
    assert res.status_code == 409
    words = res.json()["detail"]
    assert "Nothing was saved" in words and "1 line would lose its quantity" in words and "12,51,800" in words and "Foundations" in words
    assert value(tenant, boq) == before
    assert save(tenant, boq, changed(tenant, boq, "Foundations for all vertical elements", **how), drop=True).status_code == 200


def test_ordinary_changes_and_deleting_a_line_are_not_asked_about(tenant, boq):
    rows = [l for l in changed(tenant, boq, "Grade slab", quantity=500) if l["description"] != "Retaining Wall"]
    assert save(tenant, boq, rows).status_code == 200


# --- putting quantities back ----------------------------------------------------------------------------------------------------

def sheet(rows):
    wb = openpyxl.Workbook()
    wb.active.append(["Group code", "Item code", "Description", "Material", "UoM", "Qty", "Rate", "Amount", "Remarks"])
    for r in rows:
        wb.active.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


OLD = sheet([("", "FW-01", "Foundations for all vertical elements", "", "Sqm", 2276, 550, 1251800, ""),
             ("", "FW-04", "Retaining Wall", "", "Sqm", 9824.843, 600, 5894905.8, ""),
             ("", "", "Grade slab", "", "Sqm", 412.8, 550, 227040, ""),
             ("", "FW-25", "Extra over for staging", "", "Sqm", 8820, 134, 1181880, "")])


def fill(tenant, boq, data=OLD, apply=False):
    return tenant.post("/api/boqs/%d/fill-quantities" % boq["id"], files={"file": ("old.xlsx", data)}, data={"apply": "1" if apply else ""})


def lose_all(tenant, boq):
    rows = [dict(l, quantity=0) if l["kind"] == "item" else l for l in lines(tenant, boq)]
    assert save(tenant, boq, rows, drop=True).status_code == 200
    assert value(tenant, boq) == 0


def test_lost_quantities_are_shown_then_put_back_from_an_old_download(tenant, boq):
    full = value(tenant, boq)
    lose_all(tenant, boq)
    look = fill(tenant, boq)
    assert look.status_code == 200, look.text
    got = look.json()
    assert {r["description"]: r["quantity"] for r in got["fills"]} == {"Foundations for all vertical elements": 2276, "Retaining Wall": 9824.843,
                                                                        "Grade slab": 412.8, "Extra over for staging": 8820}
    assert got["empty"] == 4 and value(tenant, boq) == 0, "looking saves nothing"
    done = fill(tenant, boq, apply=True).json()
    assert "4 lines given back their quantity" in done["message"]
    assert value(tenant, boq) == pytest.approx(full, abs=0.01)


def test_a_line_that_has_a_quantity_or_is_rate_only_is_left_alone(tenant, boq):
    rows = [dict(l, quantity=0) if l["description"] == "Grade slab" else dict(l, quantity=999) if l["description"] == "Retaining Wall"
            else dict(l, rate_only=True) if l["description"] == "Extra over for staging" else l for l in lines(tenant, boq)]
    assert save(tenant, boq, rows, drop=True).status_code == 200
    got = fill(tenant, boq).json()
    assert [r["description"] for r in got["fills"]] == ["Grade slab"]
    fill(tenant, boq, apply=True)
    assert by_words(tenant, boq)["Retaining Wall"]["quantity"] == 999


def test_a_different_rate_or_unit_or_a_line_twice_is_never_guessed(tenant, boq):
    lose_all(tenant, boq)
    odd = sheet([("", "FW-01", "Foundations for all vertical elements", "", "Sqm", 2276, 575, 0, ""),          # another rate
                 ("", "FW-04", "Retaining Wall", "", "Cum", 9824.843, 600, 0, ""),                            # another unit
                 ("", "", "Grade slab", "", "Sqm", 400, 550, 0, ""), ("", "", "Grade slab", "", "Sqm", 412.8, 550, 0, "")])
    got = fill(tenant, boq, odd).json()
    assert got["fills"] == []
    why = {u["description"]: u["why"] for u in got["unsure"]}
    assert "rate 575" in why["Foundations for all vertical elements"] and "2 times" in why["Grade slab"]
    assert "Retaining Wall" not in why


def test_a_line_with_its_own_code_never_takes_another_lines_quantity_by_its_words(tenant):
    """ICONICA: every wing has "Swimming Pool at Terrace" at 340/sft; only D2 has one. B2's is 0 and stays 0."""
    _, b = make_boq(tenant, job_name="Wings")
    rows = [{"kind": "item", "item_code": "WING.B2.36", "description": "Swimming Pool at Terrace", "uom": "sft", "quantity": 0, "rate": 340},
            {"kind": "item", "item_code": "WING.D2.36", "description": "Swimming Pool at Terrace", "uom": "sft", "quantity": 0, "rate": 340},
            {"kind": "item", "item_code": "", "description": "Pool tiling", "uom": "sqm", "quantity": 0, "rate": 900}]
    assert save(tenant, b, rows).status_code == 200
    data = sheet([("", "WING.D2.36", "Swimming Pool at Terrace", "", "sft", 4068.444, 340, 0, ""), ("", "", "Pool tiling", "", "sqm", 120, 900, 0, "")])
    got = fill(tenant, b, data).json()
    assert sorted((r["item_code"], r["quantity"]) for r in got["fills"]) == [("", 120), ("WING.D2.36", 4068.444)]


def test_only_who_keeps_the_boq_may_and_another_companys_cannot(tenant, second_tenant, boq):
    lose_all(tenant, boq)
    assert fill(second_tenant, boq, apply=True).status_code == 404
    assert value(tenant, boq) == 0


def test_an_issued_revision_is_not_filled(tenant, boq):
    lose_all(tenant, boq)
    from app import db as database, models
    with database.SessionLocal() as s:
        rev = s.query(models.DBBoqRevision).filter_by(boq_id=boq["id"]).one()
        rev.status = "ISSUED"
        s.commit()
    assert fill(tenant, boq, apply=True).status_code == 409
