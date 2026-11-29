"""Co-branding : deux marques animées ensemble sur un même shift (ex. Nuxe et Cellcosmet).

Réglage mémorisé dans la fiche de CHAQUE marque du couple (symétrique), avec un historique par mois :
`brands.cobranding = [{"from": "AAAA-MM-01", "partner": code | None, "share": part en % de CETTE marque}]`.
L'entrée en vigueur pour un mois est la dernière dont `from` ≤ premier jour du mois ; `partner = None` = co-branding désactivé.
Un besoin d'une seule marque dont la marque a un partenaire ce mois-là devient un shift commun : la personne doit être autorisée
pour les deux marques et ses minutes effectives sont réparties (4 h + 4 h pour 8 h, jamais comptées deux fois — `split_allocation`).
Les affectations déjà enregistrées gardent leurs imputations stockées : modifier ou désactiver le co-branding à partir d'un mois
ne change jamais les mois précédents ni les heures déjà imputées."""
from datetime import date
from typing import Dict, List, Optional, Tuple

from . import models as m

DEFAULT_SHARE = 50


def entries(b: Optional[m.Brand]) -> List[dict]:
    return sorted((b.cobranding or []) if b is not None else [], key=lambda x: x["from"])


def active(b: Optional[m.Brand], first: date) -> Optional[Tuple[str, int]]:
    """(partenaire, part de cette marque en %) en vigueur pour le mois commençant `first`, ou None."""
    cur = None
    for x in entries(b):
        if x["from"] <= first.isoformat():
            cur = x
    if not cur or not cur.get("partner"):
        return None
    return cur["partner"], int(cur.get("share") or DEFAULT_SHARE)


def allocations(r: m.StaffingRequirement, brands: Dict[str, m.Brand], first: date) -> Dict[str, float]:
    """Imputation EFFECTIVE d'un besoin pour un mois : celle du besoin, étendue au partenaire de co-branding de sa marque.
    Une mission client garde toujours sa propre imputation."""
    base = {b: float(v) for b, v in (r.allocations or {}).items()}
    if len(base) != 1 or r.mission_id is not None:
        return base
    (b,) = base
    co = active(brands.get(b), first)
    if co is None or co[0] == b or co[0] not in brands:
        return base
    partner, share = co
    return {b: float(share), partner: float(100 - share)}


def partners_ever(brands: Dict[str, m.Brand]) -> Dict[str, set]:
    """Toutes les marques associées un jour à chaque marque (horaires autorisés, équipes) : l'historique reste lisible."""
    out: Dict[str, set] = {}
    for b in brands.values():
        for x in entries(b):
            if x.get("partner"):
                out.setdefault(b.code, set()).add(x["partner"])
    return out


def set_from(b: m.Brand, first: date, partner: Optional[str], share: int) -> None:
    """Écrit l'entrée à partir du mois `first` (remplace une entrée du même mois ; les mois antérieurs restent intacts)."""
    keep = [x for x in entries(b) if x["from"] != first.isoformat()]
    keep.append({"from": first.isoformat(), "partner": partner, "share": share})
    b.cobranding = sorted(keep, key=lambda x: x["from"])
