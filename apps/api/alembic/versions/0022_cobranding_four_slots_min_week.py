"""co-branding mémorisé dans la fiche de la marque, quatre catégories d'horaires, minimum de jours par semaine (29/11/2026).

- `employees.time_pref` : matin | middle | apres_midi | soir (12 caractères ; les valeurs existantes restent valides).
- `employees.min_days_week` : minimum de jours travaillés par semaine complète (NULL = pas de préférence).
- `brands.cobranding` : historique par mois du partenaire de co-branding (voir app/cobranding.py).
- Conversion : un besoin commun existant à deux marques à parts égales (ex. {"Nuxe": 1, "Cellcosmet": 1}) devient un besoin de sa
  première marque, et le couple est mémorisé dans les deux fiches depuis 2000-01 à 50 %. Le calcul est STRICTEMENT identique (mêmes
  marques, mêmes parts, même ordre de répartition des minutes) ; les affectations et imputations déjà enregistrées ne sont pas touchées.
  Un couple ambigu (marque animée seule ailleurs, ou associée à plusieurs marques) n'est pas converti : il continue de fonctionner tel quel."""
import json
from collections import defaultdict

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"

SINCE = "2000-01-01"


def upgrade():
    c = op.get_bind()
    for sql in (
        "ALTER TABLE employees ALTER COLUMN time_pref TYPE varchar(12)",
        "ALTER TABLE employees DROP CONSTRAINT IF EXISTS ck_emp_time_pref",
        "ALTER TABLE employees ADD CONSTRAINT ck_emp_time_pref CHECK (time_pref IS NULL OR time_pref IN ('matin','middle','apres_midi','soir'))",
        "ALTER TABLE employees ADD COLUMN IF NOT EXISTS min_days_week integer",
        "ALTER TABLE employees DROP CONSTRAINT IF EXISTS ck_emp_min_days_week",
        "ALTER TABLE employees ADD CONSTRAINT ck_emp_min_days_week CHECK (min_days_week IS NULL OR (min_days_week BETWEEN 1 AND 7))",
        "ALTER TABLE brands ADD COLUMN IF NOT EXISTS cobranding jsonb NOT NULL DEFAULT '[]'::jsonb",
    ):
        c.execute(sa.text(sql))

    rows = c.execute(sa.text("SELECT id, tenant_id, allocations, mission_id FROM staffing_requirements")).mappings().all()
    brands = {(r["tenant_id"], r["code"]): r for r in c.execute(sa.text("SELECT id, tenant_id, code, cobranding FROM brands")).mappings()}
    pairs, solo, links = defaultdict(list), defaultdict(set), defaultdict(set)
    for r in rows:
        al = r["allocations"] or {}
        keys = list(al)  # ordre JSONB (celui qu'utilisait la répartition des minutes)
        if r["mission_id"] is not None:
            continue
        if len(keys) == 1:
            solo[r["tenant_id"]].add(keys[0])
        elif len(keys) == 2 and al[keys[0]] == al[keys[1]] and al[keys[0]] > 0:
            pairs[(r["tenant_id"], keys[0], keys[1])].append(r["id"])
            links[(r["tenant_id"], keys[0])].add(keys[1])
            links[(r["tenant_id"], keys[1])].add(keys[0])
        else:
            for k in keys:
                links[(r["tenant_id"], k)].add("*")  # autre partage : marque laissée telle quelle
    for (tid, a, b), ids in pairs.items():
        ok = (a not in solo[tid] and b not in solo[tid] and links[(tid, a)] == {b} and links[(tid, b)] == {a}
              and (tid, a) in brands and (tid, b) in brands and not brands[(tid, a)]["cobranding"] and not brands[(tid, b)]["cobranding"])
        if not ok:
            continue
        for me, other in ((a, b), (b, a)):
            c.execute(sa.text("UPDATE brands SET cobranding = CAST(:v AS jsonb) WHERE id = :id"),
                      {"v": json.dumps([{"from": SINCE, "partner": other, "share": 50}]), "id": brands[(tid, me)]["id"]})
        c.execute(sa.text("UPDATE staffing_requirements SET allocations = CAST(:v AS jsonb) WHERE id = ANY(:ids)"),
                  {"v": json.dumps({a: 1}), "ids": ids})


def downgrade():
    raise RuntimeError("Pas de downgrade : restaurer depuis une sauvegarde (voir docs/backup-restore.md)")
