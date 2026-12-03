"""Advertising module finalization (2026-12-04): guided-builder support on the server. Idempotent drafts and
creatives (retries never duplicate), autosave edit conflicts, clearing optional values, short legitimate copy,
server-side image resizing with aspect ratio kept, malicious uploads refused, image removal and replacement
tracking, safe orphan cleanup, campaign duplication without money movement, automated pre-review that never
approves, extended display statuses, one-time low-budget notice, cancellation notice only when funded,
"in campaigns" credit counting only funded budgets, CSV export owner-only, admin filters, and the signed-in
member's profile country used for country targeting when no geo header exists. SYNTHETIC data only."""
from __future__ import annotations

import io
import os
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.models.accounting import AuditTrail
from app.models.advertising_v2 import AdvCampaign, AdvCreative, AdvCreditMovement, AdvMediaUpload
from app.services import ad_campaigns as camp, ad_finalize as fin, ad_workflow as wf
from tests.unit.test_advertising_program import T0, _configure, _fund
from tests.unit.test_advertising_workflow import COMPLETE, _admin, _draft_campaign, _kenya, _live
from tests.unit.test_new_business_model import _user, world  # noqa: F401  (fixtures)

pytestmark = pytest.mark.unit
D = Decimal
BASE = "/api/v1/advertising/advertiser"


def _bearer(user):
    from tests.unit.test_admin_security_hardening import bearer

    return bearer(user)


def _img(w, h, fmt="PNG", color=(10, 120, 200)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture()
def media_dir(tmp_path, monkeypatch):
    """Uploads land in a temporary folder (no real media root is touched)."""
    from app.core import storage

    async def fake_store(file, user_id):
        content = await file.read()
        meta = storage.validate_media_content(file.filename or "", file.content_type or "", content)
        name = f"{uuid.uuid4()}{meta['extension']}"
        os.makedirs(tmp_path / str(user_id), exist_ok=True)
        (tmp_path / str(user_id) / name).write_bytes(content)
        return {"url": f"/api/v1/media/file/{user_id}/{name}", "path": str(tmp_path / str(user_id) / name),
                "metadata": {**meta, "file_size": len(content)}}

    monkeypatch.setattr("app.core.storage.store_media", fake_store)
    monkeypatch.setattr("app.core.storage.media_storage_roots", lambda: [str(tmp_path)])
    return tmp_path


# ---------------------------------------------------------------- idempotency and autosave

def test_retried_create_returns_the_same_draft_and_creative(world, client):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-idem@t.com")
    db.commit()
    h = _bearer(adv)
    body = {"name": "Spring sale", "client_key": "draft-key-0001", "objective": "website_traffic"}
    a = client.post(f"{BASE}/campaigns", json=body, headers=h)
    b = client.post(f"{BASE}/campaigns", json=body, headers=h)               # double click / retry
    assert a.status_code == 200 and b.status_code == 200, (a.text, b.text)
    assert a.json()["id"] == b.json()["id"] and a.json()["objective"] == "WEBSITE_TRAFFIC"
    assert db.query(AdvCampaign).filter(AdvCampaign.advertiser_user_id == adv.id).count() == 1
    cid = a.json()["id"]
    c1 = client.post(f"{BASE}/campaigns/{cid}/creatives", json={"headline": "Hi", "client_key": "creative-key-01"},
                     headers=h)
    c2 = client.post(f"{BASE}/campaigns/{cid}/creatives", json={"headline": "Hi", "client_key": "creative-key-01"},
                     headers=h)
    assert c1.json()["id"] == c2.json()["id"]
    assert db.query(AdvCreative).filter(AdvCreative.campaign_id == cid).count() == 1
    other = _user(db, "fin-idem-o@t.com")
    db.commit()
    r = client.post(f"{BASE}/campaigns", json=body, headers=_bearer(other))  # keys are per advertiser
    assert r.status_code == 200 and r.json()["id"] != cid
    bad = client.post(f"{BASE}/campaigns", json={"name": "x", "client_key": "bad key!"}, headers=h)
    assert bad.status_code == 400
    assert client.post(f"{BASE}/campaigns", json={"name": "x", "objective": "MEMBER_ACQUISITION"},
                       headers=h).status_code == 400                        # not deliverable: not offered


def test_autosave_conflicts_are_refused_and_versions_advance(world, client):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-ver@t.com")
    db.commit()
    h = _bearer(adv)
    cid = client.post(f"{BASE}/campaigns", json={"name": "V"}, headers=h).json()["id"]
    v0 = client.get(f"{BASE}/campaigns/{cid}", headers=h).json()["edit_version"]
    r = client.patch(f"{BASE}/campaigns/{cid}", json={"name": "Tab A", "expected_version": v0}, headers=h)
    assert r.status_code == 200 and r.json()["edit_version"] == v0 + 1
    stale = client.patch(f"{BASE}/campaigns/{cid}", json={"name": "Tab B", "expected_version": v0}, headers=h)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "EDIT_CONFLICT"
    assert client.get(f"{BASE}/campaigns/{cid}", headers=h).json()["name"] == "Tab A"   # nothing overwritten
    crid = client.post(f"{BASE}/campaigns/{cid}/creatives", json={"headline": "One"}, headers=h).json()["id"]
    cv = client.get(f"{BASE}/campaigns/{cid}", headers=h).json()["creatives"][0]["edit_version"]
    assert client.patch(f"{BASE}/campaigns/{cid}/creatives/{crid}", json={"headline": "Two", "expected_version": cv},
                        headers=h).status_code == 200
    r = client.patch(f"{BASE}/campaigns/{cid}/creatives/{crid}", json={"headline": "Three", "expected_version": cv},
                     headers=h)
    assert r.status_code == 409


def test_daily_limit_and_end_date_can_be_cleared_explicitly(world, client):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-clear@t.com")
    db.commit()
    h = _bearer(adv)
    cid = client.post(f"{BASE}/campaigns", json={"name": "C", "budget": "20.00", "daily_cap": "5.00",
                                                   "end_at": "2027-06-01T00:00:00", "timezone": "UTC"},
                      headers=h).json()["id"]
    r = client.patch(f"{BASE}/campaigns/{cid}", json={"daily_cap": None}, headers=h)   # null = unchanged
    assert r.json()["daily_cap"] == "5.00"
    r = client.patch(f"{BASE}/campaigns/{cid}", json={"clear": ["daily_cap", "end_at"]}, headers=h)
    assert r.status_code == 200 and r.json()["daily_cap"] is None and r.json()["end_at"] is None


def test_short_legitimate_copy_is_accepted(world):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-short@t.com")
    c = _draft_campaign(db, adv)
    cr = wf.create_creative(db, c, {**COMPLETE, "headline": "Go", "body": "Hi", "display_name": "A"},
                            actor_id=adv.id, draft=False)
    assert cr.review_status == "PENDING" and cr.headline == "Go" and cr.body == "Hi"


# ---------------------------------------------------------------- images

def test_large_image_is_resized_without_distortion_and_survives_reload(world, client, media_dir):
    db = world
    _configure(db, "0.50")
    adv, other = _user(db, "fin-img@t.com"), _user(db, "fin-img-o@t.com")
    c = _draft_campaign(db, adv)
    cr = wf.create_creative(db, c, {"headline": "Pic"}, actor_id=adv.id)
    db.commit()
    url = f"{BASE}/campaigns/{c.id}/creatives/{cr.id}/image"
    big = _img(3000, 2400, "JPEG")
    assert client.post(url, files={"file": ("p.jpg", big, "image/jpeg")}, headers=_bearer(other)).status_code == 404
    r = client.post(url, files={"file": ("p.jpg", big, "image/jpeg")}, headers=_bearer(adv))
    assert r.status_code == 200, r.text
    img = r.json()["image"]
    assert (img["width"], img["height"]) == (2000, 1600)                     # 5:4 kept, longest side 2000
    first = r.json()["image_url"]
    again = client.get(f"{BASE}/campaigns/{c.id}", headers=_bearer(adv)).json()["creatives"][0]
    assert again["image_url"] == first                                       # draft keeps its image
    r2 = client.post(url, files={"file": ("q.png", _img(1200, 1200), "image/png")}, headers=_bearer(adv))
    assert r2.status_code == 200 and r2.json()["image_url"] != first
    rows = db.query(AdvMediaUpload).filter(AdvMediaUpload.creative_id == cr.id).order_by(AdvMediaUpload.id).all()
    assert [r.released_at is not None for r in rows] == [True, False]       # the replaced file is released
    small = _img(1000, 1000)
    assert fin.normalize_image(small, "image/png")[1]["resized"] is False    # never upscaled


def test_an_accepted_upload_is_never_refused_later_for_its_stored_size(world, client, media_dir):
    """A detailed PNG under the 8 MB upload limit but over the 5 MB stored limit is stored as WebP (same
    pixels and transparency, smaller file) instead of failing after the upload."""
    import io
    import os as _os

    from PIL import Image

    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-big-png@t.com")
    c = _draft_campaign(db, adv)
    cr = wf.create_creative(db, c, {"headline": "Noise"}, actor_id=adv.id)
    db.commit()
    noisy = Image.frombytes("RGBA", (1500, 1200), _os.urandom(1500 * 1200 * 4))
    buf = io.BytesIO()
    noisy.save(buf, format="PNG")
    content = buf.getvalue()
    assert camp.CREATIVE_IMAGE_MAX_BYTES < len(content) <= fin.UPLOAD_MAX_BYTES
    r = client.post(f"{BASE}/campaigns/{c.id}/creatives/{cr.id}/image",
                    files={"file": ("n.png", content, "image/png")}, headers=_bearer(adv))
    assert r.status_code == 200, r.text
    img = r.json()["image"]
    assert img["mime"] == "image/webp" and (img["width"], img["height"]) == (1500, 1200)
    assert img["bytes"] <= camp.CREATIVE_IMAGE_MAX_BYTES
    data, dims = fin.normalize_image(content, "image/png", camp.CREATIVE_IMAGE_MAX_BYTES)
    assert Image.open(io.BytesIO(data)).mode == "RGBA" and dims["content_type"] == "image/webp"


@pytest.mark.parametrize("name,content,ctype", [
    ("shell.png", b"<?php system($_GET['c']); ?>", "image/png"),
    ("x.png", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/png"),
    ("x.jpg", None, "image/jpeg"),                                           # PNG bytes with a .jpg name
    ("x.gif", b"GIF89a" + b"\x00" * 40, "image/gif"),
])
def test_malicious_or_mislabelled_uploads_are_refused(world, client, media_dir, name, content, ctype):
    db = world
    _configure(db, "0.50")
    adv = _user(db, f"fin-mal-{uuid.uuid4().hex[:4]}@t.com")
    c = _draft_campaign(db, adv)
    cr = wf.create_creative(db, c, {"headline": "Pic"}, actor_id=adv.id)
    db.commit()
    r = client.post(f"{BASE}/campaigns/{c.id}/creatives/{cr.id}/image",
                    files={"file": (name, content if content is not None else _img(800, 800), ctype)},
                    headers=_bearer(adv))
    assert r.status_code == 400, r.text
    assert db.query(AdvMediaUpload).count() == 0


def test_image_can_be_removed_from_a_draft_but_not_from_an_approved_creative(world, client, media_dir):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-rm@t.com")
    c = _draft_campaign(db, adv)
    cr = wf.create_creative(db, c, {"headline": "Pic"}, actor_id=adv.id)
    db.commit()
    h = _bearer(adv)
    client.post(f"{BASE}/campaigns/{c.id}/creatives/{cr.id}/image",
                files={"file": ("p.png", _img(1200, 1200), "image/png")}, headers=h)
    r = client.delete(f"{BASE}/campaigns/{c.id}/creatives/{cr.id}/image", headers=h)
    assert r.status_code == 200 and r.json()["image_url"] is None
    assert db.query(AdvMediaUpload).filter(AdvMediaUpload.released_at.is_(None)).count() == 0
    _fund(db, adv, "50.00")
    live, approved = _live(db, adv)
    db.commit()
    r = client.delete(f"{BASE}/campaigns/{live.id}/creatives/{approved.id}/image", headers=h)
    assert r.status_code == 409


def test_orphan_cleanup_deletes_only_released_unreferenced_ad_files_after_the_grace_period(world, client, media_dir):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-orphan@t.com")
    c = _draft_campaign(db, adv)
    cr = wf.create_creative(db, c, {"headline": "Pic"}, actor_id=adv.id)
    db.commit()
    h = _bearer(adv)
    url = f"{BASE}/campaigns/{c.id}/creatives/{cr.id}/image"
    old = client.post(url, files={"file": ("a.png", _img(900, 900), "image/png")}, headers=h).json()["image_url"]
    client.post(url, files={"file": ("b.png", _img(900, 900, color=(1, 2, 3)), "image/png")}, headers=h)
    old_path = media_dir / str(adv.id) / old.rsplit("/", 1)[1]
    assert old_path.exists()
    assert fin.cleanup_orphan_media(db)["candidates"] == 0                   # still inside the grace period
    later = datetime.utcnow() + timedelta(days=fin.MEDIA_GRACE_DAYS + 1)
    dry = fin.cleanup_orphan_media(db, now=later)
    assert dry["dry_run"] and dry["candidates"] == 1 and old_path.exists()   # dry run deletes nothing
    # A duplicate campaign that still references the old file keeps it.
    other = AdvCreative(campaign_id=c.id, review_status="DRAFT", destination_url="", image_url=old)
    db.add(other)
    db.flush()
    assert fin.cleanup_orphan_media(db, now=later, dry_run=False)["deleted"] == 0 and old_path.exists()
    db.delete(other)
    db.flush()
    done = fin.cleanup_orphan_media(db, now=later, dry_run=False)
    assert done["deleted"] == 1 and not old_path.exists()
    current = db.query(AdvCreative).get(cr.id).image_url
    assert (media_dir / str(adv.id) / current.rsplit("/", 1)[1]).exists()   # the current file is untouched


# ---------------------------------------------------------------- duplication

def test_duplicate_makes_a_draft_without_moving_money(world, client):
    db = world
    _configure(db, "0.50")
    adv, other = _user(db, "fin-dup@t.com"), _user(db, "fin-dup-o@t.com")
    _fund(db, adv, "50.00")
    c, _cr = _live(db, adv)
    db.commit()
    movements = db.query(AdvCreditMovement).count()
    credit = camp.credit_balance(db, adv.id)
    assert client.post(f"{BASE}/campaigns/{c.id}/duplicate", json={}, headers=_bearer(other)).status_code == 404
    r = client.post(f"{BASE}/campaigns/{c.id}/duplicate", json={"client_key": "dup-key-0001"}, headers=_bearer(adv))
    r2 = client.post(f"{BASE}/campaigns/{c.id}/duplicate", json={"client_key": "dup-key-0001"}, headers=_bearer(adv))
    assert r.status_code == 200 and r.json()["id"] == r2.json()["id"]
    copy = r.json()
    assert copy["status"] == "DRAFT" and copy["funding"] == "NOT_FUNDED" and copy["name"].endswith("(copy)")
    assert [x["review_status"] for x in copy["creatives"]] == ["DRAFT"]
    assert copy["creatives"][0]["headline"] == COMPLETE["headline"]
    assert db.query(AdvCreditMovement).count() == movements and camp.credit_balance(db, adv.id) == credit


# ---------------------------------------------------------------- automated pre-review

def test_pre_review_flags_risky_ads_and_never_approves(world, client):
    from tests.unit.test_super_admin import superadmin

    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-ai@t.com")
    _fund(db, adv, "50.00")
    c = _draft_campaign(db, adv, start_at=datetime.utcnow(), end_at=datetime.utcnow() + timedelta(days=10))
    cr = wf.create_creative(db, c, {**COMPLETE, "body": "Guaranteed income, double your money!",
                                    "destination_url": "https://bit.ly/abc"}, actor_id=adv.id)
    camp.submit_campaign(db, adv, c)
    assert cr.review_status == "PENDING" and c.status == "PENDING_REVIEW"     # still waits for a person
    review = cr.auto_review
    assert review["status"] == "FLAGGED"
    details = {x["detail"] for x in review["checks"]}
    assert {"Guaranteed income or returns", "Promise to multiply money",
            "Link shortener hides the real destination"} <= details
    clean = wf.create_creative(db, c, dict(COMPLETE), actor_id=adv.id, draft=False)
    assert clean.auto_review["status"] == "CLEAR"                             # text-only: nothing to moderate
    clean.image_url = f"/api/v1/media/file/{adv.id}/{uuid.uuid4()}.png"
    wf._pre_review(clean)
    assert clean.auto_review["status"] == "MANUAL_ONLY"                       # moderation not configured
    boss = superadmin(db, "boss-fin")
    db.commit()
    rows = client.get("/api/v1/admin/advertising/campaigns", params={"needs_review": True},
                      headers=_bearer(boss)).json()["campaigns"]
    mine = next(x for x in rows if x["id"] == c.id)
    assert mine["creatives"][0]["auto_review"]["status"] == "FLAGGED"
    assert all(x["status"] in ("PENDING_REVIEW",) or x["id"] != c.id for x in rows)


@pytest.mark.parametrize("url,flag", [
    ("https://myhigh5-login.example/", "Look-alike of the MyHigh5 domain"),
    ("https://xn--myhgh5-9ua.com/", "Internationalized (punycode) domain"),
    ("https://shop.example/wallet/connect", "Destination looks like a log-in or wallet page"),
    ("https://shop.example:8443/", "Non-standard port"),
])
def test_destination_risk_checks(url, flag):
    assert flag in {x["detail"] for x in fin._destination_findings(url)}


def test_ordinary_ads_pass_the_text_checks():
    assert fin._text_findings("Fresh coffee roasted this morning. Visit our shop in Nairobi.") == []
    assert fin._destination_findings("https://www.acme.example/coffee?utm=1") == []


# ---------------------------------------------------------------- statuses, notices, credit

def test_display_status_awaiting_funds_and_budget_exhausted(world):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-st@t.com")
    c = _draft_campaign(db, adv, budget="20.00")
    assert fin.display_status(db, c) == "AWAITING_FUNDS"
    _fund(db, adv, "20.00")
    assert fin.display_status(db, c) == "DRAFT"
    c.status, c.completion_reason = "COMPLETED", "BUDGET_EXHAUSTED"
    assert fin.display_status(db, c) == "BUDGET_EXHAUSTED"


def test_budget_low_notice_is_sent_once(world, monkeypatch):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-low@t.com")
    _fund(db, adv, "50.00")
    c, _ = _live(db, adv, budget="10.00")
    sent = []
    monkeypatch.setattr(camp, "notify", lambda db_, campaign, kind: sent.append((campaign.id, kind)) or True)
    assert fin.notify_budget_low(db) == 0
    c.spent = D("8.10")
    db.flush()
    assert fin.notify_budget_low(db) == 1 and fin.notify_budget_low(db) == 0
    assert sent == [(c.id, "BUDGET_LOW")]
    assert db.query(AuditTrail).filter(AuditTrail.record_id == c.id, AuditTrail.action == "BUDGET_LOW").count() == 1


def test_cancel_notice_only_for_funded_campaigns_and_credit_returns(world, monkeypatch):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-cancel@t.com")
    _fund(db, adv, "30.00")
    kinds = []
    monkeypatch.setattr(camp, "notify", lambda db_, campaign, kind: kinds.append(kind) or True)
    draft = _draft_campaign(db, adv)
    camp.cancel_campaign(db, adv, draft)
    assert kinds == []
    c = _draft_campaign(db, adv, start_at=datetime.utcnow(), end_at=datetime.utcnow() + timedelta(days=5))
    wf.create_creative(db, c, dict(COMPLETE), actor_id=adv.id, draft=False)
    camp.submit_campaign(db, adv, c)
    assert camp.credit_balance(db, adv.id) == D("20.00")
    camp.cancel_campaign(db, adv, c)
    assert kinds[-1] == "CANCELLED" and camp.credit_balance(db, adv.id) == D("30.00")


def test_overview_counts_only_funded_budgets_in_campaigns(world, client):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-ov@t.com")
    _fund(db, adv, "40.00")
    _draft_campaign(db, adv, budget="25.00")                                 # a draft reserves nothing
    _live(db, adv, budget="10.00")
    db.commit()
    ov = client.get(f"{BASE}/overview", headers=_bearer(adv)).json()
    assert ov["available_credit"] == "30.00" and ov["credit_in_campaigns"] == "10.00"


def test_double_submit_reserves_the_budget_once(world, client):
    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-dbl@t.com")
    _fund(db, adv, "20.00")
    c = _draft_campaign(db, adv, start_at=datetime.utcnow(), end_at=datetime.utcnow() + timedelta(days=5))
    wf.create_creative(db, c, dict(COMPLETE), actor_id=adv.id)               # a complete DRAFT creative
    db.commit()
    h = _bearer(adv)
    a = client.post(f"{BASE}/campaigns/{c.id}/submit", headers=h)
    b = client.post(f"{BASE}/campaigns/{c.id}/submit", headers=h)
    assert a.status_code == 200 and a.json()["status"] == "PENDING_REVIEW"
    assert b.status_code == 409
    assert camp.credit_balance(db, adv.id) == D("10.00")
    assert a.json()["creatives"][0]["review_status"] == "PENDING"


# ---------------------------------------------------------------- reports, admin, targeting

def test_csv_export_is_owner_only(world, client):
    db = world
    _configure(db, "0.50")
    adv, other = _user(db, "fin-csv@t.com"), _user(db, "fin-csv-o@t.com")
    c = _draft_campaign(db, adv)
    db.commit()
    r = client.get(f"{BASE}/campaigns/{c.id}/report.csv", headers=_bearer(adv))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.startswith("day_utc,creative_id,placement")
    assert client.get(f"{BASE}/campaigns/{c.id}/report.csv", headers=_bearer(other)).status_code == 404
    assert client.get(f"{BASE}/campaigns/{c.id}", headers=_bearer(other)).status_code == 404


def test_admin_campaign_filters(world, client):
    from tests.unit.test_super_admin import superadmin

    db = world
    _configure(db, "0.50")
    adv = _user(db, "fin-adm@t.com")
    a = _draft_campaign(db, adv, name="Coffee launch")
    b = _draft_campaign(db, adv, name="Tea launch")
    boss = superadmin(db, "boss-fin2")
    db.commit()
    h = _bearer(boss)
    names = {x["name"] for x in client.get("/api/v1/admin/advertising/campaigns", params={"q": "coffee"},
                                           headers=h).json()["campaigns"]}
    assert names == {"Coffee launch"}
    ids = {x["id"] for x in client.get("/api/v1/admin/advertising/campaigns", params={"q": str(b.id)},
                                       headers=h).json()["campaigns"]}
    assert b.id in ids and a.id not in ids
    assert client.get("/api/v1/admin/advertising/campaigns", headers=_bearer(adv)).status_code in (401, 403)


def test_catalog_lists_objectives_country_groups_and_upload_rules(world, client):
    db = world
    _configure(db, "0.50")
    _kenya(db)
    adv = _user(db, "fin-cat@t.com")
    db.commit()
    cat = client.get(f"{BASE}/catalog", headers=_bearer(adv)).json()
    assert {o["code"] for o in cat["objectives"]} == {"WEBSITE_TRAFFIC", "PRODUCT_PROMOTION", "BRAND_AWARENESS"}
    africa = next(g for g in cat["country_groups"] if g["name"].startswith("Africa-"))
    assert africa["countries"] == ["KE", "UG"] and africa["regions"][0]["countries"] == ["KE", "UG"]
    assert cat["upload_rules"]["max_bytes"] == 8 * 1024 * 1024 and cat["upload_rules"]["stored_max_side"] == 2000


def test_country_targeting_uses_the_signed_in_members_profile_country(world, client, monkeypatch):
    from app.models.geography import Country

    db = world
    _configure(db, "0.50")
    _kenya(db)
    adv = _user(db, "fin-geo@t.com")
    _fund(db, adv, "50.00")
    c, _ = _live(db, adv, start_at=datetime.utcnow() - timedelta(hours=1),
                 end_at=datetime.utcnow() + timedelta(days=5), targeting={"countries_mode": "LIST", "countries": ["KE"]})
    viewer = _user(db, "fin-geo-v@t.com")
    viewer.country_id = db.query(Country.id).filter(Country.code == "KE").scalar()
    db.commit()
    monkeypatch.setattr("app.services.interaction_safety.ad_eligibility",
                        lambda db_, user: {"myhigh5_ads": True, "adsense": False})
    body = {"page_type": "FEED", "slot_kind": "IN_FEED", "slot_key": "k1"}
    ua = {"user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0 Safari/537.36"}
    anon = client.post("/api/v1/ads/decide", json=body, headers=ua).json()
    assert not anon.get("fill") or anon.get("campaign_id") != c.id           # unknown country: not targeted
    member = client.post("/api/v1/ads/decide", json=body, headers={**ua, **_bearer(viewer)}).json()
    assert member.get("fill") and member["creative"]["headline"] == COMPLETE["headline"], member
