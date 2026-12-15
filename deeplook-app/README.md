# DeepLook Agent Studio (final project)
Six agents (Planner, Inbox, Calendar, Research, Strategist, Critic) run a draft-critique-revise loop
(<=3 revisions, 120 s, token cap) with an Approval Gate. Connectors are FIXTURE-ONLY in this version.
## Run locally
    python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
    uvicorn api.index:app --reload      # open http://127.0.0.1:8000
    pytest -q
Optional: copy `.env.example` to `.env` and export LLM_API_KEY (wording polish only; keys stay server-side).
## Deploy (Vercel)
Push to GitHub, import the repo in Vercel, add LLM_* env vars (optional), deploy.
## Limits
Runs are in memory (use Postgres for persistence); Gmail/Calendar/Notion OAuth not implemented yet.
