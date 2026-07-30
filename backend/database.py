from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    """FastAPI dependency — yields a DB session and closes it after the request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Schema is owned by Alembic (see backend/migrations/), not create_all.
#
# The API deliberately does not create or migrate tables on startup: an app
# process that mutates schema races itself when you run more than one replica,
# and it gives you no way to review or roll back a change. Run migrations as a
# deliberate step instead:
#
#     alembic upgrade head        # from session-reviewer/

