"""Central metadata registry used by Alembic autogenerate.

Importing ``app.models`` registers every table model on ``SQLModel.metadata``
so Alembic can compare the models with the live database.
"""

from sqlmodel import SQLModel

from app import models  # noqa: F401  (side effect: registers all tables)

metadata = SQLModel.metadata

__all__ = ["SQLModel", "metadata"]
