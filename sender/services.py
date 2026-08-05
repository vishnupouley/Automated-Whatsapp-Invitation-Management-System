"""Service layer — the *only* module that talks to the Django ORM.

In the Model-Service-View-Template (MSVT) architecture this module is the
middleman between the views and the models:

* Views never import or query models directly. They hand validated inbound
  schemas to the functions here.
* Every function reads/writes the ORM and then **parses the result into a
  Pydantic schema before returning it**, so the data crossing back into the
  views is always validated.

All functions are exposed as ``async`` callables (ORM work is wrapped in
``sync_to_async``) so the async views can ``await`` them directly.
"""

from __future__ import annotations

import openpyxl
from asgiref.sync import sync_to_async
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from .models import Campaign, CampaignLog, Contact
from .schemas import (
    CampaignLogOut,
    CampaignOut,
    ContactHistoryOut,
    ContactIn,
    ContactOut,
    LiveStatsOut,
    PageInfo,
    ReportFilterIn,
    normalize_phone,
    phone_key,
)

PAGE_SIZE = 8


def _summarize_error(error: str | None) -> str:
    """Convert a verbose technical error into a one-line human-readable summary.

    Each summary is short enough to fit in the collapsed table cell so
    non-developer users can quickly understand what happened.  The original
    full error is still available when the row is expanded.
    """
    if not error:
        return ""
    err_lower = error.lower()

    # Playwright overlay / actionability timeouts
    if "intercepts pointer events" in err_lower or (
        "locator.click" in err_lower and "timeout" in err_lower
    ):
        return "WhatsApp interface blocked the action — try again"

    # Generic timeouts
    if "timeout" in err_lower and "chat did not load" in err_lower:
        return "Chat page failed to load — number may be invalid"
    if "timeout" in err_lower:
        return "WhatsApp Web took too long to respond"

    # Number errors
    if "number not on whatsapp" in err_lower:
        return "Number not registered on WhatsApp"
    if "invalid" in err_lower and "phone" in err_lower:
        return "Phone number appears to be invalid"

    # Browser / connectivity
    if "target closed" in err_lower:
        return "Browser session was closed unexpectedly"
    if "net::" in err_lower or "connection refused" in err_lower:
        return "Network error — check your internet connection"
    if "navigation" in err_lower and "failed" in err_lower:
        return "Could not open WhatsApp Web — connection issue"

    # Locator/fill failures (generic)
    if "locator" in err_lower and "timeout" in err_lower:
        return "Could not interact with WhatsApp Web in time"

    # Fallback: first meaningful line, capped at 80 chars
    first_line = error.split("\n")[0].strip()
    # Strip common prefixes like traceback framing
    first_line = first_line.rstrip(",")
    if len(first_line) > 80:
        return first_line[:77] + "..."
    return first_line if first_line else "Unknown error"


class DuplicatePhoneError(Exception):
    """Raised when a phone number already belongs to another contact."""


class NotFoundError(Exception):
    """Raised when a requested record does not exist."""


# ---------------------------------------------------------------------------
# Internal sync helpers (real ORM access lives here)
# ---------------------------------------------------------------------------
def _list_contacts(search: str | None = None) -> list[ContactOut]:
    qs = Contact.objects.all().order_by("name")  # alphabetical
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(phone_number__icontains=search))
    return [ContactOut.model_validate(c) for c in qs]


def _phone_exists(phone: str, exclude_id: int | None = None) -> bool:
    """True if any contact already has this number, treating ``+91..`` and
    ``91..`` as the same. Compares on a digits-only key so historic data stored
    in a different shape is still detected."""
    key = phone_key(phone)
    qs = Contact.objects.all()
    if exclude_id is not None:
        qs = qs.exclude(id=exclude_id)
    return any(phone_key(p) == key for p in qs.values_list("phone_number", flat=True))


def _create_contact(data: ContactIn) -> ContactOut:
    if _phone_exists(data.phone_number):
        raise DuplicatePhoneError("Phone number already exists!")
    try:
        contact = Contact.objects.create(name=data.name, phone_number=data.phone_number)
    except IntegrityError as exc:  # DB unique constraint backstop (races)
        raise DuplicatePhoneError("Phone number already exists!") from exc
    return ContactOut.model_validate(contact)


def _update_contact(contact_id: int, data: ContactIn) -> ContactOut:
    try:
        contact = Contact.objects.get(id=contact_id)
    except Contact.DoesNotExist as exc:
        raise NotFoundError("Contact not found.") from exc
    if _phone_exists(data.phone_number, exclude_id=contact_id):
        raise DuplicatePhoneError("Phone number used by another contact!")
    contact.name = data.name
    contact.phone_number = data.phone_number
    try:
        contact.save()
    except IntegrityError as exc:
        raise DuplicatePhoneError("Phone number used by another contact!") from exc
    return ContactOut.model_validate(contact)


def _delete_contact(contact_id: int) -> None:
    Contact.objects.filter(id=contact_id).delete()


def _import_contacts_from_excel(excel_file) -> int:
    """Bulk-create unique contacts from an .xlsx (col A: name, col B: phone).

    Each phone is normalized to the same canonical form used by the add/edit
    forms and deduped on a digits-only key, so a number already in the database
    (in any shape) and repeats within the sheet are both skipped.
    """
    wb = openpyxl.load_workbook(excel_file)
    ws = wb.active

    # Set of canonical keys already taken (existing DB rows + rows added so far).
    seen_keys = {
        phone_key(p) for p in Contact.objects.values_list("phone_number", flat=True)
    }
    new_contacts: list[Contact] = []

    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or len(row) < 2:
            continue
        name_val = str(row[0]).strip() if row[0] else None
        if not name_val or not row[1]:
            continue
        try:
            phone_val = normalize_phone(row[1])
        except ValueError:
            continue  # skip rows with an unparseable phone number
        key = phone_key(phone_val)
        if key in seen_keys:
            continue  # already in DB or earlier in the sheet
        new_contacts.append(Contact(name=name_val, phone_number=phone_val))
        seen_keys.add(key)

    if new_contacts:
        Contact.objects.bulk_create(new_contacts, ignore_conflicts=True)
    return len(new_contacts)


def _get_contact_history(contact_id: int) -> list[ContactHistoryOut]:
    """Newest invitations first; rows that were actually sent come before
    those still pending (which have a NULL ``sent_at``)."""
    logs = (
        CampaignLog.objects.filter(contact_id=contact_id)
        .select_related("campaign")
        .annotate(no_ts=Case(When(sent_at__isnull=True, then=Value(1)),
                             default=Value(0), output_field=IntegerField()))
        .order_by("no_ts", "-sent_at", "-id")
    )
    return [
        ContactHistoryOut(
            id=log.id,
            status=log.status,
            error_message=log.error_message,
            sent_at=log.sent_at,
            campaign_title=log.campaign.title,
        )
        for log in logs
    ]


def _set_selected_preferences(contact_ids: list[int]) -> None:
    """Persist the recipient selection for future invitations."""
    ids = set(contact_ids)
    Contact.objects.filter(id__in=ids).update(is_selected=True)
    Contact.objects.exclude(id__in=ids).update(is_selected=False)


def _create_campaign(message: str, image, contact_ids: list[int]) -> CampaignOut:
    campaign = Campaign.objects.create(message=message, image=image)
    contacts = Contact.objects.filter(id__in=contact_ids)
    logs = [CampaignLog(campaign=campaign, contact=c) for c in contacts]
    if logs:
        CampaignLog.objects.bulk_create(logs)
    return CampaignOut(
        id=campaign.id,
        title=campaign.title,
        message=campaign.message,
        status=campaign.status,
        created_at=campaign.created_at,
        image_name=campaign.image.name if campaign.image else None,
    )


def _get_campaign(campaign_id: int) -> CampaignOut:
    try:
        campaign = Campaign.objects.get(id=campaign_id)
    except Campaign.DoesNotExist as exc:
        raise NotFoundError("Campaign not found.") from exc
    return CampaignOut(
        id=campaign.id,
        title=campaign.title,
        message=campaign.message,
        status=campaign.status,
        created_at=campaign.created_at,
        image_name=campaign.image.name if campaign.image else None,
    )


def _get_live_stats(campaign_id: int) -> LiveStatsOut:
    qs = CampaignLog.objects.filter(campaign_id=campaign_id)
    total = qs.count()
    sent = qs.filter(status="sent").count()
    failed = qs.filter(status="failed").count()
    no_whatsapp = qs.filter(status="no_whatsapp").count()
    pending = qs.filter(status="pending").count()
    return LiveStatsOut(
        total=total, sent=sent, failed=failed,
        no_whatsapp=no_whatsapp, pending=pending,
    )


def _list_campaigns(f: ReportFilterIn) -> tuple[list[CampaignOut], PageInfo]:
    qs = Campaign.objects.all().order_by("-created_at")  # newest first
    if f.search:
        qs = qs.filter(title__icontains=f.search)
    if f.date_from:
        qs = qs.filter(created_at__date__gte=f.date_from)
    if f.date_to:
        qs = qs.filter(created_at__date__lte=f.date_to)

    paginator = Paginator(qs, PAGE_SIZE)
    page = paginator.get_page(f.page)

    rows = [
        CampaignOut(
            id=c.id,
            title=c.title,
            message=c.message,
            status=c.status,
            created_at=c.created_at,
            image_name=c.image.name if c.image else None,
        )
        for c in page.object_list
    ]
    info = PageInfo(
        page=page.number,
        num_pages=paginator.num_pages,
        has_previous=page.has_previous(),
        has_next=page.has_next(),
        previous_page=page.previous_page_number() if page.has_previous() else None,
        next_page=page.next_page_number() if page.has_next() else None,
        page_range=list(paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)),
        total=paginator.count,
    )
    return rows, info


def _get_campaign_logs(campaign_id: int) -> list[CampaignLogOut]:
    logs = (
        CampaignLog.objects.filter(campaign_id=campaign_id)
        .select_related("contact")
        .order_by("contact__name")
    )
    return [
        CampaignLogOut(
            id=log.id,
            status=log.status,
            error_message=log.error_message,
            error_summary=_summarize_error(log.error_message),
            sent_at=log.sent_at,
            contact_name=log.contact.name,
            contact_phone=log.contact.phone_number,
        )
        for log in logs
    ]


def _update_campaign_title(campaign_id: int, title: str) -> CampaignOut:
    try:
        campaign = Campaign.objects.get(id=campaign_id)
    except Campaign.DoesNotExist as exc:
        raise NotFoundError("Campaign not found.") from exc
    campaign.title = title
    campaign.save(update_fields=["title"])
    return CampaignOut(
        id=campaign.id,
        title=campaign.title,
        message=campaign.message,
        status=campaign.status,
        created_at=campaign.created_at,
        image_name=campaign.image.name if campaign.image else None,
    )


# ---------------------------------------------------------------------------
# Task-side helpers (used by the Celery Playwright bot, also via services)
# ---------------------------------------------------------------------------
def _get_pending_logs(campaign_id: int):
    """Returns raw model logs (the bot needs the live model to update them)."""
    return list(
        CampaignLog.objects.filter(campaign_id=campaign_id, status="pending")
        .select_related("contact")
    )


def _update_log_status(log_id: int, status: str, error: str = "") -> None:
    CampaignLog.objects.filter(id=log_id).update(
        status=status, error_message=error, sent_at=timezone.now()
    )


def _mark_campaign_completed(campaign_id: int) -> None:
    Campaign.objects.filter(id=campaign_id).update(status="completed")


def _campaign_image_path(campaign_id: int) -> str | None:
    campaign = Campaign.objects.filter(id=campaign_id).first()
    if campaign and campaign.image:
        return campaign.image.path
    return None


# ---------------------------------------------------------------------------
# Public async API (what views/tasks call)
# ---------------------------------------------------------------------------
list_contacts = sync_to_async(_list_contacts)
create_contact = sync_to_async(_create_contact)
update_contact = sync_to_async(_update_contact)
delete_contact = sync_to_async(_delete_contact)
import_contacts_from_excel = sync_to_async(_import_contacts_from_excel)
get_contact_history = sync_to_async(_get_contact_history)
set_selected_preferences = sync_to_async(_set_selected_preferences)

create_campaign = sync_to_async(_create_campaign)
get_campaign = sync_to_async(_get_campaign)
get_live_stats = sync_to_async(_get_live_stats)
list_campaigns = sync_to_async(_list_campaigns)
get_campaign_logs = sync_to_async(_get_campaign_logs)
update_campaign_title = sync_to_async(_update_campaign_title)

# Task-side (called from within the async Playwright bot)
get_pending_logs = sync_to_async(_get_pending_logs)
update_log_status = sync_to_async(_update_log_status)
mark_campaign_completed = sync_to_async(_mark_campaign_completed)
campaign_image_path = sync_to_async(_campaign_image_path)
