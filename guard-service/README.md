# Guard service (Laya)

The second layer of the avatar chat's guardrail. It runs [Laya](https://huggingface.co/convaiinnovations/laya)
(Apache-2.0), a non-generative "System 1" decision model: one forward pass answers *"is this message about the
site owner's professional life or this site?"* with a probability.

```
question → 1. regex rules → 2. Laya (this service) → 3. LLM judge → chat model
```

The back-end (`back-end/app/guard.py`) starts Laya and the LLM judge together:

- `P(relevant) <= LAYA_IRRELEVANT_BELOW` → irrelevant, decided by Laya, judge cancelled
- `P(relevant) >= LAYA_RELEVANT_ABOVE` → relevant, decided by Laya, judge cancelled
- anything in between, or this service down/slow → the LLM judge decides

## Run

```bash
cd guard-service
cp .env.example .env          # set LAYA_API_KEY; use the same value in back-end/.env
uv sync                       # CPU-only PyTorch
uv run uvicorn app:app --host 127.0.0.1 --port 8100
```

The first start downloads the English checkpoint (~846 MB) into the Hugging Face cache; later starts load it
from there. CPU is enough: ~0.35 s per question. `POST /v1/relevance` needs `Authorization: Bearer <LAYA_API_KEY>`;
`GET /health` is open.

## Zero-shot behaviour (why the thresholds are where they are)

`uv run python probe.py` compares question phrasings. Without fine-tuning, Laya scores every message low, but
clearly off-topic ones (news, general knowledge, coding requests) land near 0 while portfolio questions sit at
~0.05–0.21. So today Laya confidently rejects obvious junk (`LAYA_IRRELEVANT_BELOW=0.04`) and never approves on
its own (`LAYA_RELEVANT_ABOVE=0.5`): real questions always reach the judge. Fine-tuning on the guard eval set
(TODO) should widen the gap and let Laya decide more.

## Hosting

Not part of the Vercel deploy (the model and PyTorch are too large for a serverless function). Options: a
Hugging Face Space (free CPU) or any small VM. Point the back-end's `LAYA_URL` at it and set `LAYA_API_KEY`;
without `LAYA_URL` the back-end skips this layer and uses the judge alone.
