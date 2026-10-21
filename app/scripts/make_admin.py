"""
Promote an existing account to admin (or back to a household user).

The first admin has to be created this way, because only admins can change roles
in the app. It uses MONGODB_URL / MONGODB_DATABASE from .env, so point those at
the database you want to change.

Usage:
    python -m app.scripts.make_admin someone@example.com
    python -m app.scripts.make_admin someone@example.com --revoke
"""

import argparse
import asyncio
import sys

from app.database.models import UserRole
from app.database.mongodb import users_collection
from app.database.redis import redis_client


async def _clear_cached_user(user_id: str) -> None:
    try:
        await redis_client.delete(f"user:{user_id}")
    except Exception:  # pylint: disable=broad-except
        print("Note: could not reach Redis; the change applies within 15 minutes.")


def main() -> None:
    """Set the role of the account with the given email"""
    parser = argparse.ArgumentParser(description="Grant or revoke admin access")
    parser.add_argument("email", help="Email of an existing account")
    parser.add_argument(
        "--revoke", action="store_true", help="Make the account a household user again"
    )
    args = parser.parse_args()

    email = args.email.strip().lower()
    role = UserRole.USER if args.revoke else UserRole.ADMIN

    user = users_collection.find_one({"email": email}, {"id": 1})
    if not user:
        sys.exit(f"No account found for {email}. Register it in the app first.")

    users_collection.update_one({"id": user["id"]}, {"$set": {"role": role.value}})
    asyncio.run(_clear_cached_user(user["id"]))
    print(f"{email} is now {'a household user' if args.revoke else 'an admin'}.")


if __name__ == "__main__":
    main()
