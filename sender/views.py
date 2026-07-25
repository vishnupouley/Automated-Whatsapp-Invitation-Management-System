"""Views — thin async controllers.

Per the MSVT architecture these views contain **no ORM access**. Each view:

1. parses the raw request into an inbound Pydantic schema,
2. on ``ValidationError`` returns an HTMX error fragment (no DB touched),
3. otherwise delegates to the :mod:`sender.services` layer,
4. renders a (django-cotton) template with the schema objects it gets back.
"""

from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods
from pydantic import ValidationError

from . import services
from .schemas import (
    CampaignIn,
    CampaignTitleIn,
    ContactIn,
    ImageUploadIn,
    PreferenceIn,
    ReportFilterIn,
)
from .services import DuplicatePhoneError, NotFoundError
from .tasks import process_campaign_task


def _error(message: str, status: int = 400) -> HttpResponse:
    """Small reusable HTMX error fragment."""
    return HttpResponse(
        f'<div class="alert alert-error shadow-lg mb-4">{message}</div>',
        status=status,
    )


def _page(request, template, context, active):
    """Render a navigable page.

    * Plain HTMX navigation (sidebar click) -> return just the inner partial so
      it can be swapped into ``#main-content`` (and the URL push-updated).
    * Direct visit / refresh / browser history restore -> return the full
      ``base.html`` shell with the partial embedded, so the sidebar is present.
    """
    ctx = {**context, "active_nav": active}
    htmx = getattr(request, "htmx", False)
    if htmx and not request.htmx.history_restore_request:
        return render(request, template, ctx)
    return render(request, "base.html", {**ctx, "content_template": template})


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------
async def sidebar_layout(request):
    """Root URL: the Main Process page is the default landing page."""
    contacts = await services.list_contacts()
    return _page(request, "sender/partials/process.html", {"contacts": contacts}, "process")


# ---------------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------------
async def contacts_view(request):
    """Main contact directory (alphabetical)."""
    contacts = await services.list_contacts()
    return _page(request, "sender/partials/contacts.html", {"contacts": contacts}, "contacts")


@require_http_methods(["POST"])
async def add_contact(request):
    try:
        data = ContactIn(
            name=request.POST.get("name", ""),
            phone_number=request.POST.get("phone_number", ""),
        )
    except ValidationError as e:
        return _error(e.errors()[0]["msg"])

    try:
        await services.create_contact(data)
    except DuplicatePhoneError as e:
        return _error(str(e))

    contacts = await services.list_contacts()
    return render(request, "cotton/contacts_list_fragment.html", {"contacts": contacts})


async def edit_contact(request, contact_id):
    if request.method == "POST":
        try:
            data = ContactIn(
                name=request.POST.get("name", ""),
                phone_number=request.POST.get("phone_number", ""),
            )
        except ValidationError as e:
            return _error(e.errors()[0]["msg"])

        try:
            await services.update_contact(contact_id, data)
        except DuplicatePhoneError as e:
            return _error(str(e))
        except NotFoundError as e:
            return _error(str(e), status=404)

        contacts = await services.list_contacts()
        return render(request, "cotton/contacts_list_fragment.html", {"contacts": contacts})

    # GET: pre-populated edit form. Fetch the single contact via the list service.
    contacts = await services.list_contacts()
    contact = next((c for c in contacts if c.id == contact_id), None)
    if contact is None:
        return _error("Contact not found.", status=404)
    return render(request, "sender/partials/edit_contact_form.html", {"contact": contact})


@require_http_methods(["DELETE", "POST"])
async def delete_contact(request, contact_id):
    await services.delete_contact(contact_id)
    contacts = await services.list_contacts()
    return render(request, "cotton/contacts_list_fragment.html", {"contacts": contacts})


@require_http_methods(["POST"])
async def import_excel(request):
    excel_file = request.FILES.get("excel_file")
    if not excel_file:
        return _error("No file provided")
    try:
        await services.import_contacts_from_excel(excel_file)
    except Exception as e:  # malformed spreadsheet, etc.
        return _error(f"Error reading file: {e}")

    contacts = await services.list_contacts()
    return render(request, "cotton/contacts_list_fragment.html", {"contacts": contacts})


async def contact_history(request, contact_id):
    logs = await services.get_contact_history(contact_id)
    return render(request, "sender/partials/contact_history_table.html", {"logs": logs})


@require_http_methods(["POST"])
async def save_preferences(request):
    """Persist the default recipient selection for future invitations."""
    try:
        ids = [int(x) for x in request.POST.getlist("contacts")]
    except (TypeError, ValueError):
        return _error("Invalid selection.")
    data = PreferenceIn(contact_ids=ids)
    await services.set_selected_preferences(data.contact_ids)
    return HttpResponse(
        '<div class="alert alert-success shadow-lg">Preferences saved for future invitations.</div>'
    )


# ---------------------------------------------------------------------------
# Main process / campaign
# ---------------------------------------------------------------------------
async def process_view(request):
    if request.method == "POST":
        # Validate the optional image first (size/type) before anything else.
        image = request.FILES.get("image")
        if image:
            try:
                ImageUploadIn.from_uploaded_file(image)
            except ValidationError as e:
                return _error(e.errors()[0]["msg"])

        try:
            data = CampaignIn(
                message=request.POST.get("message", ""),
                contact_ids=[int(x) for x in request.POST.getlist("contacts") if x],
            )
        except ValidationError as e:
            return _error(e.errors()[0]["msg"])

        campaign = await services.create_campaign(data.message, image, data.contact_ids)

        # Resolve the saved image path (if any) and dispatch the Celery bot.
        img_path = await services.campaign_image_path(campaign.id)
        process_campaign_task.delay(campaign.id, data.message, img_path)

        stats = await services.get_live_stats(campaign.id)
        return render(
            request,
            "sender/partials/live_report.html",
            {"campaign": campaign, "stats": stats},
        )

    contacts = await services.list_contacts()
    return _page(request, "sender/partials/process.html", {"contacts": contacts}, "process")


async def live_report_status(request, campaign_id):
    """HTMX polling endpoint for the campaign tracking dashboard."""
    try:
        campaign = await services.get_campaign(campaign_id)
    except NotFoundError as e:
        return _error(str(e), status=404)
    stats = await services.get_live_stats(campaign_id)
    return render(
        request,
        "sender/partials/live_report.html",
        {"campaign": campaign, "stats": stats},
    )


async def live_report_stats(request, campaign_id):
    """HTMX polling endpoint for the compact live-stats cards."""
    try:
        campaign = await services.get_campaign(campaign_id)
    except NotFoundError as e:
        return _error(str(e), status=404)
    stats = await services.get_live_stats(campaign_id)
    return render(
        request,
        "sender/partials/live_stats_cards.html",
        {"campaign": campaign, "stats": stats},
    )


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
async def reports_view(request):
    f = ReportFilterIn(
        search=request.GET.get("search", ""),
        date_from=request.GET.get("date_from"),
        date_to=request.GET.get("date_to"),
        page=request.GET.get("page", 1),
    )
    campaigns, page_info = await services.list_campaigns(f)
    return _page(
        request,
        "sender/partials/reports.html",
        {"campaigns": campaigns, "page_info": page_info, "filter": f},
        "reports",
    )


async def campaign_logs_detail_view(request, campaign_id):
    logs = await services.get_campaign_logs(campaign_id)
    return render(request, "sender/partials/campaign_logs_table.html", {"logs": logs})


@require_http_methods(["POST"])
async def save_campaign_title(request, campaign_id):
    try:
        data = CampaignTitleIn(title=request.POST.get("title", ""))
    except ValidationError as e:
        return _error(e.errors()[0]["msg"])
    try:
        campaign = await services.update_campaign_title(campaign_id, data.title)
    except NotFoundError as e:
        return _error(str(e), status=404)
    return HttpResponse(campaign.title)
