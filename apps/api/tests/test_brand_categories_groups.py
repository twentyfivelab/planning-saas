"""Catégories et groupes de marques (données fictives) : ajout sans doublon rejouable, catégories, groupes indépendants du co-branding,
règles portées par une catégorie ou un groupe, aucune autorisation implicite, heures par groupe comptées une seule fois, séparation des
entreprises, aucune réécriture des plannings enregistrés."""
import uuid

import pytest

from app.brand_import import norm, run
from tests.conftest import make_client, register


def _cat(o):
    return o.get("/catalog").json()


def _brand(o, name):
    return next(b for b in _cat(o)["brands"] if norm(b["name"]) == norm(name))


@pytest.fixture(scope="module")
def t():
    o = make_client()
    register(o, "Marques SA", f"mq-{uuid.uuid4().hex[:8]}@example.com")
    assert o.post("/catalog/sites", json={"code": "AERO", "name": "Aéroport"}).status_code == 201
    # entrées déjà présentes : variantes d'écriture, une entrée opérationnelle « Nestle », co-branding Nuxe + Cellcosmet
    for n in ("Lindt", "toblerone", "Cailler", "estee  lauder", "Nestle", "Ploom GVA3", "Cartier", "Nuxe", "Cellcosmet"):
        assert o.post("/catalog/brands", json={"name": n}).status_code == 201, n
    assert o.post("/catalog/brands", json={"name": "Valmont", "new_group": "COSMETIQUE"}).status_code == 201
    assert o.post("/catalog/groups/COSMETIQUE/brands", json={"brand_codes": ["Nuxe", "Cellcosmet"]}).status_code == 200
    assert o.put("/catalog/brands/Nuxe/cobranding", json={"from_month": "2026-12", "partner": "Cellcosmet"}).status_code == 200
    first = run(o)
    second = run(o)
    return dict(o=o, first=first, second=second)


def test_ajout_sans_doublon_et_rejouable(t):
    o, first, second = t["o"], t["first"], t["second"]
    added = {a.split(" (")[0] for a in first["added"]}
    assert {"Lindt", "Toblerone", "Cailler", "Estée Lauder"} & added == set()  # reconnues malgré majuscules, accents et espaces
    assert {"Milka", "KitKat", "Clinique", "Villars", "Valrhona", "OPI", "Jägermeister"} <= added and len(added) == 20
    assert second["added"] == [] and second["groups_created"] == []  # seconde exécution : rien de créé
    names = [norm(b["name"]) for b in _cat(o)["brands"]]
    assert len(names) == len(set(names)) == 30  # 10 existantes + 20 ajoutées, aucun doublon
    assert _brand(o, "toblerone")["name"] == "toblerone"  # entrée existante conservée telle quelle (nom, code)


def test_categories(t):
    o = t["o"]
    assert _brand(o, "Lindt")["category"] == "confiserie" and _brand(o, "Ploom GVA3")["category"] == "tabac"
    assert _brand(o, "Nuxe")["category"] == "cosmetiques" and _brand(o, "Globe Travel Retail")["category"] == "office"
    assert _brand(o, "AGS")["category"] == "renfort"
    assert _brand(o, "Cartier")["category"] is None and "Cartier" in t["first"]["unclassified"]  # rien de deviné
    assert o.patch("/catalog/brands/Cartier", json={"category": "luxe"}).status_code == 422
    assert o.patch("/catalog/brands/Cartier", json={"category": "renfort"}).status_code == 200 and _brand(o, "Cartier")["category"] == "renfort"
    assert o.patch("/catalog/brands/Cartier", json={"category": ""}).status_code == 200 and _brand(o, "Cartier")["category"] is None


def test_groupes_distincts_des_marques(t):
    o = t["o"]
    groups = {g["name"]: g for g in _cat(o)["groups"]}
    by = lambda g: sorted(_brand(o, c)["name"] for c in groups[g]["brands"])  # noqa: E731
    assert by("Mondelez") == ["Milka", "toblerone"] and by("Nestlé") == ["Cailler", "KitKat"]
    assert by("Estée Lauder") == ["Clinique", "estee lauder"] and by("Wella") == ["OPI", "Wella"]
    assert by("COSMETIQUE") == ["Cellcosmet", "Nuxe", "Valmont"]  # groupe existant conservé
    nestle = _brand(o, "Nestle")
    assert nestle["group_code"] is None and nestle["category"] is None  # l'entrée opérationnelle « Nestle » n'est pas transformée
    assert "Nestle" in t["first"]["unclassified"]


def test_creation_modification_rattachement_ulterieur(t):
    o = t["o"]
    assert o.post("/catalog/brands", json={"name": " MILKA "}).status_code == 409  # doublon refusé
    assert o.post("/catalog/groups", json={"name": "mondelez"}).status_code == 409
    r = o.post("/catalog/brands", json={"name": "Oreo", "category": "confiserie"})
    assert r.status_code == 201 and _brand(o, "Oreo")["group_code"] is None  # créée sans groupe
    assert o.post("/catalog/groups", json={"name": "Snacks"}).status_code == 201
    assert o.post("/catalog/groups/Snacks/brands", json={"brand_codes": ["Oreo", "Ricola"]}).status_code == 200  # plusieurs marques, plus tard
    assert sorted(next(g for g in _cat(o)["groups"] if g["name"] == "Snacks")["brands"]) == ["Oreo", "Ricola"]
    assert o.patch("/catalog/brands/Oreo", json={"group_code": ""}).status_code == 200  # rattachement retiré, marque conservée
    assert _brand(o, "Oreo")["group_code"] is None
    assert o.patch("/catalog/brands/Oreo", json={"new_group": "Biscuits"}).status_code == 200  # nouveau groupe depuis la fiche
    assert _brand(o, "Oreo")["group_name"] == "Biscuits"
    assert o.patch("/catalog/groups/Snacks", json={"name": "Snacks et bonbons"}).status_code == 200
    r = o.delete("/catalog/groups/Snacks")
    assert r.status_code == 409 and r.json()["detail"]["brands"] == ["Ricola"]
    assert o.delete("/catalog/groups/Snacks", params={"confirm": True}).status_code == 200
    assert _brand(o, "Ricola")["group_code"] is None  # marque conservée, simplement détachée


def test_groupe_independant_du_cobranding_et_heures_comptees_une_fois(t):
    o = t["o"]
    for b in ("Milka", "Toblerone", "Nuxe"):
        code = _brand(o, b)["code"]
        assert o.post("/catalog/animations", json={"site_code": "AERO", "brand_code": code, "start": "09:00", "end": "18:00", "weekdays": [0, 1, 2],
                                                   "headcount": 1, "from_month": "2026-12"}).status_code == 201
    emps = {}
    for c, brands in (("ana", {"Milka": "priority"}), ("ben", {"toblerone": "priority"}), ("cleo", {"Nuxe": "priority", "Cellcosmet": "priority"})):
        emps[c] = o.post("/employees", json={"code": c, "name": c.capitalize(), "brands": brands}).json()
    pid = o.post("/periods/ensure", json={"year": 2026, "month": 12}).json()["id"]
    run_ = o.post(f"/periods/{pid}/runs", json={"time_limit_s": 8}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert o.get(f"/runs/{run_.json()['run_id']}").json()["status"] == "termine"
    rows = o.get(f"/periods/{pid}/schedule").json()["assignments"]
    # même groupe Mondelez : aucune animation commune, chaque affectation garde SA marque
    assert {tuple(a["allocations"]) for a in rows if "Milka" in a["allocations"] or "toblerone" in a["allocations"]} == {("Milka",), ("toblerone",)}
    assert _brand(o, "Milka")["cobranding"]["partner"] is None and _brand(o, "toblerone")["cobranding"]["partner"] is None
    # co-branding Nuxe + Cellcosmet conservé (4 h + 4 h)
    assert all(a["allocations"] == {"Nuxe": 240, "Cellcosmet": 240} for a in rows if "Nuxe" in a["allocations"])
    # le groupe n'autorise personne : Ana (Milka) n'est jamais affectée à Toblerone, et une affectation manuelle le signale
    assert not [a for a in rows if a["employee_id"] == emps["ana"]["id"] and "toblerone" in a["allocations"]]
    tob = next(a for a in rows if "toblerone" in a["allocations"])
    r = o.post(f"/periods/{pid}/manual-assign", json={"employee_id": emps["ana"]["id"], "shift_id": tob["shift_id"]})
    assert r.status_code == 409 and any(i["code"] == "BRAND_NOT_AUTHORIZED" for i in r.json()["detail"]["issues"])
    # heures par groupe : chaque minute une seule fois (le shift co-brandé compte 8 h pour COSMETIQUE, pas 16 h)
    groups = {g["name"]: g for g in o.get(f"/periods/{pid}/dashboard").json()["groups"]}
    total = lambda pred: sum(sum(v for b, v in a["allocations"].items() if pred(b)) for a in rows)  # noqa: E731
    assert groups["Mondelez"]["minutes"] == total(lambda b: b in ("Milka", "toblerone"))
    nuxe_shifts = [a for a in rows if "Nuxe" in a["allocations"]]
    assert nuxe_shifts and groups["COSMETIQUE"]["minutes"] == 480 * len(nuxe_shifts)
    # un changement de groupe ou de catégorie ne réécrit pas le planning enregistré
    assert o.patch("/catalog/brands/Milka", json={"group_code": "", "category": "renfort"}).status_code == 200
    assert o.get(f"/periods/{pid}/schedule").json()["assignments"] == rows
    t["pid"] = pid


def test_regle_portee_par_une_categorie(t):
    o = t["o"]
    etter = _brand(o, "Etter")["code"]
    assert o.post("/shift-templates", json={"code": "ALC-10", "start_time": "10:00:00", "end_time": "19:00:00", "break_minutes": 60,
                                            "scope_type": "category", "scope_code": "alcool"}).status_code in (200, 201)
    from app.db import tenant_session
    from app.services_bridge import brand_schedules
    tid = o.get("/auth/me").json()["tenant_id"]
    with tenant_session(tid) as db:
        sched = brand_schedules(db)
    assert [(x["start"][:5], x["end"][:5]) for x in sched[etter]] == [("10:00", "19:00")]  # Etter (Alcool) suit la règle de sa catégorie
    assert sched[_brand(o, "Lindt")["code"]] == []  # une confiserie n'est pas concernée


def test_separation_des_entreprises(t):
    other = make_client()
    register(other, "Autre SA", f"autre-{uuid.uuid4().hex[:8]}@example.com")
    c = other.get("/catalog").json()
    assert c["brands"] == [] and c["groups"] == []  # rien de l'autre entreprise n'est visible
    assert other.post("/catalog/groups/Mondelez/brands", json={"brand_codes": ["Milka"]}).status_code == 404


def test_former_un_groupe_avec_sa_categorie_independante(t):
    o = t["o"]
    cats_before = {b["code"]: b["category"] for b in _cat(o)["brands"]}
    r = o.post("/catalog/groups", json={"name": "Spiritueux", "category": "alcool", "brand_codes": ["Etter", "Jägermeister", "Lindt"]})
    assert r.status_code == 201, r.text
    g = next(x for x in _cat(o)["groups"] if x["name"] == "Spiritueux")
    assert g["category"] == "alcool" and sorted(g["brands"]) == ["Etter", "Jägermeister", "Lindt"]
    assert _brand(o, "Lindt")["category"] == "confiserie"  # rejoindre un groupe ne change pas la catégorie de la marque
    assert o.patch("/catalog/groups/Spiritueux", json={"category": "renfort"}).status_code == 200  # catégorie du groupe modifiée
    assert {b["code"]: b["category"] for b in _cat(o)["brands"]} == cats_before  # aucune marque modifiée
    assert o.patch("/catalog/brands/Etter", json={"category": "office"}).status_code == 200  # catégorie d'une marque modifiée
    assert next(x for x in _cat(o)["groups"] if x["name"] == "Spiritueux")["category"] == "renfort"  # le groupe ne change pas
    assert o.patch("/catalog/brands/Etter", json={"category": "alcool"}).status_code == 200
    assert o.patch("/catalog/groups/Spiritueux", json={"name": "Spiritueux et autres", "category": ""}).status_code == 200
    g = next(x for x in _cat(o)["groups"] if x["code"] == "Spiritueux")
    assert g["name"] == "Spiritueux et autres" and g["category"] is None and len(g["brands"]) == 3  # renommé, rattachements conservés
    assert o.post("/catalog/groups", json={"name": "X", "category": "luxe"}).status_code == 422
    assert o.post("/catalog/groups", json={"name": "Y", "brand_codes": ["Lindt", "Lindt"]}).status_code == 422
    assert o.delete("/catalog/groups/Spiritueux", params={"confirm": True}).status_code == 200
    assert _brand(o, "Lindt")["category"] == "confiserie" and _brand(o, "Lindt")["group_code"] is None  # marque conservée, catégorie intacte
