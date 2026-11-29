"""Run schema migrations against the configured local workspace database."""

from pathlib import Path

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from backend.app.data_schema import metadata as data_metadata
from backend.app.run_store import metadata as run_metadata
from backend.app.settings import Settings

url = make_url(Settings.from_env().database_url)
if url.drivername == "postgresql":
    url = url.set(drivername="postgresql+psycopg")


if context.is_offline_mode():
    context.configure(
        url=url.render_as_string(hide_password=False),
        target_metadata=[data_metadata, run_metadata],
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    if (
        url.get_backend_name() == "sqlite"
        and url.database
        and url.database != ":memory:"
    ):
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(
            connection=connection, target_metadata=[data_metadata, run_metadata]
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()
