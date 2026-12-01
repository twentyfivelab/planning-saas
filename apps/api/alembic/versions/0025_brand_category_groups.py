"""catégorie des marques et groupes de marques indépendants (01/12/2026).

- `brands.category` : alcool | confiserie | tabac | cosmetiques | office | renfort (NULL = non classée). Aucune valeur n'est devinée.
- `brand_groups` : groupes distincts des marques (même à nom égal), indépendants du co-branding. Les groupes déjà utilisés par des marques
  (ex. COSMETIQUE) deviennent des groupes enregistrés, sans aucun changement de rattachement.
- Règle d'horaires portée par un « groupe » qui ne contient AUCUNE marque mais porte le nom d'une catégorie (ex. ALCOOL, issue des
  données de démonstration) : rattachée à cette catégorie. Aucune marque n'est concernée aujourd'hui : rien ne change pour l'existant.
Aucun planning, aucune imputation, aucun budget, aucune animation n'est modifié."""
import os

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
CATEGORIES = {"ALCOOL": "alcool", "CONFISERIE": "confiserie", "TABAC": "tabac", "COSMETIQUES": "cosmetiques", "OFFICE": "office", "RENFORT": "renfort"}


def upgrade():
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2])]
    from app.models import Base

    bind = op.get_bind()
    for sql in (
        "ALTER TABLE brands ADD COLUMN IF NOT EXISTS category varchar(16)",
        "ALTER TABLE brands DROP CONSTRAINT IF EXISTS ck_brand_category",
        "ALTER TABLE brands ADD CONSTRAINT ck_brand_category CHECK (category IS NULL OR category IN ('alcool','confiserie','tabac','cosmetiques','office','renfort'))",
    ):
        bind.execute(sa.text(sql))
    app_user = os.environ.get("APP_DB_USER", "planning_app")
    name = "brand_groups"
    Base.metadata.tables[name].create(bind, checkfirst=True)
    bind.execute(sa.text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO "{app_user}"'))
    if not bind.execute(sa.text("select 1 from pg_policies where tablename=:t"), {"t": name}).scalar():
        bind.execute(sa.text(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"CREATE POLICY tenant_isolation ON {name} USING (tenant_id::text = current_setting('app.tenant_id', true)) "
                             "WITH CHECK (tenant_id::text = current_setting('app.tenant_id', true))"))
    bind.execute(sa.text("""
        INSERT INTO brand_groups (id, tenant_id, code, name, created_at)
        SELECT gen_random_uuid(), tenant_id, group_code, group_code, now() FROM (SELECT DISTINCT tenant_id, group_code FROM brands WHERE group_code IS NOT NULL) g
        ON CONFLICT (tenant_id, code) DO NOTHING"""))
    for code, cat in CATEGORIES.items():
        bind.execute(sa.text("""
            UPDATE shift_templates t SET scope_type = 'category', scope_code = :cat
            WHERE t.scope_type = 'group' AND upper(t.scope_code) = :code
              AND NOT EXISTS (SELECT 1 FROM brands b WHERE b.tenant_id = t.tenant_id AND b.group_code = t.scope_code)"""), {"cat": cat, "code": code})


def downgrade():
    raise RuntimeError("Pas de downgrade : restaurer depuis une sauvegarde (voir docs/backup-restore.md)")
