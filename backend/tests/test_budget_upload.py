"""The budget filled in Excel and uploaded back by the Master: only lines not yet budgeted are filled, a line budgeted in
the app is never changed or entered twice, a bad figure is listed and skipped, and uploading the same sheet again adds nothing."""
import io

import openpyxl

from test_budgeting import RCC_ITEMS, keyed, put_line, row_of
from test_subcontract_orders import sign_in, staff


def download(tenant, jid):
    res = tenant.get("/api/jobs/%d/budget.xlsx" % jid)
    assert res.status_code == 200, res.text
    wb = openpyxl.load_workbook(io.BytesIO(res.content))
    ws = wb.active
    head = next(r for r in ws.iter_rows() if [c.value for c in r][:2] == ["Item", "Description"])
    cols = {c.value: c.column for c in head}
    lines = {}
    for r in ws.iter_rows(min_row=head[0].row + 1):
        if r[0].value == "Total":
            break
        lines[r[1].value] = r[0].row
    return wb, ws, cols, lines


def fill(ws, cols, lines, description, material=None, labour=None, other=None):
    at = lines[description]
    for heading, v in (("Material per unit", material), ("Labour per unit", labour), ("Plant & other per unit", other)):
        if v is not None:
            ws.cell(at, cols[heading]).value = v


def as_file(wb):
    buf = io.BytesIO()
    wb.save(buf)
    return {"file": ("budget.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}


def descriptions(tenant, jid):
    b = tenant.get("/api/jobs/%d/budget" % jid).json()
    return {r["key"]: r["description"] for r in b["rows"]}


def test_only_the_lines_not_yet_budgeted_are_filled_and_the_rest_are_left_as_they_are(tenant):
    jid, k = keyed(tenant)
    put_line(tenant, jid, k["RCC"], RCC_ITEMS)                            # half done in the app before the download
    words = descriptions(tenant, jid)
    wb, ws, cols, lines = download(tenant, jid)
    fill(ws, cols, lines, words[k["EXC"]], labour=180, other=40)
    fill(ws, cols, lines, words[k["RCC"]], material=1, labour=1)            # changed in Excel, but already budgeted in the app
    fill(ws, cols, lines, words[k["MAS"]], material="abc")                  # not a number
    # FWK left empty for later

    p = tenant.post("/api/jobs/%d/budget/upload/preview" % jid, files=as_file(wb))
    assert p.status_code == 200, p.text
    by = {r["key"]: r for r in p.json()["rows"] if r["key"]}
    assert by[k["EXC"]]["status"] == "add" and by[k["RCC"]]["status"] == "kept" and by[k["FWK"]]["status"] == "empty"
    assert p.json()["counts"] == {"add": 1, "kept": 1, "empty": 1, "error": 1}
    assert "other figures" in by[k["RCC"]]["message"]
    assert "not a number" in next(r for r in p.json()["rows"] if r["status"] == "error")["message"]
    assert tenant.get("/api/jobs/%d/budget" % jid).json()["total"]["lines_budgeted"] == 1, "a preview saves nothing"

    res = tenant.post("/api/jobs/%d/budget/upload" % jid, files=as_file(wb))
    assert res.status_code == 200, res.text
    assert res.json()["added"] == 1
    b = res.json()["budget"]
    exc = row_of(b, k["EXC"])
    assert (exc["unit_labour"], exc["unit_other"], exc["unit_material"]) == (180, 40, 0)
    rcc = row_of(b, k["RCC"])
    assert (rcc["unit_material"], rcc["unit_labour"]) == (5000, 800), "the app's budget is kept, not the sheet's"
    assert [i["description"] for i in rcc["items"]] == ["Ready-mix M25", "Mason and helpers"]
    assert not row_of(b, k["FWK"])["budgeted"] and not row_of(b, k["MAS"])["budgeted"]

    again = tenant.post("/api/jobs/%d/budget/upload" % jid, files=as_file(wb))
    assert again.json()["added"] == 0, "the same sheet twice enters nothing twice"
    assert row_of(again.json()["budget"], k["EXC"])["items"] == exc["items"]


def test_amounts_for_the_whole_line_are_worked_back_to_one_unit(tenant):
    jid, k = keyed(tenant)
    words = descriptions(tenant, jid)
    wb, ws, cols, lines = download(tenant, jid)
    ws.cell(lines[words[k["RCC"]]], cols["Material"]).value = 600000         # 120 cum
    res = tenant.post("/api/jobs/%d/budget/upload" % jid, files=as_file(wb))
    assert res.status_code == 200, res.text
    assert row_of(res.json()["budget"], k["RCC"])["unit_material"] == 5000


def test_a_row_not_in_the_boq_is_listed_and_not_the_wrong_sheet(tenant):
    jid, k = keyed(tenant)
    wb, ws, cols, lines = download(tenant, jid)
    at = max(lines.values())
    ws.insert_rows(at + 1)
    ws.cell(at + 1, 1).value, ws.cell(at + 1, 2).value = "9.9", "Waterproofing not in the BOQ"
    ws.cell(at + 1, cols["Material per unit"]).value = 50
    rows = tenant.post("/api/jobs/%d/budget/upload/preview" % jid, files=as_file(wb)).json()["rows"]
    assert any(r["status"] == "error" and "not in the project's BOQ" in r["message"] for r in rows)

    other = openpyxl.Workbook()
    other.active.append(["Name", "Amount"])
    res = tenant.post("/api/jobs/%d/budget/upload/preview" % jid, files=as_file(other))
    assert res.status_code == 400 and "not the budget sheet" in res.json()["detail"]


def test_only_the_master_uploads_a_budget(tenant):
    import main
    from fastapi.testclient import TestClient
    jid, k = keyed(tenant)
    wb, ws, cols, lines = download(tenant, jid)
    qs = staff(tenant, "ho_qs")                                            # may edit the budget line by line, not upload
    with TestClient(main.app) as q:
        sign_in(q, qs)
        assert q.post("/api/jobs/%d/budget/upload/preview" % jid, files=as_file(wb)).status_code == 403
        assert q.post("/api/jobs/%d/budget/upload" % jid, files=as_file(wb)).status_code == 403


# --- which line a row is ----------------------------------------------------------------------------------------------

HEADS = ["Item", "Description", "Unit", "Quantity", "BOQ rate", "BOQ amount", "Material per unit", "Labour per unit",
         "Plant & other per unit", "Material", "Labour", "Plant & other"]


def _planned(monkeypatch, rows, lines, budgeted=()):
    """What the sheet's rows would do to these BOQ lines: the plan's rows."""
    from types import SimpleNamespace as N
    from app.services import budget_import
    monkeypatch.setattr(budget_import, "boq_lines_of_job", lambda *a: [N(key=k, item_no=no, description=d, uom=u, quantity=q, rate=r)
                                                                        for k, no, d, u, q, r in lines])
    monkeypatch.setattr(budget_import, "_budgeted_keys", lambda *a: set(budgeted))
    monkeypatch.setattr(budget_import, "unit_costs", lambda *a: {})
    wb = openpyxl.Workbook()
    wb.active.append(HEADS)
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return budget_import.plan(None, 1, N(id=1), buf.getvalue())["rows"]


def _did(*a, **k):
    return [(e["key"], e["status"], e["unit"]["MATERIAL"]) for e in _planned(*a, **k)]


def _row(no, words, uom, qty, rate, mat, mat_all=0, lab_all=0):
    return [no, words, uom, qty, rate, 0, mat, 0, 0, mat_all, lab_all, 0]


ALIKE = [("A", "", "PCC M10", "cum", 10, 500), ("B", "", "PCC M10", "cum", 99, 500), ("C", "", "PCC M10", "sqm", 5, 60)]
TWINS = [("A", "", "PCC M10", "cum", 10, 500), ("X", "", "Brickwork", "cum", 4, 900), ("B", "", "PCC M10", "cum", 10, 500),
         ("Y", "", "Plaster", "sqm", 8, 90)]


def test_a_bad_figure_never_hands_its_line_to_the_next_row_with_the_same_words(monkeypatch):
    got = _did(monkeypatch, [_row("", "PCC M10", "cum", 10, 500, "abc"), _row("", "PCC M10", "cum", 99, 500, 700)], ALIKE)
    assert got == [("A", "error", 0), ("B", "add", 700)]


def test_rows_deleted_or_sorted_still_go_to_their_own_lines(monkeypatch):
    assert _did(monkeypatch, [_row("", "PCC M10", "cum", 99, 500, 700)], ALIKE) == [("B", "add", 700)]
    got = _did(monkeypatch, [_row("", "PCC M10", "sqm", 5, 60, 50), _row("", "PCC M10", "cum", 99, 500, 700),
                             _row("", "PCC M10", "cum", 10, 500, 900)], ALIKE)
    assert got == [("C", "add", 50), ("B", "add", 700), ("A", "add", 900)]


def test_lines_alike_in_everything_are_filled_in_order_or_not_at_all(monkeypatch):
    a, b = _row("", "PCC M10", "cum", 10, 500, 1), _row("", "PCC M10", "cum", 10, 500, 3)
    x, y = _row("", "Brickwork", "cum", 4, 900, 2), _row("", "Plaster", "sqm", 8, 90, 4)
    assert _did(monkeypatch, [a, x, b, y], TWINS) == [("A", "add", 1), ("X", "add", 2), ("B", "add", 3), ("Y", "add", 4)]
    assert _did(monkeypatch, [x, b, y], TWINS) == [("X", "add", 2), ("", "error", 3), ("Y", "add", 4)], "which twin is left cannot be told"
    assert [s for _, s, _ in _did(monkeypatch, [b, a, y, x], TWINS)] == ["error", "error", "add", "add"], "nor once the sheet is sorted"


def test_a_line_twice_in_the_sheet_fills_nothing(monkeypatch):
    row = _row("", "PCC M10", "sqm", 5, 60, 50)
    assert [s for _, s, _ in _did(monkeypatch, [row, row], ALIKE)] == ["error", "error"]
    # Once by its number and once with the number mangled by Excel: still the one line.
    line = [("A", "2.10", "Kerb", "m", 7, 80)]
    assert [s for _, s, _ in _did(monkeypatch, [_row("2.10", "Kerb", "m", 7, 80, 5), _row(2.1, "Kerb", "m", 7, 80, 6)], line)] == ["error", "error"]
    assert _did(monkeypatch, [_row(2.1, "Kerb", "m", 7, 80, 6)], line) == [("A", "add", 6)]


def test_figures_that_cannot_be_costs_are_refused_one_by_one(monkeypatch):
    for bad in ("nan", "inf", 1e12, -5, "abc"):
        got = _did(monkeypatch, [_row("", "PCC M10", "cum", 10, 500, bad), _row("", "PCC M10", "sqm", 5, 60, 50)], ALIKE)
        assert got == [("A", "error", 0), ("C", "add", 50)], bad


def test_a_per_unit_figure_beside_a_whole_line_figure_keeps_both(monkeypatch):
    e = _planned(monkeypatch, [_row("", "PCC M10", "cum", 10, 500, 100, lab_all=5000)], ALIKE)[0]
    assert (e["status"], e["unit"]["MATERIAL"], e["unit"]["LABOUR"]) == ("add", 100, 500)
    assert _did(monkeypatch, [_row("", "PCC M10", "cum", 10, 500, 100, mat_all=9999)], ALIKE) == [("A", "error", 0)], "the two disagree"


def test_the_boq_revised_since_the_download_takes_per_unit_costs_only(monkeypatch):
    line = [("A", "1", "Kerb", "m", 9, 80)]
    assert _did(monkeypatch, [_row("1", "Kerb", "m", 7, 80, 5)], line) == [("A", "add", 5)]
    assert _did(monkeypatch, [_row("1", "Kerb", "m", 7, 80, 0, mat_all=700)], line)[0][1] == "error"


def test_the_whole_sheet_as_downloaded_finds_every_line(tenant):
    """Nothing filled, every line found in what the app itself writes out: none left as a problem."""
    jid, _ = keyed(tenant)
    wb, *_ = download(tenant, jid)
    counts = tenant.post("/api/jobs/%d/budget/upload/preview" % jid, files=as_file(wb)).json()["counts"]
    assert counts == {"add": 0, "kept": 0, "empty": 4, "error": 0}
