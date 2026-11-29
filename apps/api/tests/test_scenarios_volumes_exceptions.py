"""Volumes mensuels par site d'une même marque, et exceptions ponctuelles sur une animation (données fictives).

Volumes : une marque « Ploom » animée à GVA3 et GVA9, avec un volume propre à chaque site ; génération, contrôle indépendant, bilans et
préremplissage des nouveaux mois tiennent compte de chaque site, sans double compte et sans toucher aux budgets « marque entière ».
Exceptions : une date modifiée (horaires, nombre de personnes), annulée ou ajoutée, sans changer le reste de l'animation ; contrôlée
AVANT l'enregistrement (repos, retrait d'un shift attribué), visible sur le planning et inscrite dans l'historique."""
import uuid
from datetime import date

import pytest

from tests.conftest import make_client, register


def _run(o, pid, limit=10):
    r = o.post(f"/periods/{pid}/runs", json={"time_limit_s": limit}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 202, r.text
    run = o.get(f"/runs/{r.json()['run_id']}").json()
    assert run["status"] == "termine", run
    return run


def _rows(o, pid):
    return o.get(f"/periods/{pid}/schedule").json()


# ------------------------------------------------------------------------------------------------------------------ volumes par site
@pytest.fixture(scope="module")
def v():
    o = make_client()
    register(o, "Volumes SA", f"vol-{uuid.uuid4().hex[:8]}@example.com")
    for code in ("GVA3", "GVA9"):
        assert o.post("/catalog/sites", json={"code": code, "name": code}).status_code == 201
    assert o.post("/catalog/brands", json={"name": "Ploom"}).status_code == 201
    for site in ("GVA3", "GVA9"):  # besoins optionnels tous les jours : le volume de chaque site décide combien en planifier
        r = o.post("/catalog/animations", json={"site_code": site, "brand_code": "Ploom", "start": "09:00", "end": "18:00", "weekdays": list(range(7)),
                                                "headcount": 1, "mandatory": False, "from_month": "2026-12"})
        assert r.status_code == 201, r.text
    emps = [o.post("/employees", json={"code": c, "name": c.capitalize(), "brands": {"Ploom": "priority"}}).json() for c in ("ana", "ben", "cleo", "dora")]
    pid = o.post("/periods/ensure", json={"year": 2026, "month": 12}).json()["id"]
    for site, hours in (("GVA3", 80), ("GVA9", 40)):
        r = o.put(f"/periods/{pid}/brands/Ploom", json={"site_code": site, "budget_minutes": hours * 60})
        assert r.status_code == 200, r.text
    _run(o, pid)
    return dict(o=o, pid=pid, emps=emps)


def test_volume_par_site_respecte_a_la_generation(v):
    o, pid = v["o"], v["pid"]
    rows = _rows(o, pid)["assignments"]
    by_site = {s: sum(a["allocations"]["Ploom"] for a in rows if a["site"] == s) for s in ("GVA3", "GVA9")}
    assert by_site == {"GVA3": 80 * 60, "GVA9": 40 * 60}  # 10 shifts de 8 h à GVA3, 5 à GVA9 : chaque site son volume
    assert o.get(f"/periods/{pid}/conflicts").json()["hard_violations"] == []


def test_volume_par_site_dans_la_preparation_et_les_bilans(v):
    o, pid = v["o"], v["pid"]
    b = next(x for x in o.get(f"/periods/{pid}/brands").json() if x["code"] == "Ploom")
    sites = {x["site"]: x for x in b["site_budgets"]}
    assert sites["GVA3"]["budget_minutes"] == 80 * 60 and sites["GVA9"]["budget_minutes"] == 40 * 60
    assert b["budget_minutes"] is None and b["volume_minutes"] == 120 * 60  # volume du mois = somme des sites (pas de budget global)
    assert o.get(f"/periods/{pid}/readiness").json()["budget_minutes"] == 120 * 60
    dash = {x["brand"]: x for x in o.get(f"/periods/{pid}/dashboard").json()["budgets"]}
    assert dash["Ploom (GVA3)"]["planned_minutes"] == 80 * 60 and dash["Ploom (GVA9)"]["remaining_minutes"] == 0
    fin = {x["name"]: x for x in o.get("/reports/finance", params={"month": "2026-12"}).json()["by_brand"]}
    assert fin["Ploom"]["requested_minutes"] == 120 * 60  # heures demandées : somme des sites, jamais comptée deux fois


def test_controle_independant_d_un_volume_de_site_depasse(v):
    o, pid = v["o"], v["pid"]
    assert o.put(f"/periods/{pid}/brands/Ploom", json={"site_code": "GVA9", "budget_minutes": 32 * 60}).status_code == 200
    hard = o.get(f"/periods/{pid}/conflicts").json()["hard_violations"]
    assert any(h.startswith("BUDGET_EXCEEDED: Ploom (GVA9)") for h in hard) and not any("Ploom (GVA3)" in h for h in hard)
    assert o.put(f"/periods/{pid}/brands/Ploom", json={"site_code": "GVA9", "budget_minutes": 40 * 60}).status_code == 200
    assert o.get(f"/periods/{pid}/conflicts").json()["hard_violations"] == []


def test_volumes_de_base_par_site_preremplis_dans_un_nouveau_mois(v):
    o = v["o"]
    r = o.patch("/catalog/brands/Ploom", json={"base_site_hours": {"GVA3": 720, "GVA9": 480}})
    assert r.status_code == 200, r.text
    cat = next(b for b in o.get("/catalog?month=2027-01").json()["brands"] if b["code"] == "Ploom")
    assert cat["base_site_budgets"] == {"GVA3": 720 * 60, "GVA9": 480 * 60} and cat["sites"] == ["GVA3", "GVA9"]
    jan = o.post("/periods/ensure", json={"year": 2027, "month": 1}).json()["id"]
    b = next(x for x in o.get(f"/periods/{jan}/brands").json() if x["code"] == "Ploom")
    assert {x["site"]: x["budget_minutes"] for x in b["site_budgets"]} == {"GVA3": 720 * 60, "GVA9": 480 * 60}
    dec = next(x for x in o.get(f"/periods/{v['pid']}/brands").json() if x["code"] == "Ploom")  # décembre inchangé
    assert {x["site"]: x["budget_minutes"] for x in dec["site_budgets"]} == {"GVA3": 80 * 60, "GVA9": 40 * 60}


# ------------------------------------------------------------------------------------------------------------------ exceptions
@pytest.fixture(scope="module")
def x():
    o = make_client()
    register(o, "Exceptions SA", f"exc-{uuid.uuid4().hex[:8]}@example.com")
    assert o.post("/catalog/sites", json={"code": "AERO", "name": "Aéroport"}).status_code == 201
    assert o.post("/catalog/brands", json={"name": "Alpha"}).status_code == 201
    r = o.post("/catalog/animations", json={"site_code": "AERO", "brand_code": "Alpha", "start": "09:00", "end": "18:00", "weekdays": [0, 1, 2, 3, 4],
                                            "headcount": 1, "from_month": "2026-12"})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    emps = {c: o.post("/employees", json={"code": c, "name": c.capitalize(), "brands": {"Alpha": "priority"}}).json() for c in ("ana", "ben", "cleo")}
    pid = o.post("/periods/ensure", json={"year": 2026, "month": 12}).json()["id"]
    _run(o, pid)
    return dict(o=o, pid=pid, rid=rid, emps=emps)


def _day(rows, d):
    return [a for a in rows if a["day"] == d]


def test_exception_horaires_du_jour_seulement(x):
    o, pid, rid = x["o"], x["pid"], x["rid"]
    before = _rows(o, pid)["assignments"]
    r = o.put(f"/catalog/animations/{rid}/exceptions/2026-12-03", json={"kind": "change", "start": "09:00", "end": "16:00", "note": "inventaire"})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == 1
    after = _rows(o, pid)["assignments"]
    d3 = _day(after, "2026-12-03")
    assert len(d3) == 1 and d3[0]["end"] == "16:00:00" and d3[0]["effective_minutes"] == 360  # 7 h de présence - 1 h de pause = 6 h
    assert d3[0]["employee_id"] == _day(before, "2026-12-03")[0]["employee_id"]  # même titulaire
    assert d3[0]["exception"]["label"] == "Modifiée ce jour-là" and d3[0]["exception"]["note"] == "inventaire"
    assert all(a["end"] == "18:00:00" and a["effective_minutes"] == 480 for a in after if a["day"] != "2026-12-03")  # autres jours inchangés
    assert sum(d3[0]["allocations"].values()) == 360  # imputation recalculée, jamais doublée
    cat = next(s for s in o.get("/catalog?month=2026-12").json()["sites"] if s["code"] == "AERO")["animations"][0]
    assert cat["start"] == "09:00" and cat["end"] == "18:00" and [e["day"] for e in cat["exceptions"]] == ["2026-12-03"]
    hist = o.get("/history", params={"period_id": pid}).json()["items"]
    item = next(h for h in hist if h["kind"] == "exception")
    assert "Exception ponctuelle" in item["title"] and any("09:00–18:00 → 09:00–16:00" in ln for ln in item["lines"])


def test_exception_controlee_avant_enregistrement_repos(x):
    o, pid, rid = x["o"], x["pid"], x["rid"]
    rows = _rows(o, pid)["assignments"]
    # titulaire qui travaille aussi le lendemain à 9 h : finir à 23 h 30 laisserait 9 h 30 de repos
    d = next(a for a in rows if a["day"] < "2026-12-31" and any(b["day"] == date.fromordinal(date.fromisoformat(a["day"]).toordinal() + 1).isoformat()
                                                                and b["employee_id"] == a["employee_id"] for b in rows) and a["day"] != "2026-12-03")
    r = o.put(f"/catalog/animations/{rid}/exceptions/{d['day']}", json={"kind": "change", "start": "14:30", "end": "23:30"})
    assert r.status_code == 409, r.text
    det = r.json()["detail"]
    assert det["code"] == "needs_confirmation" and any(i["code"] == "REST" for i in det["issues"])
    assert _rows(o, pid)["assignments"] == rows  # rien n'a changé
    assert not [e for e in o.get(f"/catalog/animations/{rid}/exceptions").json() if e["day"] == d["day"]]  # exception non enregistrée
    r = o.put(f"/catalog/animations/{rid}/exceptions/{d['day']}", json={"kind": "change", "start": "14:30", "end": "23:30", "force": True, "reason": "soirée client"})
    assert r.status_code == 200 and r.json()["forced"] is True
    item = next(h for h in o.get("/history", params={"period_id": pid}).json()["items"] if h["kind"] == "exception")
    assert any("soirée client" in ln for ln in item["lines"])
    assert o.delete(f"/catalog/animations/{rid}/exceptions/{d['day']}", params={"force": True}).status_code == 200  # retour à 9 h–18 h
    assert next(a for a in _rows(o, pid)["assignments"] if a["day"] == d["day"])["end"] == "18:00:00"


def test_annulation_d_un_jour_attribue_demande_confirmation(x):
    o, pid, rid = x["o"], x["pid"], x["rid"]
    day = "2026-12-08"
    holder = _day(_rows(o, pid)["assignments"], day)[0]
    r = o.put(f"/catalog/animations/{rid}/exceptions/{day}", json={"kind": "cancel", "note": "fermeture"})
    assert r.status_code == 409 and any(i["code"] == "SHIFT_CANCELLED" and holder["employee"] in i["message"] for i in r.json()["detail"]["issues"])
    assert len(_day(_rows(o, pid)["assignments"], day)) == 1
    r = o.put(f"/catalog/animations/{rid}/exceptions/{day}", json={"kind": "cancel", "note": "fermeture", "force": True})
    assert r.status_code == 200 and r.json()["removed"] == 1
    s = _rows(o, pid)
    assert not _day(s["assignments"], day) and not [u for u in s["uncovered"] if u["day"] == day]  # plus de besoin ce jour-là
    assert o.get(f"/periods/{pid}/conflicts").json()["hard_violations"] == []
    # retrait de l'exception : le besoin revient, à attribuer
    assert o.delete(f"/catalog/animations/{rid}/exceptions/{day}").status_code == 200
    assert [u for u in _rows(o, pid)["uncovered"] if u["day"] == day]


def test_personnes_en_plus_et_journee_exceptionnelle(x):
    o, pid, rid = x["o"], x["pid"], x["rid"]
    r = o.put(f"/catalog/animations/{rid}/exceptions/2026-12-10", json={"kind": "change", "headcount": 2})
    assert r.status_code == 200 and r.json()["created"] == 1
    unc = [u for u in _rows(o, pid)["uncovered"] if u["day"] == "2026-12-10"]
    assert len(unc) == 1 and unc[0]["exception"]["kind"] == "change"
    sat = "2026-12-12"  # samedi : l'animation ne fonctionne pas d'habitude
    assert o.put(f"/catalog/animations/{rid}/exceptions/{sat}", json={"kind": "change", "start": "10:00", "end": "17:00"}).status_code == 422
    r = o.put(f"/catalog/animations/{rid}/exceptions/{sat}", json={"kind": "add", "start": "10:00", "end": "17:00", "note": "ouverture exceptionnelle"})
    assert r.status_code == 200 and r.json()["created"] == 1
    assert [u for u in _rows(o, pid)["uncovered"] if u["day"] == sat and u["start"] == "10:00:00"]
    assert o.put(f"/catalog/animations/{rid}/exceptions/2026-12-14", json={"kind": "add"}).status_code == 422  # lundi : déjà un jour d'animation
    assert o.put(f"/catalog/animations/{rid}/exceptions/2026-12-15", json={"kind": "change", "start": "09:00", "end": "18:00"}).status_code == 422  # rien ne change


def test_regeneration_respecte_les_exceptions(x):
    o, pid, rid = x["o"], x["pid"], x["rid"]
    _run(o, pid)
    s = _rows(o, pid)
    assert _day(s["assignments"], "2026-12-03")[0]["end"] == "16:00:00"
    assert len(_day(s["assignments"], "2026-12-10")) + len([u for u in s["uncovered"] if u["day"] == "2026-12-10"]) == 2
    assert len(_day(s["assignments"], "2026-12-12")) == 1  # journée exceptionnelle pourvue
    assert o.get(f"/periods/{pid}/conflicts").json()["hard_violations"] == []
    # exception d'un mois sans planning : enregistrée, appliquée à sa génération
    assert o.put(f"/catalog/animations/{rid}/exceptions/2027-02-01", json={"kind": "cancel"}).status_code == 200
    assert [e["day"] for e in o.get(f"/catalog/animations/{rid}/exceptions").json()][-1] == "2027-02-01"
