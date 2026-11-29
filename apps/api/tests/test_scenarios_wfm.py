"""Scénarios de bout en bout (exigence 14), données fictives : on vérifie les RÉSULTATS attendus, pas seulement l'absence d'erreur.

- journées de 8, 7 et 6 h comptées avec la pause (9 h–18 h avec 1 h de pause = 8 h), mêmes valeurs dans le planning et les compteurs ;
- minimum de jours par semaine respecté sur chaque semaine complète, et minimum > maximum refusé avec la cause ;
- « shifts différents » obligatoire : jamais le même moment de la journée le même jour (6 h–15 h et 12 h–21 h restent possibles)."""
import uuid
from collections import defaultdict
from datetime import date, timedelta

import pytest

from tests.conftest import make_client, register


def _run(o, pid):
    r = o.post(f"/periods/{pid}/runs", json={"time_limit_s": 10}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 202, r.text
    run = o.get(f"/runs/{r.json()['run_id']}").json()
    assert run["status"] == "termine", run
    return run


@pytest.fixture(scope="module")
def t():
    o = make_client()
    register(o, "Scénarios SA", f"scen-{uuid.uuid4().hex[:8]}@example.com")
    for code in ("S1", "S2"):
        assert o.post("/catalog/sites", json={"code": code, "name": f"Site {code}"}).status_code == 201
    for b in ("Alpha", "Beta"):
        assert o.post("/catalog/brands", json={"name": b}).status_code == 201
    week = [0, 1, 2, 3, 4, 5, 6]
    for start, end in (("09:00", "18:00"), ("09:00", "17:00"), ("09:00", "16:00")):  # 8 h, 7 h, 6 h comptées (1 h de pause)
        r = o.post("/catalog/animations", json={"site_code": "S1", "brand_code": "Alpha", "start": start, "end": end, "break_minutes": 60,
                                                "weekdays": week, "headcount": 1, "from_month": "2026-12"})
        assert r.status_code == 201, r.text
    for start, end, n in (("06:00", "15:00", 2), ("12:00", "21:00", 1)):
        assert o.post("/catalog/animations", json={"site_code": "S2", "brand_code": "Beta", "start": start, "end": end, "break_minutes": 60,
                                                   "weekdays": week, "headcount": n, "from_month": "2026-12"}).status_code == 201
    emps = {}
    for code, brands, extra in (("ana", {"Alpha": "priority"}, {}), ("ben", {"Alpha": "priority"}, {}), ("cleo", {"Alpha": "priority"}, {}),
                                ("dora", {"Alpha": "secondary"}, {"min_days_week": 3}),
                                ("mila", {"Beta": "priority"}, {}), ("abdu", {"Beta": "priority"}, {}), ("eve", {"Beta": "priority"}, {})):
        r = o.post("/employees", json={"code": code, "name": code.capitalize(), "brands": brands, **extra})
        assert r.status_code in (200, 201), r.text
        emps[code] = r.json()
    r = o.post("/relationship-preferences", json={"employee_id": emps["mila"]["id"], "other_employee_id": emps["abdu"]["id"],
                                                    "kind": "opposite_shifts", "strict": True})
    assert r.status_code in (200, 201), r.text
    pid = o.post("/periods/ensure", json={"year": 2026, "month": 12}).json()["id"]
    run = _run(o, pid)
    rows = o.get(f"/periods/{pid}/schedule").json()["assignments"]
    return dict(o=o, pid=pid, emps=emps, rows=rows, run=run)


def test_journees_de_8_7_6_heures_avec_pause(t):
    o, rows = t["o"], t["rows"]
    alpha = [a for a in rows if a["site"] == "S1"]
    expected = {"18:00:00": 480, "17:00:00": 420, "16:00:00": 360}
    assert {a["end"] for a in alpha} == set(expected)
    for a in alpha:
        assert a["break_minutes"] == 60 and a["effective_minutes"] == expected[a["end"]]
    for code in ("ana", "ben", "cleo", "dora"):  # compteurs du collaborateur = somme exacte de ses shifts
        e = t["emps"][code]
        tot = o.get(f"/employees/{e['id']}/month", params={"month": "2026-12"}).json()["totals"]
        assert tot["effective_minutes"] == sum(a["effective_minutes"] for a in rows if a["employee_id"] == e["id"])
        assert tot["effective_minutes"] <= 176 * 60  # plafond mensuel commun


def test_minimum_de_jours_par_semaine_complete(t):
    dora = t["emps"]["dora"]["id"]
    days = {date.fromisoformat(a["day"]) for a in t["rows"] if a["employee_id"] == dora}
    monday = date(2026, 12, 7)  # semaines ISO complètes de décembre 2026 : 7–13, 14–20, 21–27
    for k in range(3):
        wk = [monday + timedelta(days=7 * k + i) for i in range(7)]
        assert sum(1 for d in wk if d in days) >= 3, (wk[0], sorted(days))
    assert t["o"].get(f"/periods/{t['pid']}/conflicts").json()["hard_violations"] == []


def test_minimum_superieur_au_maximum_refuse(t):
    o, e = t["o"], t["emps"]["ana"]
    r = o.put(f"/employees/{e['id']}", json={"code": "ana", "name": "Ana", "brands": {"Alpha": "priority"},
                                             "max_days_period": "week", "max_days_count": 2, "min_days_week": 3})
    assert r.status_code == 422 and "dépasse le maximum" in r.text


def test_shifts_differents_obligatoire(t):
    rows, emps = t["rows"], t["emps"]
    moment = lambda a: "matin" if a["start"] < "10:00:00" else ("apres_midi" if a["start"] >= "12:00:00" else "milieu")  # noqa: E731
    seen = defaultdict(set)
    for a in rows:
        if a["employee_id"] in (emps["mila"]["id"], emps["abdu"]["id"]):
            seen[(a["day"], moment(a))].add(a["employee_id"])
    assert seen and all(len(v) == 1 for v in seen.values())  # jamais ensemble sur le même moment de la journée
    both_days = {d for (d, _m), v in seen.items()}
    together = [d for d in both_days if len({e for (dd, _m), v in seen.items() if dd == d for e in v}) == 2]
    assert together  # 6 h–15 h et 12 h–21 h le même jour : autorisé (« shifts différents » n'interdit pas le chevauchement)
