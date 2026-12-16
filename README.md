# Collaborative Calendar App

A real-time, collaborative calendar application built with Django and Django Channels.

## Features

- **Multiple Calendars:** Create and manage multiple calendars for different purposes.
- **Public & Private Visibility:** Set your calendars to public to share them with others, or keep them private.
- **Browse & Subscribe:** Discover other users' public calendars, preview their events seamlessly, and subscribe to add them to your "Other Calendars" list.
- **Secure URLs:** Calendar URLs use cryptographically secure UUIDs (e.g., `/calendar/550e8400-e29b-41d4-a716-446655440000/`) preventing unguessable access.
- **Real-time Updates:** Seamless collaboration with real-time event updates across clients using WebSockets (Django Channels).
- **Event Management:** Add, edit, and organize events with properties like title, description, location, start/end times, and color-coding. Includes full support for recurring events (`daily`, `weekly`, `monthly`, `yearly`, and custom `INTERVAL`/`BYDAY` rules) with smart deletion options (single occurrence, this and following, or entire series).
- **Local AI Calendar Assistant:** Integrated floating chatbot powered by a hybrid Python-first deterministic parser and local **Google Gemma 2 2B** via **Ollama** (`127.0.0.1:11434`). Supports natural-language scheduling, calendar-backed tasks, rescheduling, confirmed deletions, recurring rules, availability checks, conflict detection, and real-time WebSocket updates.
- **Offline Operation:** All frontend calendar libraries (`FullCalendar 6.1.11`, `@fullcalendar/rrule`, `rrule 2.8.1`) are vendored locally under `cal/static/cal/vendor/`, and deterministic commands work even when Ollama is offline.
- **Staff/Cadet Permissions:** Internal CME schedules are distributed automatically to all users with staff-only write enforcement and cadet read-only protection.
- **Import/Export:** Easily import and export calendar data using the standard `.ics` (iCalendar) format.
- **User Authentication:** Secure individual user accounts and data privacy.

## Tech Stack

- **Backend:** Python, Django 3.2, Django Channels (WebSockets / Daphne)
- **Local AI:** Ollama (`gemma2:2b`, `127.0.0.1:11434`) + deterministic Python intent parser & semantic validator
- **Database:** SQLite (default `db.sqlite3`, overridable via `CME_DB_PATH`)
- **Frontend:** HTML, CSS, Vanilla JavaScript, vendored FullCalendar 6.1.11 & RRule 2.8.1

## Setup and Installation

### Prerequisites

- Python 3.8+
- pip (Python package installer)

### Local Development Setup

1. **Clone the repository (if applicable)**
   ```bash
   git clone <repository-url>
   cd Calendar
   ```

2. **Set up a Virtual Environment**
   It's highly recommended to use a virtual environment to manage dependencies.
   
   If you encounter an execution policy error on Windows PowerShell when activating the virtual environment, you can set the execution policy for your current user:
   ```powershell
   Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
   ```
   
   Create and activate the virtual environment:
   ```bash
   python -m venv venv
   
   # Windows
   .\venv\Scripts\activate
   
   # macOS/Linux
   source venv/bin/activate
   ```

3. **Install Dependencies**
   ```bash
   pip install -r requirements.txt
   ```
   *(Note: Ensure you have `django`, `channels`, `icalendar`, `python-dateutil`, `pytz` installed)*

4. **Apply Migrations**
   ```bash
   python manage.py migrate
   ```

5. **Run the Development Server**
   ```bash
   python manage.py runserver
   ```

6. **Access the Application**
   Open your browser and navigate to `http://127.0.0.1:8000/`.

## Application Structure

- `cal/`: Main application directory handling models, views, and WebSocket consumers.
  - `models.py`: Defines `Calendar`, `Event`, and chatbot state/confirmation/idempotency models.
  - `views.py`: Handles HTTP requests for rendering the calendar, creating calendars, and ICS import/export.
  - `consumers.py`: Manages WebSocket connections for real-time event creation, updates, and 3-mode recurring deletions.
  - `chatbot/`: Hybrid Python-first + local Gemma 2 2B intent parser, strict semantic validator, service executor, and REST APIs (`/api/chatbot/*`).
- `config/`: Django project configuration directory containing settings, URLs, and ASGI/WSGI entry points.

## Local AI & Portable Deployment

1. **Install & Pull Local Model (one-time):**
   - Install [Ollama](https://ollama.com/) and run `ollama pull gemma2:2b`.
   - Ensure Ollama is serving locally at `http://127.0.0.1:11434`.
2. **Optional Isolated Database:**
   - Set `CME_DB_PATH` to a custom `.sqlite3` path before running `migrate` or `runserver` to keep `db.sqlite3` untouched.
3. **Portable Package Launch:**
   - Extract the portable ZIP and run `.\start_portable.ps1` (creates/uses `venv`, installs `requirements-local.txt`, applies migrations, checks Ollama, and launches `run_server.py`).
