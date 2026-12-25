# RIA assistant (prototype build)

> **Sanitised reference implementation.** This is a public copy of a private client project. Client, product and people names, hosts, keys and all data are replaced with made-up values; no client data, screenshots or source files are included. Git history starts fresh.


AI chat for RIAs: pick a customer, ask a library prompt or type a question, and see the reasoning steps and the answer.
Customer data is stored as structured JSON in `data/customers/` (no database).

## Run

Create `.env` in the project root (copy `.env.example`) and paste your key: `ANTHROPIC_API_KEY=sk-ant-...`

Backend (FastAPI), from the project root:

```
pip install -r backend/requirements.txt
cd backend
python -m uvicorn app.main:app --reload --port 8000
```

Frontend (React + Vite) in a second terminal:

```
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 (Vite proxies `/api` to the backend on port 8000).
Without the frontend dev server, http://localhost:8000 serves the already built app from `frontend/dist`. Rebuild it with `npm run build` in `frontend`.

Without a key the app still works: tables and figures are built in code and a computed summary is shown. The key adds the written explanation and open typed questions.
(`start.bat` is an optional shortcut and can be ignored.)

## Settings (`.env`)

- `ANTHROPIC_API_KEY` your key
- `VED_MODEL` model id (default `claude-sonnet-5-5`; change if your account uses another id)
- `VED_EFFORT` reasoning effort (default `medium`)
- `VED_WHATIF_MODEL` / `VED_WHATIF_EFFORT` model and effort for open what-if questions (default `claude-opus-5-5`, `medium`)

## Database (MongoDB)

With `MONGO_HOST`, `MONGO_USER`, `MONGO_PASSWORD`, `MONGO_AUTH_SOURCE` and `MONGO_DB` set in `.env`, customers are read from `<MONGO_DB>.customers` (one document per customer, `_id` = `meta.id`) and chats are saved to `<MONGO_DB>.chats` (`_id` = chat id). A customer is read fresh from the database each time it is selected. `/api/health` shows `storage` and whether the database answers.

To load or refresh the database from the local files: `cd backend && python seed_mongo.py` (add `--no-chats` for customers only). It replaces documents by id and leaves the files untouched. Set `VED_STORAGE=files` to go back to the JSON files; the tests always use the files.

## Scenario planning (Advise → Scenario Planning)

Ten ready-made what-ifs run on a Monte Carlo engine ported from the What-If Studio (`backend/app/scenario.py`): car, home, education abroad, supporting parents, retiring earlier or later, loss of income, a market crash before retirement, raising or cutting the SIP, a large medical bill, and prepaying a loan against investing. Investable assets, SIP, living costs, EMIs and the liquid reserve come from the customer JSON. Age, retirement age and retirement spending are not in the workbooks, so the chat asks for them with an inline form (or a typed reply) and remembers them for that chat only.

Any other what-if ("what if he takes a sabbatical and then buys a flat?") goes to `VED_WHATIF_MODEL`, which reads the stored data, runs the same engine as a tool, calculates with the calculator, asks for missing inputs with a form, and shows its reasoning summary in the steps. Figures it writes that cannot be traced to the data, the engine or the calculator are flagged under the answer.

## Layout

- `data/customers/*.json` stored customer data (edit or add files; restart or call POST /api/reload)
- `data/chats/` saved chats (created at run time)
- `backend/app/` FastAPI: prompt handlers (`prompts.py`), calculations (`analysis.py`), scenario engine (`scenario.py`), number checker (`verify.py`), Claude calls (`llm.py`, `agent.py`, `whatif.py`), flow (`engine.py`)
- `frontend/` React + Vite source; `frontend/dist` is the built app served by the backend
- Frontend dev: `cd frontend && npm install && npm run dev` (proxies /api to port 8000)
- Tests: `cd backend && python -m pytest tests`

## Deploy: frontend on Vercel, backend elsewhere

1. **Backend** (Render, Railway, Fly or any Docker host). Deploy this repo's root `Dockerfile`. Set these environment variables on the host (never commit them):
   `ANTHROPIC_API_KEY`, `VED_MODEL`, `VED_EFFORT`, and `VED_CORS_ORIGINS=https://<your-vercel-site>.vercel.app`.
   Check `https://<backend-host>/api/health` returns `"ok":true`.
2. **Frontend** (Vercel). In the `frontend` folder run `vercel` (first time: set Root Directory to `frontend` if linking the whole repo). Add the environment variable `VITE_API_BASE=https://<backend-host>` for Production, then `vercel --prod`. It is read at build time, so redeploy after changing it.
3. If you change the Vercel site address, update `VED_CORS_ORIGINS` on the backend and restart it.

Notes: saved chats and the answer cache are files on the backend host's disk, so they are lost whenever the host rebuilds or restarts unless you attach a persistent disk and point `VED_DATA_DIR` at it. The API has no login, so anyone who knows the backend URL can use your Anthropic key.
