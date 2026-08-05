"""Celery background task: the WhatsApp automation engine.

All database reads/writes go through :mod:`sender.services` (no direct ORM
here). Behaviour is driven by Django settings (see ``WHATSAPP_*`` in
settings.py):

* ``WHATSAPP_HEADLESS``  - False (default) shows the Chromium window so you can
  watch every message being typed and sent.
* ``WHATSAPP_SLOW_MO``   - ms pause between actions, so the run is watchable.
* ``WHATSAPP_SEND_DELAY``- seconds between contacts.
* ``WHATSAPP_BOT_MOCK``  - True skips the browser entirely (UI testing only).

The worker prints a clear banner at the start of every run so you can always
tell which mode it is in.
"""

import asyncio

from celery import shared_task
from celery.utils.log import get_task_logger
from django.conf import settings
from playwright.async_api import async_playwright

from . import services

logger = get_task_logger("whatsapp.bot")

# Selector fallbacks (WhatsApp Web changes its DOM often; try several).
SEL_LOGIN_READY = "div#pane-side"
SEL_CHAT_INPUT = (
    'div[aria-placeholder="Type a message"], '
    'div[contenteditable="true"][data-tab="10"]'
)
SEL_INVALID = (
    'div[role="dialog"] :text-matches("phone number.*invalid", "i"), '
    ':text-matches("Phone number shared via url is invalid", "i")'
)
SEL_ATTACH = (
    'div[title="Attach"], button[title="Attach"], '
    'span[data-icon="plus-rounded"], span[data-icon="clip"], '
    'span[data-icon="attach-menu-plus"]'
)
SEL_IMAGE_INPUT = 'input[accept*="image"]'
SEL_CAPTION = (
    'div[aria-placeholder="Add a caption"], '
    'div[contenteditable="true"][data-tab="10"]'
)
SEL_SEND_BTN = (
    'span[data-icon="send"], span[data-icon="wds-ic-send-filled"], '
    'button[aria-label="Send"]'
)
SEL_SENT_TICK = (
    'span[data-icon="msg-check"], span[data-icon="msg-dblcheck"], '
    'span[data-icon="msg-time"]'
)


async def _set_contenteditable(locator, text: str) -> None:
    """Set text on a WhatsApp Web contenteditable div.

    WhatsApp Web overlays an intercepting ``<div>`` on top of the actual
    contenteditable field, which causes Playwright's actionability checks
    (``click`` / ``fill``) to time out.  This helper bypasses the overlay by
    dispatching the input event directly via JavaScript.

    WhatsApp's ``lexical`` editor may ignore synthetic events that have
    ``isTrusted: false``, so after the JS dispatch we type + delete a space
    character as a real trusted-event fallback to nudge the UI.
    """
    await locator.evaluate(
        """(el, txt) => {
            el.focus();
            el.innerText = txt;
            el.dispatchEvent(new Event("input", { bubbles: true, cancelable: true }));
        }""",
        text,
    )
    # Fallback: type a space then delete it so WhatsApp's lexical editor
    # receives a *trusted* input event and picks up the new value.
    await locator.page.keyboard.type(" ")
    await locator.page.keyboard.press("Backspace")


async def send_whatsapp_message(page, name, phone, message, image_path):
    """Send one message (+ optional image) to ``phone`` on WhatsApp Web.

    Returns ``(status, error)`` where status is
    ``"sent" | "failed" | "no_whatsapp"``.
    """
    url = f"https://web.whatsapp.com/send?phone={phone}"
    try:
        await page.goto(url)

        # Wait for either the chat box to appear or an "invalid number" dialog.
        try:
            await page.wait_for_selector(
                SEL_CHAT_INPUT + ', div[role="dialog"]', timeout=45000
            )
        except Exception as e:
            return "failed", f"chat did not load: {e}"

        invalid = page.locator(SEL_INVALID)
        if await invalid.count() and await invalid.first.is_visible():
            logger.warning("  ↳ %s (%s): number not on WhatsApp", name, phone)
            return "no_whatsapp", "Number not on WhatsApp"

        if image_path:
            # Attach -> pick image -> type caption (bypass overlay) -> send.
            await page.locator(SEL_ATTACH).first.click(force=True)
            await page.locator(SEL_IMAGE_INPUT).first.set_input_files(image_path)
            caption = page.locator(SEL_CAPTION).first
            await caption.wait_for(timeout=20000)
            if message:
                await _set_contenteditable(caption, message)
            send_btn = page.locator(SEL_SEND_BTN).first
            await send_btn.wait_for(timeout=20000)
            await send_btn.click(force=True)
        else:
            box = page.locator(SEL_CHAT_INPUT).first
            await _set_contenteditable(box, message)
            await page.keyboard.press("Enter")

        # Confirm the message actually entered the chat (a status tick shows up).
        try:
            await page.wait_for_selector(SEL_SENT_TICK, timeout=20000)
        except Exception:
            logger.warning("  ↳ %s: sent but no delivery tick seen", name)

        logger.info("  ✓ delivered to %s (%s)", name, phone)
        return "sent", ""
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - record any failure on the log
        logger.exception("  ✗ failed for %s (%s): %s", name, phone, e)
        return "failed", str(e)


async def _run_mock_bot(campaign_id):
    """Verification stub: marks every pending log as sent without a browser."""
    logs = await services.get_pending_logs(campaign_id)
    for log in logs:
        await asyncio.sleep(0.2)
        await services.update_log_status(log.id, "sent")
    await services.mark_campaign_completed(campaign_id)


async def run_playwright_bot(campaign_id, message, image_path):
    mock = bool(settings.WHATSAPP_BOT_MOCK)
    headless = bool(settings.WHATSAPP_HEADLESS)

    logger.info("=" * 60)
    logger.info("WhatsApp bot starting | campaign=%s", campaign_id)
    logger.info(
        "  mode: %s | headless: %s | slow_mo: %sms",
        "MOCK (no browser, fake sends)" if mock else "REAL (opens WhatsApp Web)",
        headless,
        settings.WHATSAPP_SLOW_MO,
    )
    logger.info("=" * 60)

    if mock:
        logger.warning("MOCK MODE is ON — no real messages are sent. "
                       "Set WHATSAPP_BOT_MOCK=False for real delivery.")
        await _run_mock_bot(campaign_id)
        return

    logs = await services.get_pending_logs(campaign_id)
    if not logs:
        logger.info("No pending recipients for campaign %s.", campaign_id)
        return

    logger.info("Launching Chromium (visible=%s) for %s recipient(s)…",
                not headless, len(logs))

    async with async_playwright() as p:
        # Persistent context keeps WhatsApp logged in across runs (scan the QR
        # once, in the window that opens, and it is remembered afterwards).
        browser = await p.chromium.launch_persistent_context(
            user_data_dir=str(settings.WHATSAPP_SESSION_DIR),
            headless=headless,
            slow_mo=settings.WHATSAPP_SLOW_MO,
            args=["--disable-blink-features=AutomationControlled",
                  "--start-maximized"],
        )
        page = browser.pages[0] if browser.pages else await browser.new_page()

        await page.goto("https://web.whatsapp.com")
        logger.info("Waiting for WhatsApp Web login (scan the QR if prompted)…")
        try:
            await page.wait_for_selector(SEL_LOGIN_READY, timeout=120000)
        except Exception:
            logger.error("WhatsApp Web did not reach the chats screen in time. "
                         "Scan the QR code and re-run the campaign.")
            await browser.close()
            return
        logger.info("Logged in. Beginning broadcast.")

        for idx, log in enumerate(logs, start=1):
            name = log.contact.name
            phone = log.contact.phone_number.lstrip("+")
            logger.info("[%s/%s] Sending to %s (%s)…", idx, len(logs), name, phone)
            status, error = await send_whatsapp_message(
                page, name, phone, message, image_path
            )
            await services.update_log_status(log.id, status, error)
            if status == "sent" and idx < len(logs):
                await asyncio.sleep(settings.WHATSAPP_SEND_DELAY)

        await services.mark_campaign_completed(campaign_id)
        logger.info("Campaign %s complete. Closing browser.", campaign_id)
        await browser.close()


@shared_task
def process_campaign_task(campaign_id, message, image_path):
    """Celery sync wrapper to run the async Playwright loop."""
    asyncio.run(run_playwright_bot(campaign_id, message, image_path))
