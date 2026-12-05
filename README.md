# akhilnadhpc portfolio

Monochrome NeoPOP portfolio with an interactive 3D avatar. Installable as a PWA.

## Stack

Two parts in one repo, deployed together on Vercel (a `front-end/` + `back-end/` services project):

- **front-end/**: Vite + React 19 + TypeScript
- three.js via `@react-three/fiber` (lazy-loaded; the page paints before 3D loads)
- `vite-plugin-pwa` (Workbox) for offline + install
- Plain CSS design tokens, no UI framework
- **back-end/**: FastAPI (Python 3.13, managed with `uv`): the avatar chat (`/api/chat`, streamed
  LLM replies) and visitor insights (`/api/insights`, GA4)

## Structure

```
vercel.json                 two services: /api/* and /health go to back-end/, everything else to front-end/
back-end/
  index.py                  Vercel entrypoint (index:app)
  app/
    main.py                 FastAPI app: routers + /health
    config.py               settings from env vars / back-end/.env (see .env.example)
    llm.py                  LLM providers: offline (default), any OpenAI-compatible API, Anthropic
    persona.py              the avatar's system prompt (RAG context plugs in here)
    ratelimit.py            per-IP limits for /api/chat
    routers/chat.py         POST /api/chat: question + recent turns in, reply streamed as text
    routers/insights.py     GET /api/insights: GA4 totals (service account)
  tests/                    uv run pytest
front-end/                  (paths below are inside front-end/)
src/
  App.tsx                   app shell: Navbar + Home + Footer
  pages/
    Home.tsx                the inner app: intro view (portrait + personal info) or chat view (home.css)
  components/layout/
    Navbar.tsx              top bar (nav + hamburger appear once config/site.ts navLinks has entries)
    Footer.tsx              one thin line: name + repo link
  features/
    chat/
      Chat.tsx              the conversation view shown after "Say hi": 3D avatar (left, or a corner
                            medallion on phones) + ChatPanel; the one place to build AI reply / STT / TTS
      ChatPanel.tsx         messages, suggested questions, text box, close (✕ / Esc)
      api.ts                streams replies from POST /api/chat
      SayHiButton.tsx       the intro's "Say hi to my avatar" button
    profile/
      PersonalInfo.tsx      right side: role / location tags, name, intro
    avatar/
      Avatar.tsx            the avatar area: hosts Avatar2D + Avatar3D and crossfades between them
      Avatar2D.tsx          static portrait (resting state, no-WebGL fallback)
      Avatar3D.tsx          lazy-loaded 3D avatar (mounts on open, unmounts on close)
      AvatarStage.tsx       <Canvas>, framing rig, pointer tracking (inside Avatar3D)
      controller.ts         avatar state (supported / active / ready) + commands: open(), close(), play(), say()
      useAvatarState.ts     React hook for that state
      stageLoader.ts        lazy-loads the 3D chunk; preloads it on button hover
      framing.ts            per-layout placement (mobile/tablet/wide)
      scene/                Head (GLB rig), RollNeck (turtleneck), Halo, Papers, Backdrop, monochrome shader
  config/site.ts            what the site shows, derived from data/profile.json (+ nav links)
  data/                     all site content as JSON (+ schemas, types, tiny loaders); see data/README.md
  hooks/                    layout, media-query and PWA-install hooks
  styles/                   tokens, base, NeoPOP primitives (component styles live next to components)
public/
  models/akhil-head.glb     optimised runtime model (meshopt + WebP, ~0.8 MB)
  images/                   poster + social preview
design/avatar/              source art: .blend, source GLB, references (not shipped)
```

## Avatar flow

1. The page shows the static portrait and a **Say hi to my avatar** button. Nothing 3D is downloaded.
2. Click: the portrait and name give way to the **chat view**. Wide screens: the avatar on the left, the conversation on the right. Phones: the avatar sits in the bottom-left corner beside its newest line. The 3D chunk and model load meanwhile (hovering the button warms them); the avatar then nods and greets. Questions go to the back-end (`/api/chat`) and the reply streams in word by word. With no LLM configured the back-end answers with a fixed line.
3. **✕** (or Esc) unmounts the 3D stage and returns to the portrait, name and button.
4. Devices without WebGL keep the portrait and are not offered the button.

## Avatar model

Regenerate the runtime model after exporting from Blender:

```bash
npx @gltf-transform/cli optimize design/avatar/akhilnadhpc.source.glb front-end/public/models/akhil-head.glb \
  --compress meshopt --texture-compress webp --texture-size 1024 \
  --join false --flatten false --instance false --simplify false
```

Node names `CharacterRoot`, `Head`, `Eye_L/R`, `Lid_L/R` and clips `Nod`, `Shake`,
`LookAround`, `Blink` are used by the scene and must be kept.

## Run it locally

Back-end (needs [uv](https://docs.astral.sh/uv/)):

```bash
cd back-end
cp .env.example .env               # optional: pick an LLM provider; works offline without it
uv sync
uv run uvicorn app.main:app --reload --port 8000
uv run pytest                      # tests
```

API docs: http://localhost:8000/docs · health: http://localhost:8000/health

Front-end (in a second terminal):

```bash
cd front-end
npm install
npm run dev        # http://localhost:5000 (proxies /api to the back-end on :8000)
npm run check:data # validate the JSON data files
npm run build      # data check + type-check + production build + service worker
npm run preview
npx pwa-assets-generator   # regenerate icons from public/logo.svg
```

## LLM for the avatar

Set in `back-end/.env` locally, and in Vercel > Settings > Environment Variables for the live site:

| `LLM_PROVIDER` | Also set | Notes |
|---|---|---|
| `offline` (default) | nothing | fixed reply, no keys, no cost |
| `openai` | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | any OpenAI-compatible API: Groq, OpenRouter, Together, DeepSeek, NVIDIA NIM, local Ollama (`http://localhost:11434/v1`) |
| `anthropic` | `ANTHROPIC_API_KEY` (`LLM_MODEL` optional) | Claude via the official SDK |

Set a monthly spending limit at the provider: the built-in per-IP limit counts per server instance only.

## Deploy (Vercel)

`vercel.json` builds `front-end/` and `back-end/` as two services in one project (Vercel "services", in beta);
`/api/*` and `/health` go to FastAPI, everything else to the site. Keep the project's Root Directory at the
repository root. Environment variables: `VITE_RESUME_PHONE` (front-end build), the LLM variables above, and
the GA4 ones (`GA_PROPERTY_ID`, `GOOGLE_CLIENT_EMAIL`, `GOOGLE_PRIVATE_KEY`) for insights.
