from alembic import context

from services.api.db import connect
from services.api.settings import Settings

external = context.config.attributes.get("connection")
if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif external is not None:
    context.configure(connection=external)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = connect(Settings())
    if engine is None:
        raise RuntimeError("Configure the database for migration")
    try:
        with engine.connect() as conn:
            context.configure(connection=conn)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
