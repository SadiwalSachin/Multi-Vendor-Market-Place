"""Operator commands. Run from backend/ with the virtualenv active:

    python -m app.cli create-admin --email admin@example.com --name "Site Admin"

The password is asked for interactively (twice) and never accepted as an argument,
so it can't end up in shell history or the process list. For scripts, pipe it in
with ``--password-stdin`` (one line), e.g. from a secrets manager.
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable
from typing import TextIO

from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.core.security import check_password_policy, hash_password, normalize_email
from app.db.session import AsyncSessionLocal
from app.models import User, UserRole
from app.repositories import user_repository


class CliError(Exception):
    """A problem to report to the operator (exit code 1, no traceback)."""


async def create_admin(session: AsyncSession, email: str, name: str, password: str) -> User:
    """Create an active, email-verified ADMIN. Refuses an existing email: turning an
    existing account into an admin is a separate, deliberate decision."""
    email = normalize_email(email)
    name = name.strip()
    if not name:
        raise CliError("Name must not be empty")
    if await user_repository.get_by_email(session, email) is not None:
        raise CliError(f"An account with email {email} already exists")
    try:
        check_password_policy(password, email)
    except AppError as exc:
        raise CliError(exc.message) from exc

    user = User(
        name=name,
        email=email,
        password_hash=hash_password(password),
        role=UserRole.ADMIN,
        is_active=True,
        is_email_verified=True,  # created by an operator who controls the address
    )
    try:
        user = await user_repository.add(session, user)
        await session.commit()
    except IntegrityError as exc:  # created concurrently by someone else
        await session.rollback()
        raise CliError(f"An account with email {email} already exists") from exc
    return user


def _password_from_stdin(stream: TextIO) -> str:
    """One line from a pipe. On Windows getpass reads the console directly and ignores
    piped input, so scripts need this explicit path."""
    password = stream.readline().rstrip("\r\n")
    if not password:
        raise CliError("No password received on stdin")
    return password


def _read_password(prompt: Callable[[str], str] = getpass.getpass) -> str:
    password = prompt("Password: ")
    if password != prompt("Repeat password: "):
        raise CliError("Passwords do not match")
    return password


async def _run_create_admin(args: argparse.Namespace) -> None:
    password = _password_from_stdin(sys.stdin) if args.password_stdin else _read_password()
    async with AsyncSessionLocal() as session:
        user = await create_admin(session, args.email, args.name, password)
    print(f"Created admin {user.email} (id {user.id})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="Create an ADMIN account")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    admin.add_argument(
        "--password-stdin", action="store_true", help="read the password from stdin (one line)"
    )
    args = parser.parse_args(argv)

    try:
        asyncio.run(_run_create_admin(args))
    except CliError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
