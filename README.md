# Lift Off ✈️

**Vacation is supposed to be a break. Don't make planning it a hassle.**

Lift Off is a trip planner. Type something like *"a relaxed week in Tokyo for two in April, under $6k"* and it plans the whole trip: flights, a place to stay, a day-by-day schedule and a budget.

Made by **Cache Me Outside**.

## What it does

- **Plan by typing (or talking)**: describe your trip and it fills everything in
- **Day-by-day plans**: real places in 15 cities, timed around opening hours
- **Flights, stays and budget**: compare options and see where your money goes
- **Live mode**: countdowns and reminders while you travel (try the demo)
- **Explore**: browse cities by region and vibe
- **Accessible**: dark mode, easy-to-read fonts, read-aloud, works on phones

> Flights and stays are fake sample data. Nothing can actually be booked.

## How to run it

You need **Node.js** and **Python** installed.

**1. Start the backend** (from the main project folder, not inside `backend/`):

```
pip install -r backend/requirements.txt
uvicorn backend.main:app --reload
```

**2. Start the website** (in a second terminal):

```
cd frontend
npm install
npm run dev
```

**3. Open** http://localhost:5173

The website still works if the backend isn't running. You just get typical weather instead of real weather.

Backend tests (no keys and no internet needed), from the main project folder:

```
python -m pytest backend -q
```

## For the backend / API team

The backend runs with no keys at all. Keys only switch on the real services.

| Link | What it gives back |
|---|---|
| `GET /health` | `{"status": "ok"}` so the site knows the backend is on |
| `GET /weather?location=...&start_date=...&end_date=...` | Real weather for those dates (dates look like `2026-04-11`) |
| `GET /flights`, `GET /stays` | Options from the chosen travel provider. The header `X-Data-Source` says `sample` or `duffel`. The sample provider returns empty lists |
| `POST /stays/rank`, `/flights/rank`, `/activities/rank`, `/restaurants/rank` | The best options first, each with a `score`. Also returns `weights`, `weights_source` (`custom`, `ai` or `preset`) and a `warning` |
| `GET /data-source` | Which travel provider and weights source are active right now |
| `/signup`, `/login`, `/me`, `/logout`, `/trips` | Accounts and saved trips |

Good to know:

- Real weather needs a Geoapify key. Copy `backend/.env.example` to `.env` and fill in what you have. Every variable in that file has a one-line comment.
- In deployment, set `CORS_ORIGINS` to a comma-separated list of allowed site origins, such as `https://your-site.example`.
- The website reads these weather fields: `temperature_2m_max`, `temperature_2m_min`, `precipitation_sum`, `sunshine_duration`. **Tell the frontend team before renaming them.**
- **Travel data provider** (`backend/services/providers.py`): set `TRAVEL_PROVIDER=duffel` and `DUFFEL_API_KEY` to use [Duffel](https://duffel.com/docs) for flights and stays. Flights need 3-letter airport codes. Stays find the place with Geoapify, so they also need `GEOAPIFY_API_KEY`. Prices come back in the provider's currency (the `currency` field); nothing is converted. Without both variables, the sample provider is used.
- **AI ranking weights** (`backend/services/ai_weights.py`): send `request_text` (and optionally `trip`) to a rank route and a Claude model suggests the weights. They are blended with the preset and cleaned, so a bad answer cannot break ranking. It needs `ANTHROPIC_API_KEY`; the model defaults to `claude-haiku-5-5` and can be changed with `CLAUDE_MODEL`. With no key, or on any error or timeout, the preset weights are used and `weights_source` says `preset`. Only the trip text and the trip's destination, days, travelers and budget are sent to the model.
- **What has and has not been tested:** the ranking, routes, login and database are tested for real. The Duffel provider and the Claude call are tested against **mocked responses only**. They have **not been run against the live services**, so field names and behaviour on the real services are unconfirmed until someone runs them with real keys.
- On the website itself, flights, stays, places and prices are still sample data from `frontend/src/data/` and `frontend/src/engine/`, and it does not call the ranking or travel-data routes yet (it does use the weather, account and trip routes).
- Tests run on every push and pull request (`.github/workflows/backend-tests.yml`).

## Built with

React + Vite (website) · FastAPI + Python (backend) · Geoapify + Open-Meteo (weather) · optional: Duffel (flights, stays) and the Claude API (ranking weights), both off unless you add keys
