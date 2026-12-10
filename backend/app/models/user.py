from sqlmodel import Field, SQLModel

class User(SQLModel, table=True):
    """User model for the application."""

    id: int | None = Field(default=None, primary_key=True)
    username: str
    email: str
    is_active: bool = True