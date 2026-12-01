"""durée type d'un shift par marque (travail + pause = présence) et associations explicites marque ↔ site (01/12/2026).

- `brands.work_minutes` (480 par défaut) et `brands.shift_break_minutes` (60 par défaut) : valeurs proposées pour les nouvelles animations ;
  aucune animation ni aucun planning existant n'est modifié.
- `brand_sites` : associations marque ↔ site, reconstituées à partir des animations existantes (marque imputée, partenaire de co-branding
  compris) pour un affichage identique à aujourd'hui. Aucune autre donnée n'est modifiée."""
import os

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"


def upgrade():
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2])]
    from app.models import Base

    bind = op.get_bind()
    for sql in (
        "ALTER TABLE brands ADD COLUMN IF NOT EXISTS work_minutes integer NOT NULL DEFAULT 480",
        "ALTER TABLE brands ADD COLUMN IF NOT EXISTS shift_break_minutes integer NOT NULL DEFAULT 60",
        "ALTER TABLE brands DROP CONSTRAINT IF EXISTS ck_brand_work_minutes",
        "ALTER TABLE brands ADD CONSTRAINT ck_brand_work_minutes CHECK (work_minutes BETWEEN 60 AND 720 AND work_minutes % 15 = 0)",
        "ALTER TABLE brands DROP CONSTRAINT IF EXISTS ck_brand_break_minutes",
        "ALTER TABLE brands ADD CONSTRAINT ck_brand_break_minutes CHECK (shift_break_minutes BETWEEN 0 AND 180 AND shift_break_minutes % 5 = 0)",
        "ALTER TABLE brands DROP CONSTRAINT IF EXISTS ck_brand_presence",
        "ALTER TABLE brands ADD CONSTRAINT ck_brand_presence CHECK (work_minutes + shift_break_minutes <= 840)",
    ):
        bind.execute(sa.text(sql))
    app_user = os.environ.get("APP_DB_USER", "planning_app")
    name = "brand_sites"
    Base.metadata.tables[name].create(bind, checkfirst=True)
    bind.execute(sa.text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO "{app_user}"'))
    if not bind.execute(sa.text("select 1 from pg_policies where tablename=:t"), {"t": name}).scalar():
        bind.execute(sa.text(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"CREATE POLICY tenant_isolation ON {name} USING (tenant_id::text = current_setting('app.tenant_id', true)) "
                             "WITH CHECK (tenant_id::text = current_setting('app.tenant_id', true))"))
    # associations actuelles, déduites des animations (et des partenaires de co-branding) : rien n'est inventé
    bind.execute(sa.text("""
        INSERT INTO brand_sites (id, tenant_id, brand_code, site_code, created_at)
        SELECT gen_random_uuid(), x.tenant_id, x.brand_code, x.site_code, now() FROM (
            SELECT DISTINCT r.tenant_id, k AS brand_code, r.site_code FROM staffing_requirements r, jsonb_object_keys(r.allocations) k
            UNION
            SELECT DISTINCT r.tenant_id, e->>'partner', r.site_code FROM staffing_requirements r
              JOIN brands b ON b.tenant_id = r.tenant_id AND r.allocations ? b.code, jsonb_array_elements(b.cobranding) e
              WHERE e->>'partner' IS NOT NULL
        ) x
        JOIN brands bb ON bb.tenant_id = x.tenant_id AND bb.code = x.brand_code
        JOIN sites ss ON ss.tenant_id = x.tenant_id AND ss.code = x.site_code
        ON CONFLICT (tenant_id, brand_code, site_code) DO NOTHING"""))


def downgrade():
    raise RuntimeError("Pas de downgrade : restaurer depuis une sauvegarde (voir docs/backup-restore.md)")
