"""Advertising finalization on REAL PostgreSQL: migration c7e9a1b3d5f8 upgrades, downgrades, rebuilds exactly
what the models describe and refuses to downgrade over its data; concurrent creates with one draft key
make one campaign (the unique index decides; the losers find the winner, as the endpoint does);
concurrent submissions reserve the budget once; concurrent autosaves with the same version: one wins,
the others conflict. DISPOSABLE local database per test, synthetic rows. Opt-in: RUN_POSTGRES_TESTS=1."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models.advertising_v2 import AdvCampaign, AdvCreditMovement
from app.services import ad_campaigns as camp, ad_finalize as fin, ad_workflow as wf
from tests.integration.test_advertising_workflow_postgres import COMPLETE, _setup
from tests.integration.test_payments_postgres import in_threads, migrate, pg  # noqa: F401
from tests.unit.test_advertising_program import _fund
from tests.unit.test_new_business_model import _user

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(os.getenv("RUN_POSTGRES_TESTS", "").lower() not in ("1", "true", "yes"),
                       reason="Set RUN_POSTGRES_TESTS=1 to run against a local PostgreSQL server"),
]
MIGRATION = "c7e9a1b3d5f8_advertising_finalize.py"


def _columns(engine):
    with engine.connect() as c:
        cols = c.execute(text(
            "select table_name, column_name, data_type, is_nullable from information_schema.columns "
            "where table_schema = 'public' and table_name like 'adv_%' order by 1, 2")).fetchall()
        idx = c.execute(text("select indexname from pg_indexes where tablename like 'adv_%' and "
                             "(indexname like 'ux_adv_%' or indexname like 'ix_adv_media%') order by 1")).fetchall()
        return cols, idx


def _advertiser(Session, credit="50.00"):
    with Session() as db:
        adv = _user(db, f"af-{uuid.uuid4().hex[:6]}@t.com")
        _fund(db, adv, credit)
        db.commit()
        return adv.id


def test_migration_upgrade_downgrade_upgrade_and_refusal_over_its_data(pg):
    engine, Session = pg
    _setup(Session)
    built = _columns(engine)
    migrate(engine, MIGRATION, "downgrade")
    with engine.connect() as c:
        assert c.execute(text("select count(*) from information_schema.columns where table_name = 'adv_campaigns' "
                              "and column_name in ('client_key', 'edit_version', 'objective')")).scalar() == 0
        assert c.execute(text("select to_regclass('adv_media_uploads')")).scalar() is None
    migrate(engine, MIGRATION, "upgrade")
    assert _columns(engine) == built                                  # the migration builds what the models describe
    adv_id = _advertiser(Session)
    with Session() as db:
        from app.models.user import User

        c = camp.create_campaign(db, db.get(User, adv_id), name="Keep", complete=False)
        c.client_key = "keep-key-0001"
        db.commit()
    with pytest.raises(Exception, match="Advertising finalization data exists"):
        migrate(engine, MIGRATION, "downgrade")
    with Session() as db:
        assert db.query(AdvCampaign).filter(AdvCampaign.client_key == "keep-key-0001").count() == 1


def test_concurrent_creates_with_one_draft_key_make_one_campaign(pg):
    engine, Session = pg
    _setup(Session)
    adv_id = _advertiser(Session)
    key = "same-draft-key-01"

    def work(i):
        from app.models.user import User

        with Session() as db:
            found = fin.existing_campaign(db, adv_id, key)
            if found is not None:
                return found.id
            try:
                c = camp.create_campaign(db, db.get(User, adv_id), name=f"Try {i}", complete=False)
                c.client_key = key
                db.flush()
                db.commit()
                return c.id
            except IntegrityError:
                db.rollback()
                return fin.existing_campaign(db, adv_id, key).id

    results = in_threads(8, work)
    assert not [r for r in results if isinstance(r, Exception)], results
    assert len(set(results)) == 1
    with Session() as db:
        assert db.query(AdvCampaign).filter(AdvCampaign.advertiser_user_id == adv_id).count() == 1


def test_concurrent_submissions_reserve_the_budget_once(pg):
    engine, Session = pg
    _setup(Session)
    adv_id = _advertiser(Session, "25.00")
    from app.models.user import User

    with Session() as db:
        c = camp.create_campaign(db, db.get(User, adv_id), name="S", budget="20.00", start_at=datetime.utcnow(),
                                 end_at=datetime.utcnow() + timedelta(days=5), placements=["IN_FEED"])
        wf.create_creative(db, c, dict(COMPLETE), actor_id=adv_id)
        db.commit()
        cid = c.id

    def work(i):
        with Session() as db:
            c = db.query(AdvCampaign).filter(AdvCampaign.id == cid).with_for_update().one()
            camp.submit_campaign(db, db.get(User, adv_id), c)
            db.commit()
            return "ok"

    results = in_threads(6, work)
    assert results.count("ok") == 1, results
    with Session() as db:
        assert camp.credit_balance(db, adv_id) == Decimal("5.00")
        assert db.query(AdvCreditMovement).filter(AdvCreditMovement.idempotency_key == f"campaign:{cid}:allocate").count() == 1


def test_concurrent_autosaves_with_the_same_version_one_wins(pg):
    engine, Session = pg
    _setup(Session)
    adv_id = _advertiser(Session)
    from app.models.user import User

    with Session() as db:
        c = camp.create_campaign(db, db.get(User, adv_id), name="A", complete=False)
        db.commit()
        cid, version = c.id, c.edit_version

    def work(i):
        with Session() as db:
            c = db.query(AdvCampaign).filter(AdvCampaign.id == cid).with_for_update().one()   # as the endpoint
            fin.check_version(c, version)
            camp.update_campaign(db, db.get(User, adv_id), c, {"name": f"Tab {i}"})
            db.commit()
            return c.name

    results = in_threads(5, work)
    wins = [r for r in results if isinstance(r, str)]
    conflicts = [r for r in results if isinstance(r, camp.AdError) and r.code == "EDIT_CONFLICT"]
    assert len(wins) == 1 and len(conflicts) == 4, results
    with Session() as db:
        row = db.get(AdvCampaign, cid)
        assert row.name == wins[0] and row.edit_version == version + 1
