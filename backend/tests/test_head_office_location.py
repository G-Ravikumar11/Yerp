"""The head office as a place to clock in, set the way a site's place is (3 Dec 2026): pasted as "17.42, 78.34" or a Google Maps
link, or taken where the person stands, and checked before it is kept."""
import pytest

from test_job_lock import HOME, SITE, clock_in, project, staff_on

HO = (17.4401, 78.3489)            # Gachibowli
SETTINGS = "/api/attendance/settings"


def put(tenant, **body):
    return tenant.put(SETTINGS, json=body)


def got(tenant):
    return tenant.get(SETTINGS).json()


@pytest.mark.parametrize("text", ["17.4401, 78.3489", "17.4401,78.3489", "https://www.google.com/maps/@17.4401,78.3489,17z",
                                  "https://www.google.com/maps?q=17.4401,78.3489", "  17.440100 ,  78.348900 "])
def test_pasted_as_a_site_is_it_is_read(tenant, text):
    assert put(tenant, office_position=text, office_name="  Yalavarti   HO ", geofence_radius=250).status_code == 200
    s = got(tenant)
    assert (s["office_lat"], s["office_lng"], s["office_name"], s["geofence_radius"]) == (17.4401, 78.3489, "Yalavarti HO", 250)
    assert s["office_set"] and s["office_map"] == "https://www.google.com/maps?q=17.4401,78.3489"


@pytest.mark.parametrize("text", ["Gachibowli", "17, 78", "https://maps.app.goo.gl/abc123", "0.000, 0.000", "95.1234, 78.3489"])
def test_what_is_not_a_place_is_refused_and_the_old_one_kept(tenant, text):
    assert put(tenant, office_position="17.4401, 78.3489").status_code == 200
    res = put(tenant, office_position=text)
    assert res.status_code == 400 and "Google Maps" in res.json()["detail"]
    assert (got(tenant)["office_lat"], got(tenant)["office_lng"]) == (17.4401, 78.3489)


def test_emptied_it_is_taken_away(tenant):
    put(tenant, office_position="17.4401, 78.3489")
    assert put(tenant, office_position="").status_code == 200
    s = got(tenant)
    assert not s["office_set"] and s["office_map"] == "" and (s["office_lat"], s["office_lng"]) == (0, 0)


@pytest.mark.parametrize("body, words", [({"office_lat": 91, "office_lng": 78}, "latitude"), ({"office_lat": 17, "office_lng": 181}, "longitude"),
                                         ({"office_lat": 17.44, "office_lng": 0}, "both"), ({"office_lat": "x", "office_lng": 78}, "number"),
                                         ({"geofence_radius": 10}, "radius"), ({"geofence_radius": 9000}, "radius")])
def test_the_numbers_are_checked_too(tenant, body, words):
    res = put(tenant, **body)
    assert res.status_code == 400 and words in res.json()["detail"].lower()


def test_saving_the_other_settings_leaves_the_head_office_where_it_is(tenant):
    put(tenant, office_position="17.4401, 78.3489", geofence_radius=250)
    assert put(tenant, work_start="09:30", grace_minutes=10).status_code == 200
    s = got(tenant)
    assert (s["office_lat"], s["office_lng"], s["geofence_radius"], s["work_start"]) == (17.4401, 78.3489, 250, "09:30")


def test_head_office_staff_clock_in_at_head_office_and_not_at_home(tenant, portal):
    project(tenant, "Tellapur Towers", SITE)
    assert put(tenant, office_position="%s, %s" % HO, geofence_radius=200).status_code == 200
    staff_on(tenant, portal, [])
    res = clock_in(portal, (HO[0] + 0.0005, HO[1]))              # about 55 m from the office door
    assert res.status_code == 200, res.text
    assert res.json()["check_type"] == "office"


def test_away_from_head_office_they_are_told_how_far(tenant, portal):
    put(tenant, office_position="%s, %s" % HO)
    staff_on(tenant, portal, [])
    res = clock_in(portal, HOME)
    assert res.status_code == 403 and "Head Office" in res.json()["detail"]


def test_site_staff_may_also_clock_in_at_head_office(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    put(tenant, office_position="%s, %s" % HO)
    staff_on(tenant, portal, [site])
    assert clock_in(portal, HO).status_code == 200


def test_only_people_who_run_attendance_may_move_it(tenant, portal):
    from conftest import make_employee
    e = make_employee(tenant, permission_role="staff", password="Crew1234")
    tenant.put("/api/employees/%d" % e["id"], json={"status": "active"})
    assert portal.post("/api/employee/auth/login", json={"email": e["email"], "password": "Crew1234"}).status_code == 200
    assert portal.put(SETTINGS, json={"office_position": "%s, %s" % HOME}).status_code in (401, 403)
