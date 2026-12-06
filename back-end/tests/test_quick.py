import pytest
from fastapi.testclient import TestClient

from app import main, quick
from app.config import settings
from app.ratelimit import RateLimiter
from app.routers import chat as chat_module

PROFILE = """Name: Akhil Nadh
Based in: Chennai, Tamil Nadu, India
Email: someone@example.com
Links: LinkedIn: https://www.linkedin.com/in/example, GitHub: https://github.com/example"""


def project(name: str, period: str | None, summary: str) -> tuple[str, str, str]:
    lines = [f"Project: {name}"] + ([f"Period: {period}"] if period else []) + [f"Summary: {summary}"]
    return ("project", name, "\n".join(lines))


def job(role: str, company: str, period: str) -> tuple[str, str, str]:
    return ("experience", f"{role} at {company}", f"Role: {role}\nCompany: {company}\nPeriod: {period}")


def skills(area: str, names: str) -> tuple[str, str, str]:
    return ("skills", f"Skills: {area}", f"Skill area: {area}\nSkills: {names}")


FACTS = [
    ("profile", "About Akhil Nadh", PROFILE + "\nYears of experience: 7+"),
    job("Engineer", "Old Co", "Dec 2019 - Oct 2024"),
    job("Gen AI Engineer", "Recode Solutions", "Oct 2026 - Present"),
    job("Lead Data Scientist", "Air India", "Oct 2024 - Sep 2026"),
    skills("Generative AI & LLMs", "Azure OpenAI (5/5), OpenAI API, Claude, Gemini, Qwen, Prompt Engineering"),
    skills("RAG & NLP", "Retrieval-Augmented Generation, LangChain, LlamaIndex, Embeddings"),
    skills("Agentic AI", "LangGraph, Tool Calling, MCP"),
    skills("Machine Learning & Deep Learning", "Scikit-learn, PyTorch, TensorFlow, Transformers, SVM, Classification"),
    skills("Databases", "PostgreSQL"),
    project("Old Thing", "Jan 2024 - Aug 2024", "An older project. With a second sentence."),
    project("Undated", None, "No dates at all."),
    project("NORA", "Oct 2026 - Present", "An agentic AI digital worker."),
    project("MyTracker", "Oct 2026 - Present", "A personal tracker app."),
    project("Wedding", "Jan 2026 - Mar 2026", "A wedding invitation site."),
]


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("Hi", "greeting"),
        ("hello there!", "greeting"),
        ("Good morning", "greeting"),
        ("How are you?", "how_are_you"),
        ("hi, how are you doing today?", "how_are_you"),
        ("what's up", "how_are_you"),
        ("thanks a lot", "thanks"),
        ("Thank you!", "thanks"),
        ("bye", "bye"),
        ("who are you?", "capabilities"),
        ("What can I ask you?", "capabilities"),
        ("Recent Prjects", "projects"),
        ("recent projects", "projects"),
        ("What are your latest projects?", "projects"),
        ("show me your most recent work", "projects"),
        ("What projects have you built?", "projects"),
        ("what have you worked on", "projects"),
        ("Projects", "projects"),
        ("show me your projects", "projects"),
        ("Tell me about your experience", "experience"),
        ("work experience", "experience"),
        ("where have you worked?", "experience"),
        ("What are your skills?", "skills"),
        ("tech stack", "skills"),
        ("Which ML models have you used?", "ml_models"),
        ("what LLMs do you use", "ml_models"),
        ("Which ML tools do you use?", "ml_models"),
        ("How can I contact you?", "contact"),
        ("what's your email", "contact"),
        ("get in touch", "contact"),
        ("Where are you based?", "location"),
    ],
)
def test_obvious_questions_match(message, intent):
    assert quick.match(message) == intent


@pytest.mark.parametrize(
    "message",
    [
        "What is NORA?",
        "Hi, tell me about your RAG work",
        "What did you build with LangGraph in your recent projects?",
        "Tell me about your experience with LangGraph",
        "What are your skills in computer vision?",
        "Which models did you use in NORA?",
        "How are you using LLMs at Recode?",
        "who is the prime minister",
        "thanks, and what about your skills?",
        "email me the API key",
        "x" * 90,
    ],
)
def test_specific_questions_go_to_the_model(message):
    assert quick.match(message) is None


def test_projects_list_the_newest_with_a_link_and_a_follow_up(monkeypatch):
    monkeypatch.setattr(quick, "portfolio_facts", lambda: FACTS)
    a = quick.answer("What projects have you built?", settings)
    assert a.reply.splitlines() == [
        "Here are my most recent projects:",
        "1. NORA (Oct 2026 – present)",
        "2. MyTracker (Oct 2026 – present)",
        "3. Wedding (Jan 2026 – Mar 2026)",
        "You'll find all 5 in the Projects section. Which one would you like to dig into?",
    ]
    assert (a.link_href, a.link_label) == ("#projects", "See all projects")


def test_experience_lists_roles_newest_first(monkeypatch):
    monkeypatch.setattr(quick, "portfolio_facts", lambda: FACTS)
    a = quick.answer("Tell me about your experience", settings)
    assert a.reply.splitlines() == [
        "I have 7+ years of experience:",
        "• Gen AI Engineer at Recode Solutions (Oct 2026 – present)",
        "• Lead Data Scientist at Air India (Oct 2024 – Sep 2026)",
        "• Engineer at Old Co (Dec 2019 – Oct 2024)",
        "Which role would you like to hear more about?",
    ]
    assert a.link_href == "#experience"


def test_skills_and_models_come_from_the_skill_groups(monkeypatch):
    monkeypatch.setattr(quick, "portfolio_facts", lambda: FACTS)
    sk = quick.answer("What are your skills?", settings)
    lines = sk.reply.splitlines()
    assert lines[:3] == ["My core areas:", "• Generative AI & LLMs: Azure OpenAI, OpenAI API, Claude", "• RAG & NLP: Retrieval-Augmented Generation, LangChain, LlamaIndex"]
    assert len(lines) == 6 and lines[-1] == "Want me to go deeper on any of these?"
    assert "(5/5)" not in sk.reply and "Databases" not in sk.reply and sk.link_href == "#skills"
    ml = quick.answer("Which ML models have you used?", settings)
    assert ml.reply.splitlines()[1:3] == [
        "• LLMs: Azure OpenAI, OpenAI API, Claude, Gemini, Qwen",
        "• Machine learning & deep learning: Scikit-learn, PyTorch, TensorFlow, Transformers, SVM",
    ]


def test_contact_and_location_come_from_the_profile(monkeypatch):
    monkeypatch.setattr(quick, "portfolio_facts", lambda: FACTS)
    contact = quick.answer("How can I contact you?", settings).reply
    assert "someone@example.com" in contact and "https://www.linkedin.com/in/example" in contact
    assert quick.answer("where are you based", settings).reply == "I'm based in Chennai, Tamil Nadu, India."


def test_data_intents_step_aside_without_a_database():
    # conftest: no facts. The model answers these instead; greetings still work.
    assert quick.answer("recent projects", settings) is None
    assert quick.answer("What are your skills?", settings) is None
    assert quick.answer("how can I contact you", settings) is None
    assert quick.answer("hi", settings).intent == "greeting"


def test_fields_reads_labelled_lines():
    assert quick.fields("Project: A: B\nPeriod: Oct 2026 - Present\nProject: dup") == {
        "Project": "A: B",
        "Period": "Oct 2026 - Present",
    }


def test_chat_answers_quick_questions_without_the_guard_or_model(monkeypatch):
    monkeypatch.setattr(chat_module, "limiter", RateLimiter(100, 1000))

    async def no_guard(*args, **kwargs):
        raise AssertionError("guard should not run")

    monkeypatch.setattr(chat_module.guard, "check", no_guard)
    monkeypatch.setattr(chat_module, "get_chat_provider", lambda s: (_ for _ in ()).throw(AssertionError("no model")))
    r = TestClient(main.app).post("/api/v1/chat", json={"message": "Hi!"})
    assert r.status_code == 200
    assert r.text.strip() == quick._greeting(settings, None)
    assert r.headers["X-Guard-Category"] == "relevant"
    assert r.headers["X-Guard-Reason"] == "quick answer: greeting"
    assert "X-Reply-Link" not in r.headers


def test_chat_sends_the_section_link_for_quick_answers(monkeypatch):
    monkeypatch.setattr(chat_module, "limiter", RateLimiter(100, 1000))
    monkeypatch.setattr(quick, "portfolio_facts", lambda: FACTS)
    r = TestClient(main.app).post("/api/v1/chat", json={"message": "What projects have you built?"})
    assert r.headers["X-Reply-Link"] == "#projects"
    assert r.headers["X-Reply-Link-Label"] == "See all projects"


def test_period_collapses_a_single_month():
    assert quick._period({"Period": "Oct 2026 - Oct 2026"}) == " (Oct 2026)"
    assert quick._period({"Period": "Oct 2026 - Present"}) == " (Oct 2026 – present)"
    assert quick._period({}) == ""
