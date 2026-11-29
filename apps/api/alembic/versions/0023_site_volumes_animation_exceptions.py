"""volumes mensuels par site d'une marque, volumes de base par site, exceptions ponctuelles sur une animation (29/11/2026).

- `monthly_budgets.site_code` : NULL = toute la marque (tous les budgets existants, marques « marque + boutique » comprises : inchangés) ;
  renseigné = volume d'un site de la marque (ex. Ploom : 720 h à GVA3, 480 h à GVA9). Unicité : marque + site (ou marque entière) + mois.
- `brands.base_site_budgets` : volumes de base par site, préremplis dans les nouveaux mois.
- `requirement_exceptions` : modification d'UNE date d'une animation (annulée, horaires ou nombre de personnes, journée ajoutée).
Aucune donnée existante n'est modifiée : plannings, imputations, archives et calculs restent identiques."""
import os

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"


def upgrade():
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2])]
    from app.models import Base

    bind = op.get_bind()
    for sql in (
        "ALTER TABLE monthly_budgets ADD COLUMN IF NOT EXISTS site_code varchar(32)",
        "ALTER TABLE monthly_budgets DROP CONSTRAINT IF EXISTS monthly_budgets_tenant_id_brand_code_month_key",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_monthly_budget_scope ON monthly_budgets (tenant_id, brand_code, coalesce(site_code, ''), month)",
        "ALTER TABLE brands ADD COLUMN IF NOT EXISTS base_site_budgets jsonb NOT NULL DEFAULT '{}'::jsonb",
    ):
        bind.execute(sa.text(sql))
    app_user = os.environ.get("APP_DB_USER", "planning_app")
    name = "requirement_exceptions"
    Base.metadata.tables[name].create(bind, checkfirst=True)
    bind.execute(sa.text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO "{app_user}"'))
    if not bind.execute(sa.text("select 1 from pg_policies where tablename=:t"), {"t": name}).scalar():
        bind.execute(sa.text(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"CREATE POLICY tenant_isolation ON {name} USING (tenant_id::text = current_setting('app.tenant_id', true)) "
                             "WITH CHECK (tenant_id::text = current_setting('app.tenant_id', true))"))


def downgrade():
    raise RuntimeError("Pas de downgrade : restaurer depuis une sauvegarde (voir docs/backup-restore.md)")
