"""GET /api/v1/projects/{slug}: a project's private case-study details, for authorised users.

The public card fields (title, short description, dates, stack, links...) ship with the
front-end in projects.json; the write-up (overview, problem, approach, steps, models, impact)
lives only in Supabase (project_details), so it isn't in the public site or the public repo.
"""

from fastapi import APIRouter, Depends, HTTPException, Path, status

from app import auth

router = APIRouter(prefix="/projects", tags=["projects"])


def load_details(slug: str) -> dict | None:
    from app.db import session_scope
    from app.models import ProjectDetail

    with session_scope() as db:
        row = db.get(ProjectDetail, slug)
        return dict(row.details) if row else None


@router.get("/{slug}")
def project_details(
    slug: str = Path(pattern=r"^[a-z0-9-]{1,200}$"),
    user: auth.User = Depends(auth.authorised_user),
) -> dict:
    try:
        details = load_details(slug)
    except RuntimeError as err:  # no database configured
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Project details aren't available") from err
    if details is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No case study for this project")
    return {"slug": slug, "details": details}
