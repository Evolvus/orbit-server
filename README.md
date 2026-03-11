# Evolvus Orbit Server (FastAPI + MongoDB)

Standalone backend project (outside `corp-portal`) that replaces the Node API stub.

## Tech
- FastAPI
- MongoDB (via `pymongo`)

## Run
1. Start MongoDB on `mongodb://127.0.0.1:27017` (or set `MONGO_URI`).
2. Create a virtual environment and install dependencies:
   - `python3 -m venv .venv`
   - `source .venv/bin/activate`
   - `pip install -r requirements.txt`
3. Configure env:
   - `cp .env.example .env`
4. Start server:
   - `uvicorn app.main:app --reload --host 127.0.0.1 --port 4000`

## API Coverage
Implements all existing stub APIs under `/api`:
- Auth session
- Settings (date format, domain allowlist, employees, projects, config lists)
- Dashboard
- Travel workflow APIs
- Geo city search

## Notes
- Database is auto-seeded on first startup.
- City autocomplete uses `app/data/cities.json.gz` from dr5hn dataset.
- JWT auth is enforced for all `/api/*` routes except:
  - `POST /api/auth/session`
  - `GET /api/health`

## Cleanup Script
- Clear default Orbit collections:
  - `python scripts/cleanup_orbit_db.py --yes`
- Drop the full Orbit database:
  - `python scripts/cleanup_orbit_db.py --drop-db --yes`
