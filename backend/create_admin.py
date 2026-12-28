"""Create a new examiner from a trusted server terminal with python -m backend.create_admin."""

from getpass import getpass

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from backend.database import SessionLocal
from backend.models import User
from backend.routes_auth import AccountDetails
from backend.security import hash_password


def main():
    name = input("Examiner name: ").strip()
    email = input("Email: ").strip()
    password = getpass("Password: ")
    if password != getpass("Confirm password: "):
        raise SystemExit("Passwords do not match.")
    if len(password.encode("utf-8")) > 72:
        raise SystemExit("Password exceeds bcrypt's 72-byte limit.")
    try:
        details = AccountDetails(full_name=name, email=email, password=password)
    except ValidationError as exc:
        # Avoid printing the password in a validation error.
        raise SystemExit("\n".join(e["msg"] for e in exc.errors())) from None

    with SessionLocal() as db:
        db.add(User(
            full_name=details.full_name,
            email=details.email.lower(),
            password_hash=hash_password(details.password),
            role="admin",
        ))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise SystemExit("Could not create examiner. Check whether the email is already registered.") from None
    print("Examiner account created.")


if __name__ == "__main__":
    main()
