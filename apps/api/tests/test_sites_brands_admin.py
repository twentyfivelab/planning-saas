"""Onglet « Sites et marques » (données fictives) : gestion des sites et des marques, suppression protégée, associations marque ↔ site,
durée type des shifts d'une marque (8 h de travail + 60 min de pause = 9 h de présence ; 9 h–18 h compte 8 h de travail)."""
import uuid

import pytest

from tests.conftest import make_client, register


@pytest.fixture(scope="module")
def t():
    o = make_client()
    register(o, "Sites et marques SA", f"sm-{uuid.uuid4().hex[:8]}@example.com")
    for code in ("S1", "S2", "S3"):
        assert o.post("/catalog/sites", json={"code": code, "name": f"Site {code}"}).status_code == 201
    assert o.post("/catalog/brands", json={"name": "Alpha"}).status_code == 201
    ana = o.post("/employees", json={"code": "ana", "name": "Ana", "brands": {"Alpha": "priority"}}).json()
    return dict(o=o, ana=ana)


def _brand(o, code, month="2026-12"):
    return next(b for b in o.get(f"/catalog?month={month}").json()["brands"] if b["code"] == code)


def _anims(o, site, month):
    return next(s for s in o.get(f"/catalog?month={month}").json()["sites"] if s["code"] == site)["animations"]


def test_duree_type_par_defaut_et_coherence(t):
    o = t["o"]
    b = _brand(o, "Alpha")
    assert (b["work_minutes"], b["shift_break_minutes"]) == (480, 60)  # 8 h + 60 min = 9 h de présence par défaut
    for bad in ({"work_minutes": 60, "shift_break_minutes": 60},  # pause aussi longue que le travail
                {"work_minutes": 720, "shift_break_minutes": 180},  # présence de 15 h
                {"work_minutes": 475}):  # pas de 15 min
        assert o.patch("/catalog/brands/Alpha", json=bad).status_code == 422, bad
    assert _brand(o, "Alpha")["work_minutes"] == 480  # rien n'a changé


def test_neuf_dix_huit_compte_huit_heures_de_travail(t):
    o, ana = t["o"], t["ana"]
    r = o.post("/catalog/animations", json={"site_code": "S1", "brand_code": "Alpha", "start": "09:00", "end": "18:00", "break_minutes": 60,
                                            "weekdays": [0, 1, 2, 3, 4], "headcount": 1, "from_month": "2026-12"})
    assert r.status_code == 201, r.text
    pid = o.post("/periods/ensure", json={"year": 2026, "month": 12}).json()["id"]
    run = o.post(f"/periods/{pid}/runs", json={"time_limit_s": 8}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert o.get(f"/runs/{run.json()['run_id']}").json()["status"] == "termine"
    rows = o.get(f"/periods/{pid}/schedule").json()["assignments"]
    assert rows and all((a["presence_minutes"], a["break_minutes"], a["effective_minutes"]) == (540, 60, 480) for a in rows)  # 9 h = 8 h + 1 h
    tot = o.get(f"/employees/{ana['id']}/month", params={"month": "2026-12"}).json()["totals"]
    assert tot["effective_minutes"] == 480 * len(rows)  # le compteur de travail compte 8 h par shift, jamais 9 h
    t["pid"] = pid


def test_changer_la_duree_n_ecrit_pas_l_existant_et_s_applique_explicitement(t):
    o, pid = t["o"], t["pid"]
    before = o.get(f"/periods/{pid}/schedule").json()["assignments"]
    assert o.patch("/catalog/brands/Alpha", json={"work_minutes": 420, "shift_break_minutes": 60}).status_code == 200  # 7 h + 1 h = 8 h
    assert o.get(f"/periods/{pid}/schedule").json()["assignments"] == before  # aucun planning réécrit
    assert _anims(o, "S1", "2027-01")[0]["end"] == "18:00"  # animation inchangée tant qu'on n'applique pas
    imp = o.get("/catalog/brands/Alpha/duration-impact", params={"month": "2027-01"}).json()
    assert imp["presence_minutes"] == 480 and [(a["start"], a["end"], a["new_end"]) for a in imp["animations"]] == [("09:00", "18:00", "17:00")]
    r = o.post("/catalog/brands/Alpha/apply-duration", json={"from_month": "2027-01"})
    assert r.status_code == 200 and r.json()["changed"] == 1
    assert _anims(o, "S1", "2027-01")[0]["end"] == "17:00" and _anims(o, "S1", "2026-12")[0]["end"] == "18:00"  # décembre intact
    assert o.get(f"/periods/{pid}/schedule").json()["assignments"] == before
    assert o.get("/catalog/brands/Alpha/duration-impact", params={"month": "2027-01"}).json()["animations"] == []
    # nouvelle animation : la durée type de la marque est une proposition, l'heure de fin saisie fait foi
    assert o.patch("/catalog/brands/Alpha", json={"work_minutes": 480, "shift_break_minutes": 60}).status_code == 200


def test_associations_marque_site(t):
    o = t["o"]
    got = o.get("/catalog/brands/Alpha/sites", params={"month": "2026-12"}).json()
    assert [s["site"] for s in got["sites"]] == ["S1"]  # associé automatiquement à la création de l'animation
    assert o.post("/catalog/brands/Alpha/sites", json={"site_codes": ["S2", "S3"]}).status_code == 200
    r = o.post("/catalog/brands/Alpha/sites", json={"site_codes": ["S2"]})
    assert r.status_code == 409 and "Déjà associé" in r.text  # jamais en double
    assert o.post("/catalog/brands/Alpha/sites", json={"site_codes": ["S3", "S3"]}).status_code == 422
    assert o.delete("/catalog/brands/Alpha/sites/S3").status_code == 200  # sans animation : retrait direct
    assert [s["site"] for s in o.get("/catalog/brands/Alpha/sites").json()["sites"]] == ["S1", "S2"]
    assert any(s["code"] == "S3" for s in o.get("/catalog").json()["sites"])  # le site lui-même existe toujours
    # « Retirer » sur un site où la marque a des animations : l'association SEULEMENT, aucune animation arrêtée ni modifiée
    before = {m_: _anims(o, "S1", m_) for m_ in ("2026-12", "2027-01", "2027-02", "2027-06")}
    r = o.delete("/catalog/brands/Alpha/sites/S1")
    assert r.status_code == 200 and r.json()["running_animations"] == 1 and "restent actives" in r.json()["message"]
    assert [s["site"] for s in o.get("/catalog/brands/Alpha/sites").json()["sites"]] == ["S2"]
    assert {m_: _anims(o, "S1", m_) for m_ in before} == before  # animations et configuration strictement inchangées
    unl = o.get("/catalog/brands/Alpha/sites", params={"month": "2027-02"}).json()["unlinked"]
    assert unl == [{"site": "S1", "name": "Site S1", "animations": 1}]  # signalées, arrêt possible séparément
    # action DISTINCTE : arrêt des animations, conséquences et date d'effet d'abord
    pv = o.get("/catalog/brands/Alpha/sites/S1/stop-preview", params={"from_month": "2027-02"}).json()
    assert len(pv["animations"]) == 1 and pv["last_day_kept"] == "2027-01-31"
    r = o.post("/catalog/brands/Alpha/sites/S1/stop-animations", json={"from_month": "2027-02"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "needs_confirmation"
    assert {m_: _anims(o, "S1", m_) for m_ in before} == before  # toujours rien de modifié
    r = o.post("/catalog/brands/Alpha/sites/S1/stop-animations", json={"from_month": "2027-02", "confirm": True})
    assert r.status_code == 200 and r.json()["stopped"] == 1
    assert _anims(o, "S1", "2027-02") == [] and _anims(o, "S1", "2026-12") == before["2026-12"]
    jan = _anims(o, "S1", "2027-01")  # janvier inchangé, sauf la date de fin de la version : 31/01, veille de la date d'effet
    assert [{k: v for k, v in a.items() if k != "valid_to"} for a in jan] == [{k: v for k, v in a.items() if k != "valid_to"} for a in before["2027-01"]]
    assert [a["valid_to"] for a in jan] == ["2027-01-31"]


def test_suppression_d_un_site_protegee(t):
    o = t["o"]
    p = o.get("/catalog/sites/S2/deletion-preview").json()
    assert p["has_history"] is False and p["brands"] == 1
    r = o.delete("/catalog/sites/S2")
    assert r.status_code == 200, r.text
    assert not any(s["code"] == "S2" for s in o.get("/catalog").json()["sites"])
    assert [s["site"] for s in o.get("/catalog/brands/Alpha/sites").json()["sites"]] == []  # S2 retiré avec le site (S1 retiré au test précédent)
    p = o.get("/catalog/sites/S1/deletion-preview").json()
    assert p["has_history"] is True and p["shifts"] > 0  # shifts planifiés : historique
    r = o.delete("/catalog/sites/S1")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "has_history" and "Archivez" in r.json()["detail"]["message"]
    assert any(s["code"] == "S1" for s in o.get("/catalog").json()["sites"])
    assert o.get(f"/periods/{t['pid']}/schedule").json()["assignments"]  # historique intact


def test_suppression_d_une_marque_protegee(t):
    o = t["o"]
    assert o.post("/catalog/brands", json={"name": "Beta"}).status_code == 201
    assert o.post("/catalog/animations", json={"site_code": "S3", "brand_code": "Beta", "start": "10:00", "end": "19:00", "weekdays": [5],
                                               "headcount": 1, "from_month": "2027-03"}).status_code == 201
    emp = o.post("/employees", json={"code": "ben", "name": "Ben", "brands": {"Beta": "priority", "Alpha": "secondary"}}).json()
    p = o.get("/catalog/brands/Beta/deletion-preview").json()
    assert p["has_history"] is False and p["animations"] == 1 and p["employees"] == 1
    r = o.delete("/catalog/brands/Beta")
    assert r.status_code == 200, r.text
    assert not any(b["code"] == "Beta" for b in o.get("/catalog").json()["brands"])
    assert _anims(o, "S3", "2027-03") == []
    ben = next(e for e in o.get("/employees").json() if e["id"] == emp["id"])
    assert ben["brands"] == {"Alpha": "secondary"}  # autorisation retirée, le reste de la fiche conservé
    r = o.delete("/catalog/brands/Alpha")  # heures imputées : historique
    assert r.status_code == 409 and r.json()["detail"]["code"] == "has_history"
    assert any(b["code"] == "Alpha" for b in o.get("/catalog").json()["brands"])
