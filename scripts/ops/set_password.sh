#!/usr/bin/env bash
# Définit un nouveau mot de passe pour UN compte du site local, sans rien toucher d'autre (compte, rôle, droits, plannings, archives).
#   scripts/ops/set_password.sh adresse@exemple
# La saisie est masquée et demandée deux fois ; le mot de passe ne passe jamais en argument (invisible dans l'historique et `ps`).
# Même règle qu'à l'inscription (12 caractères minimum), même hachage que l'application ; le compteur d'échecs est remis à zéro et
# l'opération est inscrite au journal d'audit (sans le mot de passe).
set -euo pipefail
EMAIL="${1:?Usage : scripts/ops/set_password.sh adresse@exemple}"
API="${API_CONTAINER:-planning-api-1}"
read -r -s -p "Nouveau mot de passe pour $EMAIL : " P1; echo
read -r -s -p "Confirmez : " P2; echo
[[ "$P1" == "$P2" ]] || { echo "Les deux saisies diffèrent : rien n'a été modifié." >&2; exit 1; }
(( ${#P1} >= 12 )) || { echo "12 caractères minimum : rien n'a été modifié." >&2; exit 1; }
printf '%s' "$P1" | docker exec -i -e TARGET_EMAIL="$EMAIL" "$API" python -c '
import os, sys
from sqlalchemy import create_engine, text
from app.security import hash_password
pw, email = sys.stdin.read(), os.environ["TARGET_EMAIL"].strip().lower()
e = create_engine(os.environ["MIGRATION_DATABASE_URL"])
with e.begin() as c:
    row = c.execute(text("select id, tenant_id from users where lower(email) = :e"), {"e": email}).first()
    if row is None:
        sys.exit("Compte introuvable : rien n a été modifié.")
    c.execute(text("update users set password_hash = :h, failed_logins = 0 where id = :i"), {"h": hash_password(pw), "i": row.id})
    c.execute(text("insert into audit_logs (id, tenant_id, user_id, action, entity, entity_id, detail, created_at) "
                   "values (gen_random_uuid(), :t, :u, :a, :n, :x, CAST(:d AS jsonb), now())"),
              {"t": row.tenant_id, "u": row.id, "a": "auth.password_reset", "n": "user", "x": str(row.id),
               "d": "{\"by\": \"scripts/ops/set_password.sh\"}"})
print("Mot de passe mis à jour pour " + email + ". Connectez-vous sur http://localhost:3000.")
'
unset P1 P2
