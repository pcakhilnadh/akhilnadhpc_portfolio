/**
 * Where the FastAPI back-end lives. Every call goes through the current API version,
 * e.g. `${API_ROOT}/chat` = /api/v1/chat (see back-end/app/versions.py).
 * Same origin in production (vercel.json routes /api to the back-end); in `npm run dev`
 * Vite proxies /api to http://localhost:8000.
 */
export const API_ROOT = "/api/v1";
