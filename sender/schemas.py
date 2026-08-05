"""Pydantic v2 validation schemas for the MSVT architecture.

These schemas are the contract that sits between the views, the service layer
and the models:

* **Inbound** (``*In``): a view parses the raw request data into one of these
  schemas *before* handing it to a service function. If validation fails a
  ``pydantic.ValidationError`` is raised and the view turns it into an HTMX
  error fragment instead of touching the database.

* **Outbound** (``*Out``): a service function parses the data it reads back
  from the ORM into one of these schemas *before* returning it to the view.
  ``model_config = ConfigDict(from_attributes=True)`` lets us build them
  directly from Django model instances with ``Schema.model_validate(obj)``.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

# Maximum allowed campaign image size (3 MB), as advertised in the UI.
MAX_IMAGE_SIZE = 3 * 1024 * 1024
_PHONE_RE = re.compile(r"^\+?\d{6,15}$")


def normalize_phone(raw) -> str:
    """Clean and validate a phone number into a single canonical form.

    Strips spaces, dashes and brackets (and a trailing ``.0`` left by Excel
    reading numeric cells), keeps an optional leading ``+`` and requires 6-15
    digits. Raises ``ValueError`` if the result is not a valid number. Using
    this everywhere (form add, edit and Excel import) guarantees the same
    number can never be stored in two different shapes.
    """
    cleaned = re.sub(r"[\s\-()]", "", str(raw).strip())
    if cleaned.endswith(".0"):
        cleaned = cleaned[:-2]
    if not _PHONE_RE.match(cleaned):
        raise ValueError("Enter a valid phone number (6-15 digits).")
    return cleaned


def phone_key(phone: str) -> str:
    """Comparison key that treats ``+91...`` and ``91...`` as the same number."""
    return phone.lstrip("+")


# ---------------------------------------------------------------------------
# Contacts
# ---------------------------------------------------------------------------
class ContactIn(BaseModel):
    """Validated payload for creating/updating a contact."""

    name: str = Field(min_length=1, max_length=255)
    phone_number: str = Field(min_length=1, max_length=20)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name cannot be empty.")
        return v

    @field_validator("phone_number")
    @classmethod
    def _normalize_phone(cls, v: str) -> str:
        return normalize_phone(v)


class ContactOut(BaseModel):
    """Contact as returned by the service layer to the views/templates."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    phone_number: str
    is_selected: bool
    created_at: datetime


# ---------------------------------------------------------------------------
# Campaign image upload
# ---------------------------------------------------------------------------
class ImageUploadIn(BaseModel):
    """Validates an uploaded campaign image: must be an image and <= 3 MB."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    size: int
    content_type: str

    @field_validator("size")
    @classmethod
    def _check_size(cls, v: int) -> int:
        if v > MAX_IMAGE_SIZE:
            raise ValueError("Image must be smaller than 3 MB.")
        return v

    @field_validator("content_type")
    @classmethod
    def _check_type(cls, v: str) -> str:
        if not v.startswith("image/"):
            raise ValueError("Uploaded file must be an image.")
        return v

    @classmethod
    def from_uploaded_file(cls, f) -> "ImageUploadIn":
        """Build the schema from a Django ``UploadedFile``."""
        return cls(
            name=f.name,
            size=f.size,
            content_type=getattr(f, "content_type", "") or "",
        )


# ---------------------------------------------------------------------------
# Campaigns
# ---------------------------------------------------------------------------
class CampaignIn(BaseModel):
    """Validated payload for launching a campaign."""

    message: str = Field(min_length=1)
    contact_ids: list[int] = Field(default_factory=list)

    @field_validator("message")
    @classmethod
    def _strip_message(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Invitation message cannot be empty.")
        return v

    @field_validator("contact_ids")
    @classmethod
    def _require_recipients(cls, v: list[int]) -> list[int]:
        if not v:
            raise ValueError("Select at least one recipient.")
        return v


class CampaignOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    message: str
    status: str
    created_at: datetime
    image_name: str | None = None


class CampaignTitleIn(BaseModel):
    """Validated payload for editing an auto-generated campaign title."""

    title: str = Field(min_length=1, max_length=255)

    @field_validator("title")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Title cannot be empty.")
        return v


# ---------------------------------------------------------------------------
# Campaign logs / live stats / history
# ---------------------------------------------------------------------------
class CampaignLogOut(BaseModel):
    """A single delivery record (used in report detail + live tables)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    error_message: str | None = None
    error_summary: str = ""
    sent_at: datetime | None = None
    contact_name: str
    contact_phone: str


class ContactHistoryOut(BaseModel):
    """A row in a contact's invitation history."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    error_message: str | None = None
    sent_at: datetime | None = None
    campaign_title: str


class LiveStatsOut(BaseModel):
    """Aggregated live counters for a running/finished campaign."""

    total: int
    sent: int
    failed: int
    no_whatsapp: int = 0
    pending: int

    @property
    def progress(self) -> int:
        if self.total <= 0:
            return 0
        return int(((self.total - self.pending) / self.total) * 100)

    @property
    def is_completed(self) -> bool:
        return self.pending == 0


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------
class PreferenceIn(BaseModel):
    """Recipient selection to persist for future invitations."""

    contact_ids: list[int] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Report filtering / pagination
# ---------------------------------------------------------------------------
class ReportFilterIn(BaseModel):
    """Search, date-range and pagination parameters for the reports table."""

    search: str = ""
    date_from: date | None = None
    date_to: date | None = None
    page: int = Field(default=1, ge=1)

    @field_validator("search", mode="before")
    @classmethod
    def _default_search(cls, v) -> str:
        return (v or "").strip()

    @field_validator("date_from", "date_to", mode="before")
    @classmethod
    def _empty_date_to_none(cls, v):
        if v in ("", None):
            return None
        return v

    @field_validator("page", mode="before")
    @classmethod
    def _coerce_page(cls, v):
        try:
            page = int(v)
        except (TypeError, ValueError):
            return 1
        return page if page >= 1 else 1

    @model_validator(mode="after")
    def _order_dates(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            self.date_from, self.date_to = self.date_to, self.date_from
        return self


class PageInfo(BaseModel):
    """Pagination metadata returned alongside a page of campaign rows."""

    page: int
    num_pages: int
    has_previous: bool
    has_next: bool
    previous_page: int | None = None
    next_page: int | None = None
    page_range: list[int] = Field(default_factory=list)
    total: int = 0
