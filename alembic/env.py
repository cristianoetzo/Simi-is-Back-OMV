"""Alembic environment configuration for Riepiloghi Web."""
import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# =============================================================================
# Import Models
# =============================================================================
from app.models import Base, metadata  # noqa: F401


# =============================================================================
# Alembic Config Object
# =============================================================================
config = context.config

# =============================================================================
# Interpretation of config in the user's Python environment
# =============================================================================
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# =============================================================================
# Get Database URL from Settings or Environment Variable
# =============================================================================
def get_db_url():
    """Restituisce l'URL del database per le migrations."""
    # Priorità: variabile d'ambiente > default SQLite
    db_url = os.environ.get("RIEPILOGHI_DB")
    
    if not db_url or "sqlite" in db_url.lower():
        # Usa file locale per development/migrations
        from pathlib import Path
        data_dir = Path("./data")
        data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{data_dir}/riepiloghi.db"
    
    return db_url


# =============================================================================
# Database URL Configuration
# =============================================================================
config.set_main_option("sqlalchemy.url", get_db_url())

# =============================================================================
# Add your model's MetaData object here for 'autogenerate' support
# =============================================================================
target_metadata = metadata

# =============================================================================
# Other Alembic Options
# =============================================================================
context.configure(
    target_metadata=target_metadata,
    literal_binds=True,  # Allow literal binds in migrations
    compare_type=True,   # Compare column types for schema changes
    compare_server_default=True,  # Compare server defaults
    dialect_opts={"pool_pre_ping": True},  # Connection health check
)

# =============================================================================
# Run the Migrations Environment
# =============================================================================
def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL and not an Engine, though an Engine is acceptable
    here as well. By skipping the Engine creation we don't even need a DBAPI to be available.

    Calls to context.execute() will emit the given string to the script runner.
    """
    url = get_db_url()

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"pool_pre_ping": True},
        render_as_batch=True,  # Generate batched migrations for better performance
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine and associate a connection with the context.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        # Enable foreign keys for SQLite
        if "sqlite" in str(connectable.url):
            connection.execute(connection.text().execute("PRAGMA foreign_keys = ON;"))
        
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # Generate batched migrations
        )

        with context.begin_transaction():
            context.run_migrations()


# =============================================================================
# Entry Point for Migrations
# =============================================================================
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
