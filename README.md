# Optimal Travel Route Planner

This is an integrated frontend + backend project.

- `backend/`: FastAPI backend using OSMnx and NetworkX.
- `frontend/`: React + Vite frontend using Leaflet.

## Local run

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Check:

```text
http://127.0.0.1:8000/docs
```

### Frontend

In another terminal:

```bash
cd frontend
npm install
npm run dev
```

Open the Vite URL shown in terminal, usually:

```text
http://127.0.0.1:5173
```

## Deployment model

Deploy backend and frontend separately, but users only need the frontend URL.

### Backend on Render

- Root directory: `backend`
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`

After deployment, test:

```text
https://YOUR-BACKEND.onrender.com/docs
```

### Frontend on Vercel

- Root directory: `frontend`
- Build command: `npm run build`
- Output directory: `dist`

Set this Vercel environment variable:

```text
VITE_API_BASE_URL=https://YOUR-BACKEND.onrender.com
```

Then redeploy the frontend.

## Important note

The frontend no longer hard-codes `127.0.0.1:8000`. It reads the backend base URL from `VITE_API_BASE_URL`, with local fallback to `http://127.0.0.1:8000`.
