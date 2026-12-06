"""Keep each project's private case-study write-up in Supabase (project_details), out of the
public repo and the public site.

    uv run python -m scripts.project_details move   # one-time: projects.json -> Supabase, then strip it
    uv run python -m scripts.project_details pull   # Supabase -> back-end/private/project_details.json
    uv run python -m scripts.project_details push   # back-end/private/project_details.json -> Supabase

To edit a case study: pull, edit the local file (git-ignored), push, then re-index
(uv run python -m scripts.index_portfolio) so the chatbot sees the change.
The public card fields (title, short description, dates, stack, links, key numbers) stay in
front-end/src/data/projects.json.
"""

import argparse
import json
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from app.db import session_scope
from app.indexing import PRIVATE_PROJECT_FIELDS
from app.models import ProjectDetail

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = ROOT / "front-end" / "src" / "data" / "projects.json"
LOCAL = ROOT / "back-end" / "private" / "project_details.json"


def _upsert(details: dict[str, dict]) -> None:
    with session_scope() as db:
        for slug, fields in details.items():
            stmt = insert(ProjectDetail).values(slug=slug, details=fields)
            db.execute(stmt.on_conflict_do_update(index_elements=["slug"], set_={"details": fields, "updated_at": stmt.excluded.updated_at}))


def _write_local(details: dict[str, dict]) -> None:
    LOCAL.parent.mkdir(parents=True, exist_ok=True)
    LOCAL.write_text(json.dumps(details, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def move() -> None:
    raw = PUBLIC.read_text(encoding="utf-8")
    data = json.loads(raw)
    details = {}
    for p in data["projects"]:
        private = {k: p.pop(k) for k in PRIVATE_PROJECT_FIELDS if k in p}
        if private:
            details[p["slug"]] = private
    if not details:
        print("nothing to move: projects.json has no private fields")
        return
    _upsert(details)  # first, so nothing is lost if writing the files fails
    _write_local(details)
    PUBLIC.write_text(json.dumps(data, indent=2, ensure_ascii=False) + ("\n" if raw.endswith("\n") else ""), encoding="utf-8")
    print(f"moved details of {len(details)} projects to Supabase; local copy at {LOCAL}")


def pull() -> None:
    with session_scope() as db:
        details = {row.slug: dict(row.details) for row in db.query(ProjectDetail).order_by(ProjectDetail.slug)}
    _write_local(details)
    print(f"pulled {len(details)} projects to {LOCAL}")


def push() -> None:
    details = json.loads(LOCAL.read_text(encoding="utf-8"))
    stray = {slug: sorted(set(f) - set(PRIVATE_PROJECT_FIELDS)) for slug, f in details.items()}
    stray = {s: f for s, f in stray.items() if f}
    if stray:
        raise SystemExit(f"unexpected fields (public ones belong in projects.json): {stray}")
    _upsert(details)
    print(f"pushed {len(details)} projects to Supabase")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["move", "pull", "push"])
    {"move": move, "pull": pull, "push": push}[parser.parse_args().command]()
