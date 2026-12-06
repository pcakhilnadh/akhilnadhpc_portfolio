# akhilnadhpc portfolio

Monochrome NeoPOP portfolio with an interactive 3D avatar. Installable as a PWA.

## Stack

Two parts in one repo, deployed together on Vercel (a `front-end/` + `back-end/` services project):

- **front-end/**: Vite + React 19 + TypeScript
- three.js via `@react-three/fiber` (lazy-loaded; the page paints before 3D loads)
- `vite-plugin-pwa` (Workbox) for offline + install
- Plain CSS design tokens, no UI framework
- **back-end/**: FastAPI (Python 3.13, managed with `uv`): the avatar chat (`/api/v1/chat`, streamed
  LLM replies) and visitor insights (`/api/v1/insights`, GA4); every route is versioned under `/api/v1`

## Structure

```
vercel.json                 two services: /api/* goes to back-end/, everything else to front-end/
back-end/
  index.py                  Vercel entrypoint (index:app)
  app/
    main.py                 FastAPI app: mounts each API version at /api/<v>, plus /api/version
    versions.py             API versions (v1 today) and the routers in each
    config.py               settings from env vars / back-end/.env (see .env.example)
    db.py                   Supabase Postgres connection (SQLAlchemy); /api/v1/health checks it
    models.py               tables: users, chat_sessions, chat_messages, portfolio_chunks, eval_runs
    indexing.py             turns front-end/src/data/*.json into RAG chunks (never personal.json)
    rag.py                  hybrid retrieval: pgvector + full-text, merged with reciprocal rank fusion
    chatlog.py              saves each question + reply (guard verdict, model, tokens, sources)
    llm.py                  model connectors per role (chat + fallback, guard, eval): OpenAI-compatible / Anthropic
    embeddings.py           embeddings connector (EMBED role)
    persona.py              the avatar's system prompt (RAG context plugs in here)
    guard.py                relevance guard: rules → Laya → LLM judge, before the chat model
    laya_client.py          calls the guard service (Laya) for a relevance probability
    quick.py                rule-based replies to obvious questions (hi, projects, skills, contact), no LLM
    ratelimit.py            per-IP limits for /api/v1/chat
    routers/health.py       GET /api/v1/health: API up + database connected?
    routers/chat.py         POST /api/v1/chat: question + recent turns in, reply streamed as text
    routers/insights.py     GET /api/v1/insights: GA4 totals (service account)
  migrations/               Alembic migrations (uv run alembic upgrade head)
  scripts/check_connectors.py  pings every configured model + the database
  scripts/index_portfolio.py   embeds the site's data into portfolio_chunks
  tests/                    uv run pytest
guard-service/              Laya relevance classifier (FastAPI, CPU PyTorch); see guard-service/README.md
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
      api.ts                streams replies from POST /api/v1/chat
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
2. Click: the portrait and name give way to the **chat view**. Wide screens: the avatar on the left, the conversation on the right. Phones: the avatar sits in the bottom-left corner beside its newest line. The 3D chunk and model load meanwhile (hovering the button warms them); the avatar then nods and greets. Questions go to the back-end (`/api/v1/chat`) and the reply streams in word by word. With no LLM configured the back-end answers with a fixed line.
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
cp .env.example .env               # fill in keys; with CHAT_PROVIDER=offline it runs without any
uv sync
uv run alembic upgrade head        # create / update the Supabase tables
uv run python -m scripts.index_portfolio   # embed the site's data for RAG (re-run when data changes)
uv run uvicorn app.main:app --reload --port 8000
uv run pytest                      # tests
```

API docs: http://localhost:8000/docs · health: http://localhost:8000/api/v1/health · version: http://localhost:8000/api/version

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

## Models (all swappable in config)

Every model is a connector for one role, configured with the same fields in `back-end/.env`
(`<ROLE>_PROVIDER`, `_BASE_URL`, `_MODEL`, optional `_API_KEY`, `_MAX_TOKENS`, `_EXTRA_BODY`; see
`back-end/.env.example`). Swapping a model is a config change; any OpenAI-compatible API works, and Claude via
`<ROLE>_PROVIDER=anthropic`. Keys are shared: a role picks `DEEPSEEK_API_KEY` or `NVIDIA_API_KEY` from its base URL's host.

| Role | Model now | Where | Cost |
|---|---|---|---|
| `CHAT` | `deepseek-flash` (thinking off) | DeepSeek | pay per token |
| `CHAT_FALLBACK` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | NVIDIA NIM | free tier |
| `GUARD` (relevance judge) | `nvidia/nemotron-3.5-bolt-e4b` | NVIDIA NIM | free tier |
| `EMBED` | `nvidia/nemotron-3.5-embed-1b`, 1024 dims | NVIDIA NIM | free tier |
| `EVAL` (RAGAS grader) | `nvidia/nemotron-3.5-super-vl-120b-a12b` | NVIDIA NIM | free tier |

If `CHAT` is down, times out or errors before its first word, the same request goes to `CHAT_FALLBACK`
(replies carry `X-LLM-Model` and `X-LLM-Fallback`). Check every connector at once:

```bash
cd back-end
uv run python -m scripts.check_connectors
```

Set a monthly spending limit at each paid provider: the built-in per-IP limit counts per server instance only.

### Case studies and sign-in

Project cards are public (`front-end/src/data/projects.json`: title, short description, dates, stack, links, key
numbers). The case-study write-up (overview, problem, approach, steps, models, impact) lives only in Supabase
(`project_details`), so it is neither in the site bundle nor in this public repo, and
`GET /api/v1/projects/{slug}` serves it to authorised visitors only.

Sign-in is Google, the same scheme as MyMoney (`back-end/app/auth.py`): the browser sends a Google ID token to
`/api/v1/auth/login`, which returns a 15-minute access token and sets a 30-day httpOnly refresh cookie (only hashes
are stored, in `auth_sessions`). "Authorised" = signed in and, if `PROJECT_DETAILS_ALLOWED` is set, on that list.
Until `GOOGLE_CLIENT_ID` is set, the "Case study" buttons show a lock and the login popup's button is disabled.

Editing a case study:

```bash
cd back-end
uv run python -m scripts.project_details pull     # Supabase -> back-end/private/project_details.json (git-ignored)
# edit the file, then
uv run python -m scripts.project_details push
uv run python -m scripts.index_portfolio          # so the chatbot knows the change
```

### Quick answers

Even before the guard, `back-end/app/quick.py` answers the obvious questions with rules and no model call:
greetings, "how are you", thanks, goodbyes, "what can you do", projects ("what projects have you built?",
"recent projects"), experience, skills, ML models, contact and location. Data answers link to their section of
the page and end with a question inviting the visitor to dig deeper, which is where the model takes over. The
chat's two starter cards (picked at random) are all quick-answerable. Patterns match the whole (short) message,
so anything more specific still goes to the model; facts come from the same `portfolio_chunks` as RAG, so they
follow the site data after re-indexing.

### Relevance guard

Before a question reaches the chat model, `back-end/app/guard.py` decides whether the avatar should answer it.
Only questions about my skills, projects, experience, education, where I'm based, contact, or this site get through:

1. **Rules** (instant, free): regexes catch the obvious cases: asking for API keys or passwords (`secrets`),
   trying to override the avatar's instructions or read its prompt (`injection`), private details like
   home address or family (`personal`). Greetings always pass. The patterns are tuned for precision, so a
   real question is never blocked by a rule; anything unclear goes to the judge.
2. **Laya** (`guard-service/`, ~0.35 s on CPU): a non-generative decision model answers "is this about me or this
   site?" with a probability. Confident answers decide (`LAYA_IRRELEVANT_BELOW` / `LAYA_RELEVANT_ABOVE`); unsure ones
   go on. Zero-shot it reliably rejects obvious junk (news, general knowledge, coding requests) and leaves real
   questions to the judge.
3. **LLM judge**: a small, fast model (the `GUARD` role) classifies the question into `relevant`, `off_topic`, `secrets`, `injection` or
   `personal`, as schema-constrained JSON. It sees the last two turns, so "tell me more" still counts as relevant.

Laya and the judge start together and the judge is cancelled when Laya is confident, so the extra layer adds no
wait. Blocked questions get a short in-character reply and never reach the chat model, so they cost nothing
beyond the judge call. If the judge is down the guard fails open, because the chat prompt still refuses off-topic
requests. Every reply carries `X-Guard-Category`, `X-Guard-Layer` and `X-Guard-Reason` headers for debugging
(each reply shows small tags: relevant / irrelevant, what answered it and what caught it). Without `LAYA_URL` Laya is
skipped; with `GUARD_PROVIDER=none` the judge is skipped too.

## Data (Supabase)

Created by Alembic (`back-end/migrations`), with Row Level Security on every table so Supabase's public API
can't read them (the back-end connects as the table owner).

| Table | Holds |
|---|---|
| `users` | signed-in people (for the coming login: email, provider + subject) |
| `chat_sessions` | one conversation; owned by an anonymous browser (`visitor_id`) today, by a user once login exists |
| `chat_messages` | every question and reply: guard verdict, model, fallback, tokens, latency, RAG sources |
| `portfolio_chunks` | the RAG index: one row per project / job / skill group / ..., `vector(1024)` (HNSW) + full-text (GIN) |
| `eval_runs` | results of offline evals |

Each answer: the guard and retrieval run in parallel; retrieval embeds the question, ranks chunks by vector
similarity and by full-text match, merges the two rankings (reciprocal rank fusion) and passes the top 5 to the
chat model. After the reply, the turn is saved in the background. Re-run `scripts.index_portfolio` after
editing `front-end/src/data`; only changed chunks are re-embedded.

## TODO

- **Login**: fill `chat_sessions.user_id` / `chat_messages.user_id` from the signed-in user; show a user their history.
- **Laya**: fine-tune it on the guard eval set and recalibrate, so it can approve as well as reject; host the
  guard service (Hugging Face Space) and set `LAYA_URL` on Vercel.
- **Evals**: guard (precision/recall, per layer), retrieval (hit@5, MRR), RAGAS (faithfulness, answer relevancy,
  context precision/recall) graded by the `EVAL` role; results in `eval_runs` and this README.

## Deploy (Vercel)

`vercel.json` builds `front-end/` and `back-end/` as two services in one project (Vercel "services", in beta);
`/api/*` goes to FastAPI, everything else to the site. Keep the project's Root Directory at the
repository root. Environment variables: `VITE_RESUME_PHONE` (front-end build), `DATABASE_URL` (Supabase pooler string), `IP_HASH_SALT`, the shared keys and model variables above, and
the GA4 ones (`GA_PROPERTY_ID`, `GOOGLE_CLIENT_EMAIL`, `GOOGLE_PRIVATE_KEY`) for insights.
