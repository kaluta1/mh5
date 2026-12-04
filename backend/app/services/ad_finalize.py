"""Advertising module finalization (2026-12-04): what the guided campaign builder needs on top of the
campaign/creative workflow (ad_workflow) without changing prices, billing, sharing or approval rules.

* Idempotent drafts: a retried "create" (double click, lost connection, refresh) returns the draft the
  first attempt made (client_key, unique per advertiser / per campaign).
* Autosave conflicts: every campaign / creative edit bumps edit_version; an edit that names an older
  version is refused (EDIT_CONFLICT) instead of silently overwriting another tab or device.
* Images: resized (longest side at most 2,000 px, never upscaled, aspect ratio kept) and re-compressed on
  the server, so a large phone photo is accepted and stored small. Content is verified by the media store.
* Automated pre-review: deterministic checks of copy and destination plus the image moderation service
  when it is configured. The result is shown to the administrator; it NEVER approves anything, and when a
  check cannot run the creative is marked for manual review.
* Media tracking and a safe orphan cleanup (only advertising files, only when no creative references
  them, only after a grace period, only when switched on).
* Campaign duplication, the low-budget notice and the extended display status.
"""
from __future__ import annotations

import io
import logging
import re
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Optional
from urllib.parse import urlsplit

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.advertising_v2 import AdvCampaign, AdvCreative, AdvMediaUpload
from app.services import ad_campaigns as camp
from app.services.ad_campaigns import AdError

logger = logging.getLogger(__name__)

# Objectives the CPM image ad actually delivers: a sponsored card with a link to the advertiser's site.
# Member acquisition (lead forms) is not offered while the lead package is NOT READY.
OBJECTIVES = {
    "WEBSITE_TRAFFIC": "Website traffic",
    "PRODUCT_PROMOTION": "Product promotion",
    "BRAND_AWARENESS": "Brand awareness",
}
IMAGE_MAX_SIDE = 2000
UPLOAD_MAX_BYTES = 8 * 1024 * 1024          # what the advertiser may send (the media store's image cap)
CLIENT_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
MEDIA_GRACE_DAYS = 7
BUDGET_LOW_PERCENT = Decimal("80")


# ---------------------------------------------------------------- keys, versions, objective

def check_client_key(value: Optional[str]) -> Optional[str]:
    if value in (None, ""):
        return None
    value = str(value).strip()
    if not CLIENT_KEY.fullmatch(value):
        raise AdError("INVALID_CLIENT_KEY", "Invalid draft key", 400)
    return value


def check_objective(value: Optional[str]) -> Optional[str]:
    if value in (None, ""):
        return None
    code = str(value).strip().upper()
    if code not in OBJECTIVES:
        raise AdError("INVALID_OBJECTIVE", "Choose an objective from the list", 400)
    return code


def check_version(row, expected: Optional[int]) -> None:
    """Optimistic concurrency: refuse an edit made from an older copy (None = caller did not ask)."""
    if expected is None:
        return
    if int(row.edit_version or 0) != int(expected):
        raise AdError("EDIT_CONFLICT", "This was changed in another window or device. Reload to see the latest "
                                       "version before saving again.", 409)


def bump(row) -> None:
    row.edit_version = int(row.edit_version or 0) + 1


def existing_campaign(db: Session, user_id: int, client_key: Optional[str]) -> Optional[AdvCampaign]:
    if not client_key:
        return None
    return (db.query(AdvCampaign)
            .filter(AdvCampaign.advertiser_user_id == user_id, AdvCampaign.client_key == client_key).first())


def existing_creative(db: Session, campaign_id: int, client_key: Optional[str]) -> Optional[AdvCreative]:
    if not client_key:
        return None
    return (db.query(AdvCreative)
            .filter(AdvCreative.campaign_id == campaign_id, AdvCreative.client_key == client_key).first())


# ---------------------------------------------------------------- images

def normalize_image(content: bytes, content_type: str, max_bytes: Optional[int] = None) -> tuple[bytes, dict]:
    """Downscale (never upscale) so the longest side is at most IMAGE_MAX_SIDE, keep the aspect ratio, apply
    the EXIF orientation, and re-encode in the same format (JPEG/WebP quality 86, PNG optimized). The result
    is kept only when it is smaller or the image had to be resized. When `max_bytes` is given and the image
    is still larger, JPEG/WebP quality is lowered step by step (not below 60) and a PNG is re-encoded as WebP
    (transparency kept), so an accepted upload is not refused later for its stored size.
    Returns (bytes, {width, height, resized, content_type})."""
    from PIL import Image, ImageOps

    fmt = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}.get(content_type)
    if fmt is None:
        raise AdError("INVALID_IMAGE", "Use a JPG, PNG or WebP image", 400)

    def encode(image, fmt_: str, quality: int = 86) -> bytes:
        out = io.BytesIO()
        if fmt_ == "PNG":
            image.save(out, format="PNG", optimize=True)
        elif fmt_ == "JPEG":
            image.save(out, format="JPEG", quality=quality, optimize=True)
        else:
            image.save(out, format="WEBP", quality=quality, method=4)
        return out.getvalue()

    with Image.open(io.BytesIO(content)) as img:
        img.load()
        oriented = ImageOps.exif_transpose(img)
        w, h = oriented.size
        resized = max(w, h) > IMAGE_MAX_SIDE
        if resized:
            scale = IMAGE_MAX_SIDE / float(max(w, h))
            oriented = oriented.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        if fmt == "JPEG" and oriented.mode not in ("RGB", "L"):
            oriented = oriented.convert("RGB")
        data = encode(oriented, fmt)
        size = oriented.size
        out_type = content_type
        if not resized and len(data) >= len(content):
            data = content                                          # the original, as uploaded
            size = img.size
        if max_bytes and len(data) > max_bytes:
            if fmt == "PNG":
                fmt, out_type = "WEBP", "image/webp"
                if oriented.mode not in ("RGB", "RGBA"):
                    oriented = oriented.convert("RGBA" if "A" in oriented.getbands() or "transparency" in oriented.info else "RGB")
            for quality in (86, 78, 70, 60):
                data = encode(oriented, fmt, quality)
                if len(data) <= max_bytes:
                    break
            resized, size = True, oriented.size
    return data, {"width": size[0], "height": size[1], "resized": resized, "content_type": out_type}


# ---------------------------------------------------------------- media tracking and cleanup

def record_upload(db: Session, *, user_id: int, campaign_id: int, creative: AdvCreative, kind: str, url: str,
                  size: Optional[int]) -> None:
    """Record a stored advertising file and release the creative's previous file of the same kind."""
    db.query(AdvMediaUpload).filter(AdvMediaUpload.creative_id == creative.id, AdvMediaUpload.kind == kind,
                                    AdvMediaUpload.released_at.is_(None), AdvMediaUpload.url != url) \
        .update({AdvMediaUpload.released_at: datetime.utcnow()}, synchronize_session=False)
    db.add(AdvMediaUpload(user_id=user_id, campaign_id=campaign_id, creative_id=creative.id, kind=kind, url=url,
                          bytes=size))


def release_media(db: Session, creative: AdvCreative, kind: str) -> None:
    db.query(AdvMediaUpload).filter(AdvMediaUpload.creative_id == creative.id, AdvMediaUpload.kind == kind,
                                    AdvMediaUpload.released_at.is_(None)) \
        .update({AdvMediaUpload.released_at: datetime.utcnow()}, synchronize_session=False)


def _referenced(db: Session, url: str) -> bool:
    return db.query(AdvCreative.id).filter(or_(AdvCreative.image_url == url, AdvCreative.video_url == url,
                                               AdvCreative.video_poster_url == url)).first() is not None


# Audit actions that mean a creative version left the advertiser's private draft: it was sent to review,
# reviewed, revised from an approved version or archived after serving.
_EVIDENCE_ACTIONS = ("SUBMIT", "REVIEW", "ARCHIVE", "REVISION")


def _is_evidence(db: Session, url: str) -> bool:
    """True when the file is (or may be) evidence and must be kept forever, whatever the creative's later
    status: a creative version that ever carried it was served or billed (serve decisions, impression
    events and charges hang off the decision), was submitted for or received a review, or any advertising
    audit record names the file. Only a never-served, never-reviewed draft's replaced file is deletable."""
    from sqlalchemy import String, cast

    from app.models.accounting import AuditTrail
    from app.models.advertising_v2 import AdvServeDecision

    creative_ids = {cid for (cid,) in db.query(AdvMediaUpload.creative_id)
                    .filter(AdvMediaUpload.url == url, AdvMediaUpload.creative_id.isnot(None)).all()}
    if creative_ids:
        if db.query(AdvServeDecision.id).filter(AdvServeDecision.creative_id.in_(creative_ids)).first():
            return True                                     # served / billed
        if db.query(AdvCreative.id).filter(AdvCreative.id.in_(creative_ids),
                                           or_(AdvCreative.review_status != "DRAFT",
                                               AdvCreative.reviewed_at.isnot(None),
                                               AdvCreative.supersedes_creative_id.isnot(None))).first():
            return True                                     # in or through review, or a revision
        if db.query(AuditTrail.id).filter(AuditTrail.table_name == "adv_creatives",
                                          AuditTrail.record_id.in_(creative_ids),
                                          AuditTrail.action.in_(_EVIDENCE_ACTIONS)).first():
            return True                                     # a review record (the creative is a draft again)
    return db.query(AuditTrail.id).filter(AuditTrail.table_name.like("adv!_%", escape="!"),
                                          or_(cast(AuditTrail.new_values, String).contains(url, autoescape=True),
                                              cast(AuditTrail.old_values, String).contains(url, autoescape=True))).first() is not None


def _delete_stored_file(user_id: int, url: str) -> bool:
    """Delete one advertiser upload from local storage and S3. Only the uploader's own media path is accepted."""
    from app.core import storage
    from app.core.config import settings

    m = re.fullmatch(r"/api/v1/media/file/(\d+)/([0-9a-f-]{36}\.(?:jpg|png|webp|gif|mp4))", url or "")
    if not m or int(m.group(1)) != int(user_id):
        return False
    filename = m.group(2)
    removed = False
    for root in storage.media_storage_roots():
        path = storage.os.path.join(root, str(user_id), filename)
        try:
            if storage.os.path.isfile(path):
                storage.os.remove(path)
                removed = True
        except OSError as exc:
            logger.warning("Could not delete orphan ad media %s: %s", path, exc)
    if settings.STORAGE_TYPE == "s3":
        bucket = (settings.S3_BUCKET_NAME or settings.AWS_S3_BUCKET or "").strip()
        if bucket:
            try:
                storage._s3_client().delete_object(Bucket=bucket, Key=storage.media_s3_key(user_id, filename))
                removed = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not delete orphan ad media from S3: %s", type(exc).__name__)
    return removed


def cleanup_orphan_media(db: Session, *, now: Optional[datetime] = None, dry_run: bool = True,
                         limit: int = 200) -> dict:
    """Files released more than MEDIA_GRACE_DAYS ago that no creative references (any campaign, any
    status, including archived versions kept for history) and that are not evidence (_is_evidence: served,
    billed, reviewed or named in an audit record). dry_run only reports."""
    now = now or datetime.utcnow()
    rows = (db.query(AdvMediaUpload)
            .filter(AdvMediaUpload.released_at.isnot(None), AdvMediaUpload.deleted_at.is_(None),
                    AdvMediaUpload.released_at <= now - timedelta(days=MEDIA_GRACE_DAYS))
            .order_by(AdvMediaUpload.id.asc()).limit(limit).all())
    candidates, deleted = [], 0
    for row in rows:
        if _referenced(db, row.url) or _is_evidence(db, row.url):
            continue
        if db.query(AdvMediaUpload.id).filter(AdvMediaUpload.url == row.url, AdvMediaUpload.released_at.is_(None),
                                              AdvMediaUpload.id != row.id).first():
            continue                                    # the same file is current elsewhere (duplicate)
        candidates.append({"id": row.id, "url": row.url, "bytes": row.bytes})
        if not dry_run:
            _delete_stored_file(row.user_id, row.url)
            row.deleted_at = now
            deleted += 1
    if not dry_run:
        db.flush()
    return {"dry_run": dry_run, "candidates": len(candidates), "deleted": deleted,
            "bytes": sum(int(c["bytes"] or 0) for c in candidates), "items": candidates[:50]}


# ---------------------------------------------------------------- automated pre-review

# Claims MyHigh5 cannot verify and that are typical of misleading or fraudulent ads. A hit refers the
# creative to the administrator with the reason; it never rejects or approves by itself.
MISLEADING = (
    (r"\bguaranteed?\s+(income|profit|returns?|earnings?|money)\b", "Guaranteed income or returns"),
    (r"\b(double|triple)\s+your\s+(money|investment|crypto|bitcoin)\b", "Promise to multiply money"),
    (r"\b(get\s+rich\s+quick|risk[- ]free\s+(investment|profit|returns?))\b", "Get-rich / risk-free claim"),
    (r"\b\d{2,4}\s?%\s+(daily|weekly|monthly)\s+(profit|returns?|interest)\b", "Fixed high-return promise"),
    (r"\b(miracle\s+cure|cures?\s+(cancer|diabetes|hiv|aids))\b", "Unverifiable health claim"),
    (r"\b(lose|losing)\s+\d+\s?(kg|kilos?|pounds|lbs)\s+in\s+\d+\s+days?\b", "Rapid weight-loss claim"),
    (r"\b(free\s+money|send\s+(us\s+)?(your\s+)?(password|pin|seed\s+phrase|private\s+key))\b",
     "Credential or free-money bait"),
)
PROHIBITED = (
    (r"\b(porn\w*|xxx|nude|nudes|escort\w*|sex\s?cam)\b", "Adult content"),
    (r"\b(cocaine|heroin|meth|weed\s+for\s+sale|buy\s+drugs)\b", "Illegal drugs"),
    (r"\b(gun\s+for\s+sale|buy\s+(guns?|firearms?|ammo))\b", "Weapons sale"),
    (r"\b(casino|betting|bet\s+now|sportsbook|gambl\w+)\b", "Gambling (not offered to minors; needs review)"),
    (r"\b(fake\s+(id|passport|diploma)|counterfeit)\b", "Counterfeit or fake documents"),
)
URL_SHORTENERS = ("bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly", "cutt.ly",
                  "shorturl.at", "rb.gy", "tiny.cc")


def _text_findings(text: str) -> list:
    found = []
    for patterns, category in ((MISLEADING, "MISLEADING_CLAIM"), (PROHIBITED, "PROHIBITED_CONTENT")):
        for pattern, label in patterns:
            if re.search(pattern, text, flags=re.IGNORECASE):
                found.append({"check": category, "result": "FLAG", "detail": label})
    return found


def _destination_findings(url: Optional[str]) -> list:
    if not url:
        return [{"check": "DESTINATION", "result": "FLAG", "detail": "No destination"}]
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    out = []
    if parts.scheme != "https":
        out.append({"check": "DESTINATION", "result": "FLAG", "detail": "Not HTTPS"})
    if parts.port not in (None, 443):
        out.append({"check": "DESTINATION", "result": "FLAG", "detail": "Non-standard port"})
    if host.startswith("xn--") or ".xn--" in host:
        out.append({"check": "PHISHING_RISK", "result": "FLAG", "detail": "Internationalized (punycode) domain"})
    if any(host == s or host.endswith("." + s) for s in URL_SHORTENERS):
        out.append({"check": "PHISHING_RISK", "result": "FLAG", "detail": "Link shortener hides the real destination"})
    bare = host[4:] if host.startswith("www.") else host
    if "myhigh5" in bare and not (bare == "myhigh5.com" or bare.endswith(".myhigh5.com")):
        out.append({"check": "PHISHING_RISK", "result": "FLAG", "detail": "Look-alike of the MyHigh5 domain"})
    if re.search(r"(login|signin|verify|wallet|seed|password)", (parts.path or "") + "?" + (parts.query or ""),
                 flags=re.IGNORECASE):
        out.append({"check": "PHISHING_RISK", "result": "FLAG", "detail": "Destination looks like a log-in or wallet page"})
    try:
        import ipaddress

        ipaddress.ip_address(host)
        out.append({"check": "PHISHING_RISK", "result": "FLAG", "detail": "Raw IP address instead of a domain"})
    except ValueError:
        pass
    return out


def _image_findings(cr: AdvCreative) -> list:
    if not cr.image_url:
        return [{"check": "IMAGE", "result": "INFO", "detail": "No image (text-only ad)"}]
    try:
        from app.services.content_moderation import content_moderation_service as svc
    except Exception:  # noqa: BLE001
        svc = None
    if svc is None or not svc.is_configured():
        return [{"check": "IMAGE_MODERATION", "result": "UNAVAILABLE",
                 "detail": "Automated image moderation is not configured: a reviewer must look at the image"}]
    from app.core.config import settings

    url = cr.image_url
    if url.startswith("/"):
        base = str(getattr(settings, "BACKEND_PUBLIC_URL", "") or "")
        if not base:
            return [{"check": "IMAGE_MODERATION", "result": "UNAVAILABLE",
                     "detail": "No public address to send the image to the moderation service"}]
        url = base.rstrip("/") + url
    try:
        result = svc.moderate_image(url)
    except Exception as exc:  # noqa: BLE001
        return [{"check": "IMAGE_MODERATION", "result": "UNAVAILABLE", "detail": f"Service error ({type(exc).__name__})"}]
    details = result.details or {}
    if details.get("skipped") or details.get("error") or details.get("fail_closed"):
        return [{"check": "IMAGE_MODERATION", "result": "UNAVAILABLE", "detail": "The moderation service did not answer"}]
    if result.flags:
        return [{"check": "IMAGE_MODERATION", "result": "FLAG",
                 "detail": ", ".join(sorted({f.type.value for f in result.flags}))}]
    return [{"check": "IMAGE_MODERATION", "result": "PASS", "detail": "No unsafe content detected"}]


def auto_review(cr: AdvCreative, *, check_image: bool = True) -> dict:
    """CLEAR (every check ran and passed), FLAGGED (something for the reviewer to look at) or MANUAL_ONLY
    (a check could not run). Every outcome still goes to the administrator; nothing is approved here."""
    text = " ".join(filter(None, [cr.headline, cr.body, cr.display_name]))
    checks = _text_findings(text) + _destination_findings(cr.destination_url)
    if check_image:
        checks += _image_findings(cr)
    if any(c["result"] == "FLAG" for c in checks):
        state = "FLAGGED"
    elif any(c["result"] == "UNAVAILABLE" for c in checks):
        state = "MANUAL_ONLY"
    else:
        state = "CLEAR"
    return {"status": state, "checked_at": datetime.utcnow().isoformat(timespec="seconds"), "checks": checks,
            "note": "Automated pre-review only: an administrator decides."}


# ---------------------------------------------------------------- duplication

def duplicate_campaign(db: Session, user, source: AdvCampaign, *, client_key: Optional[str]) -> AdvCampaign:
    """A new DRAFT with the source's settings and its current creative (copy, media references). Nothing
    financial is copied: no credit is reserved, nothing is submitted. Dates in the past are cleared."""
    from app.services import ad_workflow as wf

    existing = existing_campaign(db, user.id, client_key)
    if existing is not None:
        return existing
    now = datetime.utcnow()
    start_at = source.start_at if source.start_at and source.start_at > now else None
    end_at = source.end_at if source.end_at and source.end_at > now else None
    copy = AdvCampaign(advertiser_user_id=user.id, name=f"{source.name} (copy)"[:160], status="DRAFT",
                       pricing_model=source.pricing_model, unit_rate_usd=source.unit_rate_usd,
                       budget_total=camp.money(source.budget_total or 0), daily_cap=source.daily_cap,
                       start_at=start_at, end_at=end_at, placements=list(source.placements or []),
                       targeting=dict(source.targeting or {}), timezone=source.timezone,
                       objective=source.objective, client_key=client_key)
    if copy.pricing_model in ("DAILY_CITY", "DAILY_LOCAL"):
        raise AdError("CANNOT_DUPLICATE", "Booked-day campaigns cannot be duplicated; create a new booking", 400)
    db.add(copy)
    db.flush()
    current = (db.query(AdvCreative).filter(AdvCreative.campaign_id == source.id,
                                            AdvCreative.review_status != "ARCHIVED")
               .order_by(AdvCreative.id.desc()).first())
    if current is not None:
        db.add(AdvCreative(campaign_id=copy.id, review_status="DRAFT",
                           **{k: getattr(current, k) for k in wf._COPY_FIELDS}))
    camp._audit(db, user.id, copy, "DUPLICATE", {"source_campaign_id": source.id})
    db.flush()
    return copy


# ---------------------------------------------------------------- status and notices

def display_status(db: Session, c: AdvCampaign, available_credit: Optional[Decimal] = None) -> str:
    """The workflow display status plus AWAITING_FUNDS (a draft whose budget is above the advertiser's
    credit) and BUDGET_EXHAUSTED (completed because the budget was used)."""
    from app.services import ad_workflow as wf

    base = wf.display_status(c)
    if c.status == "DRAFT" and Decimal(str(c.budget_total or 0)) > 0:
        credit = available_credit if available_credit is not None else camp.credit_balance(db, c.advertiser_user_id)
        if credit < camp.money(c.budget_total):
            return "AWAITING_FUNDS"
    if c.status == "COMPLETED" and c.completion_reason == "BUDGET_EXHAUSTED":
        return "BUDGET_EXHAUSTED"
    return base


def notify_budget_low(db: Session, *, limit: int = 200) -> int:
    """Once per campaign: an active campaign that has spent at least 80% of its budget. The audit row is
    the once-only marker; the email is keyed by it too."""
    from app.models.accounting import AuditTrail

    rows = (db.query(AdvCampaign).filter(AdvCampaign.status == "ACTIVE", AdvCampaign.budget_total > 0,
                                         AdvCampaign.spent * 100 >= AdvCampaign.budget_total * BUDGET_LOW_PERCENT)
            .order_by(AdvCampaign.id.asc()).limit(limit).all())
    n = 0
    for c in rows:
        seen = (db.query(func.count(AuditTrail.id))
                .filter(AuditTrail.table_name == "adv_campaigns", AuditTrail.record_id == c.id,
                        AuditTrail.action == "BUDGET_LOW").scalar())
        if seen:
            continue
        camp._audit(db, None, c, "BUDGET_LOW", {"spent": c.spent, "budget": c.budget_total})
        db.flush()
        if camp.notify(db, c, "BUDGET_LOW"):
            n += 1
    return n
