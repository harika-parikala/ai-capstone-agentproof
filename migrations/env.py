from alembic import context

from agentproof.db import Base, make_engine

engine = make_engine()
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
