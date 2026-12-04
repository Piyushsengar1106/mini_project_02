"""Create a catalogue administrator without exposing public admin registration.

Run from backend/: python create_admin.py
"""
from getpass import getpass

from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.security import hash_password


def main() -> None:
    email = input("Administrator email: ").strip().lower()
    password = getpass("Password (at least 10 characters): ")
    confirm = getpass("Confirm password: ")
    if len(password) < 10:
        raise SystemExit("Password must be at least 10 characters.")
    if password != confirm:
        raise SystemExit("Passwords do not match.")
    if "@" not in email:
        raise SystemExit("Enter a valid email address.")
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.role == "admin")):
            raise SystemExit("A bootstrap administrator already exists. Additional administrators must be approved in the admin portal.")
        if db.scalar(select(User.id).where(User.email == email)):
            raise SystemExit("An account with that email already exists; no changes were made.")
        db.add(User(email=email, password_hash=hash_password(password), role="admin",
                    business_name="CPSID Catalogue Admin"))
        db.commit()
    print(f"Catalogue administrator created: {email}")


if __name__ == "__main__":
    main()
