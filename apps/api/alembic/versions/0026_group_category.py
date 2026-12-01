"""catégorie propre à chaque groupe de marques (01/12/2026).

`brand_groups.category` (NULL = sans catégorie) : choisie pour le groupe, indépendante de celles de ses marques. Les groupes existants
restent sans catégorie (aucune valeur devinée) ; aucune marque, aucun rattachement, aucun planning n'est modifié."""
import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"


def upgrade():
    bind = op.get_bind()
    for sql in (
        "ALTER TABLE brand_groups ADD COLUMN IF NOT EXISTS category varchar(16)",
        "ALTER TABLE brand_groups DROP CONSTRAINT IF EXISTS ck_group_category",
        "ALTER TABLE brand_groups ADD CONSTRAINT ck_group_category CHECK (category IS NULL OR category IN ('alcool','confiserie','tabac','cosmetiques','office','renfort'))",
    ):
        bind.execute(sa.text(sql))


def downgrade():
    raise RuntimeError("Pas de downgrade : restaurer depuis une sauvegarde (voir docs/backup-restore.md)")
