"""Attendance for one site. Its people are those put on it by name and whoever clocked in there; a clock-in belongs to
the site it was made at. "none" is the clock-ins made at no site, and the people put on no site."""
from fastapi import HTTPException

from app import models
from app.constants.projects import JOB_CLOSED_STATUSES
from app.core.auth import owned_or_404

NO_SITE = "none"


def site_label(job):
    return ("%s %s" % (job.number or "", job.name or "")).strip()


def site_list(db, client_id):
    """The sites to choose from, those still running first."""
    jobs = db.query(models.DBJob.id, models.DBJob.number, models.DBJob.name, models.DBJob.status).filter(
        models.DBJob.client_id == client_id).order_by(models.DBJob.number, models.DBJob.id).all()
    rows = [{"id": j.id, "name": site_label(j), "live": (j.status or "") not in JOB_CLOSED_STATUSES} for j in jobs]
    return sorted(rows, key=lambda r: not r["live"])


class Site:
    """The site asked for: `job_id` (None for "at no site") and `posted`, the ids of the people put on it."""

    def __init__(self, db, client_id, job_id):
        self.job_id = job_id
        pairs = db.query(models.DBEmployeeSite.employee_id, models.DBEmployeeSite.job_id).filter(
            models.DBEmployeeSite.client_id == client_id).all()
        if job_id is None:
            placed = {e for e, _ in pairs}
            self.posted = {i for (i,) in db.query(models.DBEmployee.id).filter(models.DBEmployee.client_id == client_id).all()} - placed
        else:
            self.posted = {e for e, j in pairs if j == job_id}

    def records(self, query):
        """Only the clock-ins made here."""
        return query.filter(models.DBAttendance.job_id.is_(None) if self.job_id is None else models.DBAttendance.job_id == self.job_id)

    def here(self, record):
        return (record.job_id or None) == self.job_id


def asked_site(db, client_id, site):
    """?site= as a Site; None when it was not given, which is everybody."""
    site = (site or "").strip().lower()
    if not site:
        return None
    if site == NO_SITE:
        return Site(db, client_id, None)
    if not site.isdigit() or not int(site):
        raise HTTPException(400, "Which site is that?")
    return Site(db, client_id, owned_or_404(db, models.DBJob, client_id, int(site), "Project"))
