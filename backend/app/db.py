from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


engine = create_engine(
    settings.sqlalchemy_url,
    connect_args={"check_same_thread": False} if settings.sqlalchemy_url.startswith("sqlite") else {},
    pool_pre_ping=True,
)

if settings.sqlalchemy_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - driver hook
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    from . import models  # noqa: F401  (register tables)

    Base.metadata.create_all(bind=engine)
    _add_missing_columns()
    # Rows that predate lifecycle tracking get the stage their legacy status
    # implies (timestamps stay NULL; see lifecycle.backfill_legacy_stages).
    from .lifecycle import backfill_legacy_stages

    with SessionLocal() as s:
        changed = backfill_legacy_stages(s)
        changed += _migrate_legacy_share_tokens(s)
        if changed:
            s.commit()


def _add_missing_columns() -> None:
    """Upgrade older local databases in place: add any columns the current models expect."""
    if not settings.sqlalchemy_url.startswith("sqlite"):
        return  # PostgreSQL deployments should use proper migrations
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info("{table.name}")')}
            if not existing:
                continue  # table is new; create_all has already made it with every column
            for col in table.columns:
                if col.name in existing:
                    continue
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(engine.dialect)}'
                if col.server_default is not None:
                    default = str(col.server_default.arg)
                    # Numbers are literal; everything else (such as '{}') must be quoted SQL text.
                    ddl += f" DEFAULT {default}" if default.lstrip("-").replace(".", "", 1).isdigit() else f" DEFAULT '{default}'"
                conn.exec_driver_sql(ddl)


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _migrate_legacy_share_tokens(s) -> int:
    """Hash any pre-Phase-1 plaintext share_token into a ShareLink bound to
    the latest approved proposal version, then clear the plaintext. Tokens
    whose project has no approved proposal are dropped (they never worked:
    the portal 404ed for unapproved proposals). Caller commits."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from . import governance
    from .models import Artifact, ArtifactKind, ArtifactStatus, Project, ShareLink

    rows = s.scalars(select(Project).where(Project.share_token.is_not(None))).all()
    migrated = 0
    for project in rows:
        token = project.share_token
        project.share_token = None
        proposal = s.scalar(
            select(Artifact)
            .where(Artifact.project_id == project.id,
                   Artifact.kind == ArtifactKind.proposal,
                   Artifact.status == ArtifactStatus.approved)
            .order_by(Artifact.version.desc()).limit(1))
        if proposal is None or not token:
            continue
        digest = governance.canonical_payload_hash(proposal.payload)
        proposal.content_hash = proposal.content_hash or digest
        proposal.approved_content_hash = proposal.approved_content_hash or digest
        s.add(ShareLink(
            project_id=project.id, artifact_id=proposal.id,
            artifact_version=proposal.version, content_hash=digest,
            token_hash=governance.token_hash(token),
            expires_at=datetime.now(timezone.utc) + timedelta(days=governance.DEFAULT_SHARE_LINK_DAYS),
            created_by="system:migration"))
        migrated += 1
    return migrated
