"""Central metadata registry used by Alembic autogenerate.

When table models are added under ``app/models``, import them in
``app/models/__init__.py`` and uncomment the import below so that every
table is registered on ``SQLModel.metadata`` before Alembic inspects it.
"""

from sqlmodel import SQLModel

# from app import models  # noqa: F401  <- enable once table models exist

metadata = SQLModel.metadata

__all__ = ["SQLModel", "metadata"]
