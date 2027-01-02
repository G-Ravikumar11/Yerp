"""The FastAPI application object and its start-up and shut-down."""
import asyncio
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import models
from app.db import SessionLocal, engine, ensure_columns, migrate_sqlite
from app.db.migrations import create_missing_tables

from app.core import site_scope  # noqa: F401  (registers the rule that keeps staff to their sites)
from app.core import job_lock  # noqa: F401  (registers the rule that a locked project takes no change)
from app.services import document_authors  # noqa: F401  (registers the writing down of who raised each document)
from app.core.auth import ensure_admin_user, ensure_super_admin
from app.core.config import logger
from app.core.lifecycle import (
    DB_READY,
    _boot_step,
    backfill_entry_codes,
    carry_reorder_levels_into_hub,
    clear_number_grades,
    convert_legacy_holds_all,
    fill_document_names,
)
from app.core.scheduler import SCHEDULER_TICK_SECONDS, scheduler_loop


def _seed_website():
    """Each company's website sections, from the text the site was built with, where it has none yet."""
    from app.services.website_content import seed_all
    with SessionLocal() as db:
        seed_all(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ok = True
    for label, fn in (("create tables", lambda: create_missing_tables(models.Base.metadata, engine)),
                      ("add missing columns", ensure_columns),
                      ("migrate sqlite", migrate_sqlite),
                      ("admin user", ensure_admin_user),
                      ("vendor document names", fill_document_names),
                      ("super admin", ensure_super_admin)):
        ok = _boot_step(label, fn) and ok
    if ok:
        convert_legacy_holds_all()
        _boot_step("number the entries of the measurement book", backfill_entry_codes)
        _boot_step("one reorder level per item, the Store Hub's", carry_reorder_levels_into_hub)
        from app.services.store_defaults import put_on_all
        _boot_step("the materials every store starts with", put_on_all)
        _boot_step("no number taken for a material grade", clear_number_grades)
        from app.services.salary_structure import give_balance_all
        _boot_step("salary parts that add up to the salary", give_balance_all)
        from app.services.payroll import mark_corrected_days_all
        _boot_step("paid days HR has corrected", mark_corrected_days_all)
        from app.services.payroll import december_on_the_new_rules_all
        _boot_step("December 2026 on the new PF rules", december_on_the_new_rules_all)
        from app.services.hr import apply_india_onboarding_all
        _boot_step("onboarding documents", apply_india_onboarding_all)
        _boot_step("the website's first content", _seed_website)
        from app.services.approvals import redraw_waiting_routes_all
        _boot_step("waiting papers in the order project manager, HO QS, HO Coordinator", redraw_waiting_routes_all)
    DB_READY["ok"] = ok
    if ok:
        # Reading the schema's foreign keys is what the first delete after a restart used to wait for.
        from app.services.subcontract_orders import _fk_map

        def warm():
            with SessionLocal() as db:
                _fk_map(db)
        _boot_step("read the schema for deletes", lambda: threading.Thread(target=warm, daemon=True).start())

        def warm_holidays():
            # The festival dates take about a second to work out; done here, nobody's first calendar waits for it.
            from datetime import datetime
            from app.routers.holiday_calendar import holidays_for
            for year in (datetime.now().year, datetime.now().year + 1):
                holidays_for(year)
        _boot_step("work out this year's holidays", lambda: threading.Thread(target=warm_holidays, daemon=True).start())
        if engine.dialect.name == "postgresql":
            # Every round trip to a far-away database counts: a few connections ready for the first screen's requests,
            # and the next one kept warm while the app is in use.
            from app.db.session import keep_warm, open_spare_connections
            _boot_step("open spare database connections", lambda: open_spare_connections(engine))
            _boot_step("keep a database connection warm", lambda: keep_warm(engine))
        DB_READY["error"] = ""
        logger.info("Database initialized successfully")
    else:
        logger.error("Started WITHOUT a working database. %s", DB_READY["error"])

    task = None
    if os.getenv("SCHEDULER_ENABLED", "1") == "1":
        task = asyncio.create_task(scheduler_loop())
        logger.info("Scheduler started, tick every %ss", SCHEDULER_TICK_SECONDS)
    try:
        yield
    finally:
        if task:
            task.cancel()


app = FastAPI(title="Y ERP", lifespan=lifespan)
