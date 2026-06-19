# Drawdown Governor — web dashboard

Dependency-free static site. Two ways to run it:

- **On the VPS** alongside the agent: `uvicorn dashboard.server:app --port 8080` serves
  this directory at `/` and the live API at `/api/state`. Open the host directly.
- **On Vercel** as the public demo/visualization: deploy this `web/` directory (the repo
  `vercel.json` sets `outputDirectory: web`). With no backend it renders **demo data** so
  judges always see a working dashboard.

## Pointing the Vercel site at a live agent

The API and the static site are decoupled. To show live data on the Vercel page, point it
at the VPS API (which sends permissive CORS headers):

- Add `?api=https://your-vps:8080` to the URL, **or**
- Click **⚙︎ API** and paste the base URL (stored in `localStorage`).

The page polls `/api/state` every 15s in live mode; demo mode is static. Restrict who can
reach the API with `DG_CORS_ORIGINS` on the server if you don't want it fully public.

The dashboard is **read-only** by design — the agent is set-and-watch and cannot be steered
from here.
