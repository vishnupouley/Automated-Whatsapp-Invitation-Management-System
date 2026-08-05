 <div align="center">

# 💬 WhatsApp Automation — Invitation Engine

### Automated WhatsApp Invitation Management & Bulk Messaging System

A full-stack solution that **schedules, manages, and executes automated communication campaigns over WhatsApp Web** — a real browser types and sends your messages for you.

![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-6.0-092E20?style=for-the-badge&logo=django&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-5.6-37814A?style=for-the-badge&logo=celery&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-1.60-2EAD33?style=for-the-badge&logo=playwright&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-FF4438?style=for-the-badge&logo=redis&logoColor=white)
![HTMX](https://img.shields.io/badge/HTMX-3D72D4?style=for-the-badge)
![Tailwind CSS](https://img.shields.io/badge/Tailwind%20CSS%204-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=white)

<br/>

> 📸 **Add your screenshot** — save a full-page capture of the dashboard as `docs/screenshot.png` and it will appear here. (The tag below is ready to go — no other edits needed.)

<!-- ![Dashboard Preview](docs/screenshot.png) -->

<br/>

</div>

---

## ✨ Features

| | |
|---|---|
| 🧑‍🤝‍🧑 **Contact Directory** | Full CRUD, alphabetical listing, per-contact delivery history, and one-click selection preferences that persist between campaigns |
| 📥 **Bulk Import** | Upload an Excel spreadsheet (`.xlsx`) and populate your entire contact list in seconds |
| 📣 **Rich Campaigns** | Send plain messages **or** images with captions to any subset of your contacts |
| 🤖 **Real Browser Automation** | Playwright drives a persistent Chromium session logged into WhatsApp Web — your session survives restarts (scan the QR once) |
| 📊 **Live Campaign Dashboard** | Real-time progress cards (Sent / Failed / Not-on-WhatsApp / Pending) auto-refreshing via HTMX — polling pauses when the tab is hidden |
| 🗂️ **Campaign Reports** | Search, date-range filters, pagination, per-campaign drill-down, and a fully expandable **execution log per recipient** |
| 🧾 **Human-Readable Errors** | Every failure is summarized in plain English ("Number not registered on WhatsApp") with the full technical traceback one click away |
| 🐌 **Anti-Spam Throttling** | Configurable per-contact send delay to keep your account safe |
| 🧪 **Mock Mode** | Test the entire UI flow without touching the browser or sending a single message |
| 🎨 **Neon Glassmorphism UI** | Tailwind CSS v4 + daisyUI with a custom "Neon" theme, Alpine.js micro-interactions, and HTMX-powered SPA-like navigation |

---

## 🏗️ Architecture

```
┌─────────────────────┐        HTMX partials        ┌──────────────────────┐
│      Browser        │ ◀────────────────────────── │     Django 6.0       │
│  Neon dashboard     │ ──────────────────────────▶ │  async views (thin)  │
└─────────────────────┘        JSON/HTML swaps      └──────────┬───────────┘
                                                               │ Pydantic schemas
                                                               ▼
                                                      ┌───────────────────┐
                                                      │  Services layer   │
                                                      │  (business logic) │
                                                      └─────────┬─────────┘
                                                                │
                                  ┌─────────────────────────────┼──────────────────────┐
                                  ▼                             ▼                      ▼
                       ┌──────────────────┐        ┌─────────────────────┐  ┌──────────────────────┐
                       │   PostgreSQL     │        │   Redis (broker)    │  │   Celery Worker      │
                       │  campaigns/logs  │        │                     │  │  ┌────────────────┐   │
                       └──────────────────┘        └─────────┬───────────┘  │  │   Playwright   │   │
                                                             │ enqueue/consume │  │  WhatsApp Web  │   │
                                                             └────────────────┘  └────────────────┘   │
                                                                                                   │
                                        Persistent session: wa_session_playwright/ (QR scanned once)◀┘
```

**Model–Service–View–Template (MSVT):** Views stay razor-thin — they parse the request into a **Pydantic schema**, delegate to the services layer, and render a django-cotton component. No ORM access in views. Validation happens at the boundary, so malformed input never touches the database.

---

## 🧰 Tech Stack

| Layer      | Technology |
|------------|------------|
| Backend    | Django 6.0 · Pydantic 2 · Python 3.13 |
| Background | Celery 5.6 + Redis (broker) |
| Automation | Playwright (Chromium, persistent context) |
| Database   | PostgreSQL |
| Frontend   | HTMX · Alpine.js · Tailwind CSS v4 · daisyUI v5 · django-cotton |
| Tooling    | uv (package manager) · honcho (process runner) |

---

## 🚀 Getting Started

### Prerequisites

- **Python 3.13+**
- **PostgreSQL** running locally
- **Redis** running locally
- **Node.js / npm** (for Tailwind)
- **uv** — install with `curl -LsSf https://astral.sh/uv/install.sh | sh`

### 1. Clone & install

```bash
git clone git@github.com:vishnupouley/Automated-Whatsapp-Invitation-Management-System.git
cd Automated-Whatsapp-Invitation-Management-System

uv sync
```

### 2. Install the Playwright browser

```bash
uv run playwright install chromium
```

### 3. Create the database

The app expects PostgreSQL with these defaults (override via env vars — see below):

```bash
createdb whatsapp_db        # default user 'postgres', password 'root', host 127.0.0.1
```

### 4. Migrate & build the frontend

```bash
uv run python manage.py migrate
uv run python manage.py tailwind build
```

### 5. Run everything

```bash
honcho start -f Procfile.tailwind
```

This boots **three processes**: the Django server, the Tailwind watcher, and the Celery worker. Open <http://127.0.0.1:8000>.

### 6. First run — scan the QR once

When you start your first campaign, a Chromium window opens on WhatsApp Web. **Scan the QR code with your phone once** — the session is persisted in `wa_session_playwright/` and you'll stay logged in across restarts.

---

## ⚙️ Configuration

All settings are environment-variable driven. Copy the ones you need into a `.env` or export them in your shell.

| Variable | Default | Description |
|---|---|---|
| `DJANGO_SECRET_KEY` | dev fallback | **Set a strong value in production** |
| `DJANGO_DEBUG` | `True` | Set `False` in production (enables HSTS/HTTPS, secure cookies) |
| `DJANGO_ALLOWED_HOSTS` | *(empty)* | Comma-separated list of allowed hosts |
| `DB_NAME` / `DB_USER` | `whatsapp_db` / `postgres` | PostgreSQL credentials |
| `DB_PASSWORD` | `root` | PostgreSQL password |
| `DB_HOST` / `DB_PORT` | `127.0.0.1` / `5432` | PostgreSQL host & port |
| `WHATSAPP_HEADLESS` | `0` | `1` = run Chromium headless (for servers without a display) |
| `WHATSAPP_SLOW_MO` | `400` | Milliseconds of pause between browser actions (watchable run) |
| `WHATSAPP_SEND_DELAY` | `8` | Seconds between contacts — your anti-spam throttle |
| `WHATSAPP_BOT_MOCK` | `0` | `1` = **mock mode**: no browser, no real sends (UI testing only) |

---

## 🎯 How It Works

1. **Compose** — On *Main Process*, pick recipients (defaults remember your last selection), write a message, optionally attach an image + caption.
2. **Dispatch** — The campaign is persisted and handed to Celery over Redis. Each recipient gets a `CampaignLog` row with `pending` status.
3. **Automate** — The worker opens the persistent WhatsApp session and, for each contact, navigates to `web.whatsapp.com/send?phone=…`, waits for the chat to load, detects invalid numbers, types the message (or attaches the image + caption), and confirms the delivery tick.
4. **Track live** — The dashboard polls via HTMX (pausing when the tab is hidden) showing Sent / Failed / Not-on-WhatsApp / Pending in real time.
5. **Review** — *Reports* keeps permanent, searchable history. Drill into any campaign to see each recipient's execution status and expand the full error details.

---

## 📁 Project Structure

```
├── whatsapp_system/          # Django project config
│   ├── settings.py           #   env-driven settings
│   ├── celery.py             #   Celery application
│   └── asgi.py / wsgi.py
├── sender/                   # The application
│   ├── models.py             #   Contact, Campaign, CampaignLog
│   ├── schemas.py            #   Pydantic validation contracts
│   ├── services.py           #   business logic layer
│   ├── tasks.py              #   Celery task + Playwright automation engine
│   ├── views.py              #   thin async controllers
│   └── migrations/
├── theme/                    # Tailwind + templates
│   ├── templates/            #   base.html, cotton components, partials
│   └── static_src/           #   Tailwind source (styles.css)
├── media/                    # uploaded campaign images (git-ignored)
├── wa_session_playwright/    # persistent WhatsApp login session (git-ignored)
├── Procfile.tailwind         # django + tailwind + celery processes
└── pyproject.toml            # uv-managed dependencies
```

---

## 🧪 Mock Mode (UI Testing)

```bash
export WHATSAPP_BOT_MOCK=1
honcho start -f Procfile.tailwind
```

Every send is instantly marked **Sent** without launching a browser — perfect for developing the dashboard, reports, and error-summary UX without touching your WhatsApp account.

---

## ⚠️ Important Notes

- **Respect WhatsApp's terms.** Automated bulk messaging from a single number risks account restrictions. Use the send-delay throttle, moderate volumes, and consider spreading campaigns over time.
- **WhatsApp Web changes its DOM frequently.** The automation uses selector fallbacks (see `SEL_*` constants in `sender/tasks.py`); occasional maintenance may be needed after WhatsApp updates.
- **Never commit** `wa_session_playwright/` or `media/` — they're git-ignored because they contain your login session and user data.

---

## 🗺️ Roadmap

- [ ] User authentication & per-user campaigns (multi-tenant)
- [ ] WebSocket live updates (replace polling with push)
- [ ] Excel import templates & validation preview
- [ ] Message templates library with variables
- [ ] Send scheduling (queue campaigns for a specific time)
- [ ] Campaign pause/resume

---

<div align="center">

**Built with Django, Celery, Playwright & a lot of HTMX** · [Report an issue](../../issues) · [Contribute](../../pulls)

</div>
