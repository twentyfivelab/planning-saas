"""Scénarios du co-branding (exigence 4), sur le jeu de démonstration fictif : Nuxe et Cellcosmet animées ensemble.

Vérifie les RÉSULTATS attendus : répartition 4 h + 4 h d'une journée de 8 h, aucune heure comptée deux fois, réglage mémorisé et
identique depuis les deux fiches, désactivation ou changement de part à partir d'un mois sans effet sur les mois précédents ni sur les
affectations déjà enregistrées, personnes autorisées pour les deux marques seulement, conflits de couple refusés avec la cause."""
import pytest

from tests.test_demo_flow import demo  # noqa: F401 — fixture du tenant de démonstration (novembre 2026, planning généré)


def _brand(cat, code):
    return next(b for b in cat["brands"] if b["code"] == code)


def _cn(cat):
    site = next(s for s in cat["sites"] if s["code"] == "Nuxe/Cellcosmet")
    return site["animations"]


def test_couple_memorise_et_symetrique(demo):  # noqa: F811
    p = demo["planner"]
    cat = p.get("/catalog?month=2026-11").json()
    nu, ce = _brand(cat, "Nuxe")["cobranding"], _brand(cat, "Cellcosmet")["cobranding"]
    assert (nu["partner"], nu["share"]) == ("Cellcosmet", 50) and (ce["partner"], ce["share"]) == ("Nuxe", 50)
    assert nu["authorized_both"] == ce["authorized_both"] > 0
    assert all(a["cobranded"] and [b["code"] for b in a["brands"]] == ["Nuxe", "Cellcosmet"] for a in _cn(cat))
    ready = p.get(f"/periods/{demo['pid']}/readiness").json()  # visible dans la vérification avant génération
    pair = next(x for x in ready["cobranding"] if set(x["brands"]) == {"Nuxe", "Cellcosmet"})
    assert pair["shares"] == [50, 50] and pair["shifts"] > 0 and pair["authorized_both"] > 0


def test_repartition_sans_double_comptage(demo):  # noqa: F811
    p = demo["planner"]
    s = p.get(f"/periods/{demo['pid']}/schedule").json()
    cn = [a for a in s["assignments"] if a["site"] == "Nuxe/Cellcosmet"]
    assert cn and all(a["effective_minutes"] == 480 and a["allocations"] == {"Nuxe": 240, "Cellcosmet": 240} for a in cn)  # 8 h = 4 h + 4 h
    assert sum(sum(a["allocations"].values()) for a in s["assignments"]) == sum(a["effective_minutes"] for a in s["assignments"])
    emps = {e["code"]: e for e in p.get("/employees").json()}
    for a in cn:  # tenu uniquement par une personne autorisée pour les deux marques
        e = next(x for x in emps.values() if x["id"] == a["employee_id"])
        assert {"Nuxe", "Cellcosmet"} <= set(e["brands"])
    # heures de la personne : 8 h comptées une seule fois (pas 8 h pour Nuxe + 8 h pour Cellcosmet)
    one = cn[0]["employee_id"]
    mine = [a for a in s["assignments"] if a["employee_id"] == one]
    assert sum(a["effective_minutes"] for a in mine) == sum(sum(a["allocations"].values()) for a in mine)


def test_desactiver_ou_modifier_a_partir_d_un_mois_sans_toucher_l_historique(demo):  # noqa: F811
    p = demo["planner"]
    before = p.get(f"/periods/{demo['pid']}/schedule").json()["assignments"]
    r = p.post("/periods", json={"name": "Décembre 2026", "start_date": "2026-12-01", "end_date": "2026-12-31"})
    assert r.status_code == 201, r.text
    dec = r.json()["id"]
    assert p.put("/catalog/brands/Nuxe/cobranding", json={"from_month": "2026-12", "partner": None}).status_code == 200
    # décembre : plus de shift commun, chaque fiche le montre
    cat = p.get("/catalog?month=2026-12").json()
    assert _brand(cat, "Nuxe")["cobranding"]["partner"] is None and _brand(cat, "Cellcosmet")["cobranding"]["partner"] is None
    assert all(not a["cobranded"] and [b["code"] for b in a["brands"]] == ["Nuxe"] for a in _cn(cat))
    dec_brands = {b["code"]: b for b in p.get(f"/periods/{dec}/brands").json()}
    assert dec_brands["Nuxe"]["shifts"] > 0 and dec_brands["Cellcosmet"]["shifts"] == 0 and dec_brands["Nuxe"]["cobranding"] is None
    # novembre : inchangé (réglage, besoins du mois, affectations et imputations enregistrées)
    nov = p.get("/catalog?month=2026-11").json()
    assert _brand(nov, "Nuxe")["cobranding"]["partner"] == "Cellcosmet" and all(a["cobranded"] for a in _cn(nov))
    nov_brands = {b["code"]: b for b in p.get(f"/periods/{demo['pid']}/brands").json()}
    assert nov_brands["Cellcosmet"]["shifts"] == nov_brands["Nuxe"]["shifts"] > 0
    assert p.get(f"/periods/{demo['pid']}/schedule").json()["assignments"] == before
    # réactivation depuis janvier avec une autre répartition : 75 % / 25 %, symétrique
    assert p.put("/catalog/brands/Cellcosmet/cobranding", json={"from_month": "2027-01", "partner": "Nuxe", "share": 25}).status_code == 200
    jan = p.get("/catalog?month=2027-01").json()
    assert _brand(jan, "Nuxe")["cobranding"]["share"] == 75 and _brand(jan, "Cellcosmet")["cobranding"]["share"] == 25
    assert _brand(p.get("/catalog?month=2026-12").json(), "Nuxe")["cobranding"]["partner"] is None  # décembre reste désactivé
    hist = _brand(jan, "Nuxe")["cobranding"]["history"]
    assert [h["from"] for h in hist] == ["2000-01", "2026-12", "2027-01"]


def test_couples_incoherents_refuses_avec_la_cause(demo):  # noqa: F811
    p = demo["planner"]
    r = p.put("/catalog/brands/Valmont/cobranding", json={"from_month": "2026-11", "partner": "Nuxe"})
    assert r.status_code == 409 and "déjà associée à Cellcosmet" in r.json()["detail"]
    r = p.put("/catalog/brands/Nuxe/cobranding", json={"from_month": "2026-11", "partner": "Nuxe"})
    assert r.status_code == 422
    r = p.put("/catalog/brands/Nuxe/cobranding", json={"from_month": "2026-11", "partner": "Inconnue"})
    assert r.status_code == 422


@pytest.mark.parametrize("share,expected", [(50, (240, 240)), (75, (360, 120))])
def test_part_appliquee_aux_minutes(share, expected):
    """Répartition entière exacte : la somme des imputations est toujours égale aux minutes effectives."""
    from planning_solver.timecalc import split_allocation
    out = split_allocation(480, {"Nuxe": share, "Cellcosmet": 100 - share})
    assert (out["Nuxe"], out["Cellcosmet"]) == expected and sum(out.values()) == 480
