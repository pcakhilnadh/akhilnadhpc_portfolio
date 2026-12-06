"""Turn the site's JSON data (front-end/src/data) into RAG chunks, one per real-world thing:
the profile, each job, each project, each skill group, certification, degree and service.

personal.json is NEVER read: it holds private details the avatar must not know.
Chunks are plain text with labelled lines, so both the embedding and the full-text index
see the important words (company names, tools, numbers).
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# A project's case-study write-up. These live only in Supabase (project_details, served to
# authorised users by GET /api/v1/projects/{slug}), never in the public projects.json.
PRIVATE_PROJECT_FIELDS = (
    "longDescription",
    "problemStatement",
    "architectureOverview",
    "workflowSteps",
    "businessImpact",
    "models",
    "datasets",
    "deployment",
    "operations",
    "architectureImage",
    "images",
)

# Files the indexer may read. personal.json is deliberately not here.
DATA_FILES = ("profile", "experience", "projects", "skills", "certifications", "education", "services")
EXCLUDED_FILES = ("personal",)


@dataclass(frozen=True)
class Chunk:
    source: str  # stable id, e.g. "projects/mytracker"
    kind: str
    title: str
    content: str

    def content_hash(self, embed_model: str, dimensions: int | None) -> str:
        """Changes when the text or the embedding setup changes, so only those chunks are re-embedded."""
        key = f"{embed_model}|{dimensions}|{self.title}\n{self.content}"
        return hashlib.sha256(key.encode()).hexdigest()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "item"


def _lines(*pairs: tuple[str, object]) -> str:
    """'Label: value' lines, skipping empty values; lists are comma-joined."""
    out = []
    for label, value in pairs:
        if value in (None, "", [], {}):
            continue
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value if v not in (None, ""))
        out.append(f"{label}: {str(value).strip()}")
    return "\n".join(out)


def _month(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        return date.fromisoformat(iso).strftime("%b %Y")
    except ValueError:
        return iso


def _years_since(iso: str | None) -> int | None:
    if not iso:
        return None
    start, today = date.fromisoformat(iso), date.today()
    return today.year - start.year - ((today.month, today.day) < (start.month, start.day))


def profile_chunks(p: dict) -> list[Chunk]:
    name = f"{p.get('firstName', '')} {p.get('lastName', '')}".strip()
    years = _years_since(p.get("careerStart"))
    loc = p.get("location") or {}
    socials = [f"{s['platform']}: {s['url']}" for s in p.get("socials", []) if s.get("url")]
    summary = (p.get("resumeSummary") or "").replace("{years}", str(years or ""))
    content = _lines(
        ("Name", name),
        ("Also known as", p.get("resumeName")),
        ("Current title", p.get("title")),
        ("Headline", p.get("headline")),
        ("Years of experience", f"{years}+" if years is not None else None),
        ("Based in", ", ".join(v for v in (loc.get("city"), loc.get("state"), loc.get("country")) if v)),
        ("Hometown", p.get("hometown")),
        ("Summary", summary or p.get("summary")),
        ("About", p.get("about")),
        ("Key achievements", p.get("achievements")),
        ("Interests", [i.get("name") for i in p.get("interests", [])]),
        ("Email", p.get("email")),
        ("Links", socials),
        ("Portfolio source code", p.get("repoUrl")),
    )
    return [Chunk("profile", "profile", f"About {name}", content)]


def experience_chunks(d: dict) -> list[Chunk]:
    out = []
    for job in d.get("experience", []):
        period = f"{_month(job.get('start'))} - {_month(job.get('end')) or 'Present'}"
        title = f"{job.get('role')} at {job.get('company')}"
        content = _lines(
            ("Role", job.get("role")),
            ("Company", job.get("company")),
            ("Location", job.get("location")),
            ("Period", period),
            ("Context", job.get("context")),
            ("Highlights", None),
        )
        highlights = "\n".join(f"- {h}" for h in job.get("highlights", []))
        out.append(Chunk(f"experience/{_slug(job.get('company', ''))}", "experience", title, f"{content}\n{highlights}".strip()))
    return out


def project_chunks(d: dict) -> list[Chunk]:
    out = []
    for p in d.get("projects", []):
        period = None
        if p.get("startDate"):
            period = f"{_month(p.get('startDate'))} - {_month(p.get('endDate')) or 'Present'}"
        highlights = [f"{h['label']}: {h['value']}" for h in p.get("highlights", [])]
        content = _lines(
            ("Project", p.get("title")),
            ("Type", p.get("projectType")),
            ("Company", p.get("company") or ("Personal project" if p.get("projectType") == "Personal" else None)),
            ("Role", p.get("role")),
            ("Status", p.get("status")),
            ("Period", period),
            ("Domains", p.get("domain")),
            ("Industries", p.get("industry")),
            ("Summary", p.get("shortDescription")),
            ("Description", p.get("longDescription")),
            ("Problem", p.get("problemStatement")),
            ("Architecture", p.get("architectureOverview")),
            ("How it works", p.get("workflowSteps")),
            ("Impact", p.get("businessImpact")),
            ("Key numbers", highlights),
            ("Technologies", p.get("technologies")),
            ("Frameworks", p.get("frameworks")),
            ("Libraries", p.get("libraries")),
            ("Cloud services", p.get("cloudServices")),
            ("Skills", p.get("skills")),
            ("Tags", p.get("tags")),
            ("Live site", p.get("liveUrl")),
            ("Source code", p.get("repoUrl")),
        )
        out.append(Chunk(f"projects/{p['slug']}", "project", p["title"], content))
    return out


def skill_chunks(d: dict) -> list[Chunk]:
    out = []
    for g in d.get("groups", []):
        skills = [f"{s['name']} ({s['rating']}/5)" if s.get("rating") else s["name"] for s in g.get("skills", [])]
        content = _lines(("Skill area", g.get("category")), ("Description", g.get("description")), ("Skills", skills))
        out.append(Chunk(f"skills/{_slug(g.get('category', ''))}", "skills", f"Skills: {g.get('category')}", content))
    return out


def certification_chunks(d: dict) -> list[Chunk]:
    return [
        Chunk(
            f"certifications/{_slug(c.get('name', ''))}",
            "certification",
            f"Certification: {c.get('name')}",
            _lines(
                ("Certification", c.get("name")),
                ("Issuer", c.get("issuer")),
                ("Issued", c.get("issued")),
                ("Description", c.get("description")),
                ("Skills", c.get("skills")),
                ("Link", c.get("url")),
            ),
        )
        for c in d.get("certifications", [])
    ]


def education_chunks(d: dict) -> list[Chunk]:
    out = []
    for e in d.get("education", []):
        title = f"{e.get('degree')} in {e.get('field')}" if e.get("field") else str(e.get("degree"))
        content = _lines(
            ("Degree", e.get("degree")),
            ("Field", e.get("field")),
            ("Institution", e.get("institution")),
            ("Years", f"{e.get('startYear')} - {e.get('endYear')}" if e.get("startYear") else e.get("endYear")),
            ("Grade", e.get("grade")),
        )
        out.append(Chunk(f"education/{_slug(title + ' ' + str(e.get('institution', '')))}", "education", f"Education: {title}", content))
    return out


def service_chunks(d: dict) -> list[Chunk]:
    return [
        Chunk(
            f"services/{_slug(s.get('title', ''))}",
            "service",
            f"Service: {s.get('title')}",
            _lines(("Service", s.get("title")), ("Category", s.get("category")), ("Description", s.get("description")), ("Includes", s.get("features"))),
        )
        for s in d.get("services", [])
    ]


BUILDERS = {
    "profile": profile_chunks,
    "experience": experience_chunks,
    "projects": project_chunks,
    "skills": skill_chunks,
    "certifications": certification_chunks,
    "education": education_chunks,
    "services": service_chunks,
}


def build_chunks(data_dir: Path, project_details: dict[str, dict] | None = None) -> list[Chunk]:
    """Chunks from the site's JSON. `project_details` (slug -> private case-study fields, from
    Supabase) is merged into each project first, so the chatbot still knows the full story."""
    chunks: list[Chunk] = []
    for name in DATA_FILES:
        path = data_dir / f"{name}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if name == "projects" and project_details:
                data = {
                    **data,
                    "projects": [{**p, **project_details.get(p.get("slug"), {})} for p in data.get("projects", [])],
                }
            chunks += BUILDERS[name](data)
    sources = [c.source for c in chunks]
    duplicates = {s for s in sources if sources.count(s) > 1}
    if duplicates:
        raise ValueError(f"duplicate chunk sources: {sorted(duplicates)}")
    return chunks
