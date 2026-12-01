"""Ajout des marques demandées dans UNE entreprise, par l'API (aucun accès direct à la base) : sans doublon, rejouable sans effet.

    .venv/bin/python scripts/ops/import_brands.py --api http://localhost:8000 --email adresse@exemple
Le mot de passe est demandé (saisie masquée) ou lu dans PLANNING_PASSWORD. Seule l'entreprise du compte connecté est concernée."""
import argparse
import getpass
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "api"))
from app.brand_import import run  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--email", required=True)
    a = ap.parse_args()
    pw = os.environ.get("PLANNING_PASSWORD") or getpass.getpass(f"Mot de passe de {a.email} : ")
    c = httpx.Client(base_url=a.api, timeout=60)
    r = c.post("/auth/login", json={"email": a.email, "password": pw})
    if r.status_code != 200:
        sys.exit(f"Connexion refusée ({r.status_code}).")
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    rep = run(c)
    for k, label in (("added", "Ajoutées"), ("existing", "Déjà présentes"), ("completed", "Complétées"), ("groups_created", "Groupes créés"),
                     ("unchanged_conflicts", "Conservées telles quelles"), ("unclassified", "Non classées (catégorie à choisir)")):
        print(f"{label} ({len(rep[k])}) : " + ("; ".join(rep[k]) if rep[k] else "—"))


if __name__ == "__main__":
    main()
