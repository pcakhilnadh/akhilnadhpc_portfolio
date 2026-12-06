"""Quick answers: the obvious questions answered by rules, with no LLM call at all.

Greetings, "how are you", thanks, goodbyes, "what can you do", "recent projects", "how can I
contact you" and "where are you based" come up constantly and have one right answer. Matching
them here is instant and free, and saves the guard, retrieval and chat model a round trip.

Patterns match the WHOLE message (short, plain questions only), so anything more specific,
like "what did you build with LangGraph in your recent projects?", still goes to the model.
Facts (project names and dates, email, links, city) come from the same portfolio_chunks the
RAG index uses, so they stay in step with the site's data after re-indexing. If the database
isn't reachable, the data-backed intents step aside and the model answers instead.
"""

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from app.config import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class QuickAnswer:
    intent: str
    reply: str
    # A section of the page that has the full story, shown under the reply as a link.
    link_href: str | None = None
    link_label: str | None = None


# ---------------------------------------------------------------- facts from the index

_FACTS_TTL = 600.0  # seconds, like the guard's name list
_facts_cache: tuple[float, list[tuple[str, str, str]] | None] = (0.0, None)


def _load_facts() -> list[tuple[str, str, str]] | None:
    """(kind, title, content) for the profile, projects, jobs and skill groups; None without a database."""
    from sqlalchemy import text

    from app.db import get_engine

    engine = get_engine()
    if engine is None:
        return None
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT kind, title, content FROM portfolio_chunks WHERE kind IN ('profile', 'project', 'experience', 'skills') ORDER BY id")
        ).all()
    return [(r[0], r[1], r[2]) for r in rows]


def portfolio_facts() -> list[tuple[str, str, str]] | None:
    global _facts_cache
    loaded_at, facts = _facts_cache
    if facts is None or time.monotonic() - loaded_at > _FACTS_TTL:
        try:
            facts = _load_facts()
        except Exception as err:  # noqa: BLE001 - the model answers instead
            log.warning("quick: could not load portfolio facts: %s", err)
            facts = None
        _facts_cache = (time.monotonic(), facts)
    return facts


def fields(content: str) -> dict[str, str]:
    """The 'Label: value' lines of a chunk (app/indexing.py writes them), first value per label."""
    out: dict[str, str] = {}
    for line in content.splitlines():
        label, sep, value = line.partition(": ")
        if sep and label and label not in out:
            out[label.strip()] = value.strip()
    return out


def _started(period: str | None) -> datetime | None:
    """'Oct 2026 - Present' -> 2026-10-01."""
    if not period:
        return None
    try:
        return datetime.strptime(period.split(" - ")[0].strip(), "%b %Y")
    except ValueError:
        return None


# ---------------------------------------------------------------- answers

def _greeting(s: Settings, facts) -> str:
    return "Hi there! Ask me anything about my work, projects, skills, or how to get in touch."


def _how_are_you(s: Settings, facts) -> str:
    return "Doing great, thanks for asking! Happy to tell you about my projects, skills or experience. What would you like to know?"


def _thanks(s: Settings, facts) -> str:
    return "You're welcome! Anything else you'd like to know about my work?"


def _bye(s: Settings, facts) -> str:
    return "Thanks for stopping by! If you'd like to work together, the Contact section is the best way to reach me."


def _capabilities(s: Settings, facts) -> str:
    return (
        f"I'm {s.persona_name}'s avatar. I can tell you about my projects, the tools and skills I use, my work "
        "experience and education, or how to get in touch. Try asking about a project by name."
    )


# Replies with lists use one item per line: "1. " for ordered things (newest project first),
# "• " otherwise. The chat renders each line separately, with a hanging indent for items.
BULLET = "• "


def _period(f: dict[str, str]) -> str:
    """'Oct 2026 - Present' -> ' (Oct 2026 – present)', or '' when there are no dates."""
    start, _, end = f.get("Period", "").partition(" - ")
    if not start:
        return ""
    if not end or end == start:  # one month: "Oct 2026", not "Oct 2026 – Oct 2026"
        return f" ({start})"
    return f" ({start} – {end.replace('Present', 'present')})"


def _lines(intro: str, items: list[str], outro: str, numbered: bool = False) -> str:
    marks = [f"{i}. " for i in range(1, len(items) + 1)] if numbered else [BULLET] * len(items)
    return "\n".join([intro, *(m + item for m, item in zip(marks, items)), outro])


def _of(facts, kind: str) -> list[dict[str, str]]:
    return [fields(c) for k, _, c in facts or [] if k == kind]


def _projects(s: Settings, facts) -> str | None:
    projects = _of(facts, "project")
    dated = []
    for f in projects:
        if (start := _started(f.get("Period"))) and f.get("Project"):
            # "NORA: Agentic AI Digital Worker for ..." -> "NORA"
            dated.append((start, f"{f['Project'].split(': ')[0].strip()}{_period(f)}"))
    if not dated:
        return None
    dated.sort(key=lambda d: d[0], reverse=True)  # stable: same month keeps the data's order
    return _lines(
        "Here are my most recent projects:",
        [name for _, name in dated[:3]],
        f"You'll find all {len(projects)} in the Projects section. Which one would you like to dig into?",
        numbered=True,
    )


def _experience(s: Settings, facts) -> str | None:
    jobs = [(start, f) for f in _of(facts, "experience") if (start := _started(f.get("Period"))) and f.get("Role")]
    if not jobs:
        return None
    jobs.sort(key=lambda j: j[0], reverse=True)
    profile = next(iter(_of(facts, "profile")), {})
    years = profile.get("Years of experience")
    return _lines(
        f"I have {years} years of experience:" if years else "Where I've worked:",
        [f"{f['Role']} at {f.get('Company')}{_period(f)}" for _, f in jobs[:3]],
        "Which role would you like to hear more about?",
    )


def _skill_groups(facts) -> list[tuple[str, list[str]]]:
    """(area, skills without their ratings) in the site's order."""
    out = []
    for f in _of(facts, "skills"):
        names = [re.sub(r"\s*\(\d+/5\)$", "", x).strip() for x in f.get("Skills", "").split(", ") if x.strip()]
        if f.get("Skill area") and names:
            out.append((f["Skill area"], names))
    return out


def _skills(s: Settings, facts) -> str | None:
    groups = _skill_groups(facts)[:4]
    if not groups:
        return None
    return _lines(
        "My core areas:",
        [f"{area}: {', '.join(names[:3])}" for area, names in groups],
        "Want me to go deeper on any of these?",
    )


def _ml_models(s: Settings, facts) -> str | None:
    groups = _skill_groups(facts)
    llm = next((names for area, names in groups if "generative ai" in area.lower() or "llm" in area.lower()), None)
    ml = next((names for area, names in groups if "machine learning" in area.lower()), None)
    items = []
    if llm:
        items.append(f"LLMs: {', '.join(llm[:5])}")
    if ml:
        items.append(f"Machine learning & deep learning: {', '.join(ml[:5])}")
    if not items:
        return None
    return _lines("Models and frameworks I've worked with:", items, "Curious how I used any of them in a project?")


def _contact(s: Settings, facts) -> str | None:
    profile = next((fields(c) for k, _, c in facts or [] if k == "profile"), None)
    if not profile:
        return None
    links = dict(
        (name.strip(), url.strip())
        for name, _, url in (part.partition(": ") for part in profile.get("Links", "").split(", "))
        if url
    )
    ways = []
    if email := profile.get("Email"):
        ways.append(f"email me at {email}")
    if linkedin := links.get("LinkedIn"):
        ways.append(f"connect on LinkedIn ({linkedin})")
    if not ways:
        return None
    return "The easiest way is to " + " or ".join(ways) + ". There's also a Contact section further down the page."


def _location(s: Settings, facts) -> str | None:
    profile = next((fields(c) for k, _, c in facts or [] if k == "profile"), None)
    if not profile or not profile.get("Based in"):
        return None
    return f"I'm based in {profile['Based in']}."


# ---------------------------------------------------------------- patterns

_END = r"[\s!.?,]*$"
_NAME = r"(\s+(there|akhil|akhil\s+nadh|avatar|buddy|friend))?"
_HELLO = r"(hi+|hey+|hello+|hiya|howdy|yo|greetings|namaste|good\s+(morning|afternoon|evening|day))"
_YOU = r"(you|your|akhil|akhil'?s|his|him)"
_PROJECTS = r"(pr\w*j\w*cts?|work|builds?)"  # forgiving: "prjects", "projcts"

_INTENTS: list[tuple[str, re.Pattern[str], Callable[[Settings, list | None], str | None]]] = [
    (
        "how_are_you",
        re.compile(
            rf"^\s*({_HELLO}{_NAME}[\s,!.]*)?(how\s+are\s+(you|u)(\s+doing)?(\s+today)?|how'?s\s+it\s+going|"
            rf"how\s+do\s+you\s+do|what'?s\s+up|wass?up|sup){_NAME}{_END}",
            re.IGNORECASE,
        ),
        _how_are_you,
    ),
    ("greeting", re.compile(rf"^\s*{_HELLO}{_NAME}{_END}", re.IGNORECASE), _greeting),
    (
        "thanks",
        re.compile(rf"^\s*(thanks?|thank\s+(you|u)|thx|ty|cheers)(\s+(so|very)\s+much|\s+a\s+lot)?{_NAME}{_END}", re.IGNORECASE),
        _thanks,
    ),
    (
        "bye",
        re.compile(rf"^\s*(bye+|goodbye|good\s+bye|see\s+(you|ya)(\s+later)?|cya|take\s+care|good\s+night){_NAME}{_END}", re.IGNORECASE),
        _bye,
    ),
    (
        "capabilities",
        re.compile(
            rf"^\s*(who\s+are\s+you|what\s+are\s+you|what\s+can\s+you\s+do|what\s+can\s+i\s+ask(\s+you)?|"
            rf"what\s+do\s+you\s+know|help){_END}",
            re.IGNORECASE,
        ),
        _capabilities,
    ),
    (
        "projects",
        re.compile(
            # "What projects have you built?", "what have you worked on", "show me your projects"
            rf"^\s*(what|which)\s+(kind\s+of\s+|sort\s+of\s+)?{_PROJECTS}\s+(have\s+you|has\s+he|did\s+you|do\s+you\s+have)"
            rf"(\s+(built|done|worked\s+on|made|delivered|created|shipped))?(\s+so\s+far)?{_END}"
            rf"|^\s*what\s+(have\s+you|has\s+he|did\s+you)\s+(built|made|worked\s+on|done|shipped){_END}"
            # "projects", "your projects", "recent prjects", "tell me about your latest work"
            rf"|^\s*((what\s+are|what's|whats|show(\s+me)?|tell\s+me\s+about|list|share|see)\s+)?({_YOU}\s+)?"
            rf"((most\s+)?(recent|latest|newest|current)\s+{_PROJECTS}|pr\w*j\w*cts?)"
            rf"(\s+(you('ve|\s+have)|he\s+has|you)\s+(done|built|worked\s+on|made))?{_END}",
            re.IGNORECASE,
        ),
        _projects,
    ),
    (
        "experience",
        re.compile(
            rf"^\s*((tell\s+me\s+about|what's|whats|what\s+is|describe|share|summari[sz]e)\s+)?({_YOU}\s+)?"
            rf"(work\s+|professional\s+|job\s+)?(experience|history|career|background){_END}"
            rf"|^\s*where\s+(have\s+you|has\s+he|did\s+you)\s+work(ed)?(\s+before)?{_END}"
            rf"|^\s*how\s+much\s+experience\s+(do\s+you|does\s+he)\s+have{_END}",
            re.IGNORECASE,
        ),
        _experience,
    ),
    (
        "ml_models",
        re.compile(
            rf"^\s*(which|what)\s+(ml\s+|machine\s+learning\s+|ai\s+|deep\s+learning\s+)?(models|llms|language\s+models|tools|frameworks)"
            rf"\s+(have\s+you|do\s+you|did\s+you|has\s+he|does\s+he)\s+(used|use|worked\s+with|work\s+with|know){_END}",
            re.IGNORECASE,
        ),
        _ml_models,
    ),
    (
        "skills",
        re.compile(
            rf"^\s*((what\s+are|what's|whats|what\s+is|list|tell\s+me\s+about|show(\s+me)?|share)\s+)?({_YOU}\s+)?"
            rf"(main\s+|core\s+|key\s+|technical\s+|top\s+|tech\s+)?(skills?|skill\s*set|tech\s+stack|stack|expertise){_END}"
            rf"|^\s*what\s+(technologies|tech)\s+(do\s+you|does\s+he)\s+(use|know|work\s+with){_END}"
            rf"|^\s*what\s+are\s+you\s+good\s+at{_END}",
            re.IGNORECASE,
        ),
        _skills,
    ),
    (
        "contact",
        re.compile(
            rf"^\s*((how\s+(can|do|could)\s+i|how\s+to|can\s+i|i\s+want\s+to|i'?d\s+like\s+to)\s+)?"
            rf"(contact|reach(\s+out\s+to)?|email|hire|get\s+in\s+touch(\s+with)?|connect\s+with)(\s+{_YOU})?{_END}"
            rf"|^\s*((what\s+is|what's|whats)\s+)?({_YOU}\s+)?(email(\s+address)?|e-mail|contact(\s+(details|info|information))?|linkedin){_END}",
            re.IGNORECASE,
        ),
        _contact,
    ),
    (
        "location",
        re.compile(rf"^\s*(where\s+(are\s+you|is\s+akhil|is\s+he)\s+(based|located)|where\s+do\s+you\s+(work|live)\s+from){_END}", re.IGNORECASE),
        _location,
    ),
]

# Facts are only needed for these; the rest answer without touching the database.
_NEEDS_FACTS = {"projects", "experience", "ml_models", "skills", "contact", "location"}

# Where the full story lives on the page, linked under the reply.
_LINKS: dict[str, tuple[str, str]] = {
    "projects": ("#projects", "See all projects"),
    "experience": ("#experience", "See my experience"),
    "skills": ("#skills", "See all skills"),
    "ml_models": ("#skills", "See all skills"),
    "contact": ("#contact", "Go to Contact"),
}


def match(message: str) -> str | None:
    """The intent a message plainly asks for, or None."""
    if len(message) > 80:
        return None
    for intent, pattern, _ in _INTENTS:
        if pattern.match(message):
            return intent
    return None


def answer(message: str, s: Settings) -> QuickAnswer | None:
    """A ready reply for an obvious question, or None to let the guard and the model handle it.
    May read the database (cached), so call it from a worker thread."""
    intent = match(message)
    if intent is None:
        return None
    build = next(b for i, _, b in _INTENTS if i == intent)
    facts = portfolio_facts() if intent in _NEEDS_FACTS else None
    reply = build(s, facts)
    if not reply:
        return None
    href, label = _LINKS.get(intent, (None, None))
    return QuickAnswer(intent, reply, href, label)
