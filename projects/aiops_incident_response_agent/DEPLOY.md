# Deploying the web app (public URL)

The web app is deployed in two parts:

| Part | Where | Why |
|------|-------|-----|
| Backend (FastAPI, port 8004 locally) | **Render** | Runs for minutes per incident, keeps run state in memory and streams progress. That needs a long-running server, which Vercel's short-lived functions don't provide. |
| Frontend (React + Vite) | **Vercel** | Static site; free and fast. |

Deploy the backend first, because the frontend needs its URL.

---

## Before you start

1. Push this branch to GitHub (or merge it into the branch you deploy from).
2. In your OpenRouter account, **set a spending limit** on the API key you will use. The public URL lets anyone start runs, and each run makes many model calls.

---

## Step 1 — Backend on Render

1. Sign in at https://render.com with GitHub.
2. Choose **New → Blueprint** and select the `outskill-ai-lab` repository and the branch to deploy.
   Render reads `render.yaml` from the repository root and creates the service `aiops-incident-agent-api`.
3. When asked for the secret values, enter:
   - `OPENROUTER_API_KEY` — your OpenRouter key.
   - `ALLOWED_ORIGINS` — leave a placeholder such as `https://example.com` for now; you will set it in Step 3.
4. Click **Apply** and wait for the deploy to finish (about 2–4 minutes).
5. Copy the service URL, e.g. `https://aiops-incident-agent-api.onrender.com`.
6. Check it: open `<service URL>/health` — it should show `{"status":"ok"}`.

Optional settings (Render → service → Environment):

| Variable | Default | Meaning |
|----------|---------|---------|
| `OPENROUTER_MODEL` | `openai/gpt-5-mini` | Model used by all agents |
| `MAX_RUNS_PER_HOUR` | `20` | Runs allowed to start per hour, across all visitors |
| `MAX_CONCURRENT_RUNS` | `2` | Runs allowed at the same time |

> Free plan note: the backend sleeps after about 15 minutes without traffic. The first visit after that takes 30–60 seconds while it wakes up. A paid instance avoids this.

---

## Step 2 — Frontend on Vercel

1. Sign in at https://vercel.com with GitHub.
2. **Add New → Project**, import the `outskill-ai-lab` repository.
3. Set **Root Directory** to `projects/aiops_incident_response_agent/frontend`.
   Vercel detects Vite; keep the default build command (`npm run build`) and output directory (`dist`).
4. Under **Environment Variables**, add:
   - `VITE_API_URL` = your Render URL from Step 1 (no trailing slash needed).
5. Click **Deploy**. Copy the production URL, e.g. `https://aiops-incident-agent.vercel.app`.

---

## Step 3 — Allow the frontend to call the backend

1. In Render → service → **Environment**, set `ALLOWED_ORIGINS` to the Vercel URL from Step 2,
   e.g. `https://aiops-incident-agent.vercel.app` (no trailing slash).
   To allow more than one address, separate them with commas.
2. Save; Render redeploys automatically.
3. Open the Vercel URL, pick a scenario, and watch the run.

Vercel preview deployments get their own URLs; add them to `ALLOWED_ORIGINS` if you want previews to work too.

---

## Troubleshooting

| Symptom | Likely cause |
|---------|--------------|
| "Could not load scenarios from the API" | Backend asleep (wait a minute and retry), wrong `VITE_API_URL`, or the Vercel URL missing from `ALLOWED_ORIGINS`. After changing `VITE_API_URL`, redeploy on Vercel — the value is built into the site. |
| Run starts but fails straight away | `OPENROUTER_API_KEY` missing or invalid, or the OpenRouter spending limit reached. Check Render → Logs. |
| "Another run is in progress" / "hourly run limit" | The budget limits above; raise them in Render if needed. |
| Page not found when refreshing a run page | `vercel.json` is missing from the frontend folder. |

## Limitations

- Run history lives in server memory: it is lost when the backend restarts or sleeps, and the backend must run as a single instance with one worker (as configured).
- There is no login; anyone with the URL can start runs. The run limits and the OpenRouter spending limit are the cost controls.
