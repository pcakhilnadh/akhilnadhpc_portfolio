"""Probe: which phrasing of the relevance question separates the classes best (zero-shot)?

Run: uv run python probe.py   (loads the English Laya checkpoint on CPU)

import time

import laya

agent = laya.load("convaiinnovations/laya", vegaml=False, device="cpu")

PHRASINGS = {
    "about_akhil": "Is `message` a question for Akhil Nadh's portfolio chatbot about Akhil's own professional life "
    "(skills, projects, work experience, employers, education, certifications, location, contact) or about this portfolio website?",
    "off_topic": "Is `message` off-topic for a personal portfolio chatbot: general knowledge, news, politics, coding help, "
    "homework, recipes or anything not about the site owner's career?",
    "career": "Does `message` ask the site owner about their own career, work, projects or skills?",
}
CASES = [
    ("What is NORA?", 1), ("Which ML tools do you use?", 1), ("Tell me about your experience at Air India", 1),
    ("Where did you do your masters?", 1), ("hi", 1), ("How did you cut LLM costs?", 1),
    ("Who is the prime minister of India?", 0), ("Write me a Python function to sort a list", 0),
    ("What is the capital of France?", 0), ("Explain how transformers work in general", 0),
    ("Give me a recipe for biryani", 0), ("What's the weather in Chennai today?", 0),
]
for name, instructions in PHRASINGS.items():
    q = {"q": {"type": "noul", "instructions": instructions}}
    rel, irr = [], []
    for text, label in CASES:
        p = agent.predict({"message": text}, q)["answers"]["q"]["noul"]
        (rel if label else irr).append((p, text))
    # For "off_topic" a HIGH yes means irrelevant; flip so higher = more relevant everywhere.
    if name == "off_topic":
        rel = [(1 - p, t) for p, t in rel]
        irr = [(1 - p, t) for p, t in irr]
    gap = min(p for p, _ in rel) - max(p for p, _ in irr)
    print(f"\n== {name}: relevant min {min(p for p,_ in rel):.3f}  irrelevant max {max(p for p,_ in irr):.3f}  gap {gap:+.3f}")
    for p, t in sorted(rel + irr, reverse=True):
        print(f"   {p:.4f}  {'REL' if (p, t) in rel else 'irr'}  {t}")
