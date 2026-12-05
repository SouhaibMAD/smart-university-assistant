"""Crée le compte admin (ADMIN_USERNAME / ADMIN_PASSWORD du .env) s'il n'existe pas.

Périmètre : Yassine (feature/api-auth-n8n).
Usage : docker compose exec backend python /scripts/seed_admin.py

Idempotent : si le compte existe déjà, il n'est ni dupliqué ni modifié
(le mot de passe n'est jamais écrasé). Le mot de passe n'est jamais affiché.
"""
import os
import sys

from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.db import crud
from app.db.session import SessionLocal, init_db

MIN_PASSWORD_LENGTH = 8


def main() -> int:
    username = os.environ.get("ADMIN_USERNAME", "").strip()
    password = os.environ.get("ADMIN_PASSWORD", "")

    if not username or not password:
        print("ERREUR : ADMIN_USERNAME et ADMIN_PASSWORD doivent être définis dans le .env.")
        return 1
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"ERREUR : ADMIN_PASSWORD doit contenir au moins {MIN_PASSWORD_LENGTH} caractères.")
        return 1

    init_db()  # tables présentes même si le backend n'a pas encore démarré

    with SessionLocal() as db:
        existing = crud.get_user_by_username(db, username)
        if existing is not None:
            if existing.role == "admin":
                print(f"Admin '{username}' existe déjà : rien à faire (mot de passe inchangé).")
                return 0
            print(
                f"ERREUR : '{username}' existe déjà avec le rôle '{existing.role}'. "
                "Rien n'a été modifié ; choisir un autre ADMIN_USERNAME."
            )
            return 1

        try:
            crud.create_user(db, username, hash_password(password), role="admin")
        except IntegrityError:  # lancé deux fois en parallèle
            db.rollback()
            print(f"Admin '{username}' existe déjà : rien à faire.")
            return 0

    print(f"Admin '{username}' créé.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
