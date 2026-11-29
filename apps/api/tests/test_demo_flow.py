import io

import pytest
from openpyxl import load_workbook

from app.seed import seed
from tests.conftest import make_client


@pytest.fixture(scope="module")
def demo():
    import uuid
    domain = f"{uuid.uuid4().hex[:8]}.example"
    out = seed(domain=domain)
    pw = out["password"]

    def login(email):
        c = make_client()
        r = c.post("/auth/login", json={"email": email, "password": pw})
        assert r.status_code == 200, r.text
        c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        return c
    planner, manager = login(f"planner@{domain}"), login(f"manager@{domain}")
    pid = planner.get("/periods").json()[0]["id"]
    r = planner.post(f"/periods/{pid}/runs", json={"time_limit_s": 30}, headers={"Idempotency-Key": "k-1"})
    assert r.status_code == 202, r.text
    return dict(planner=planner, manager=manager, pid=pid, run=r.json()["run_id"], login=login,
                owner=login(f"owner@{domain}"), domain=domain)


def test_run_finished_with_diagnostic(demo):
    p = demo["planner"]
    run = p.get(f"/runs/{demo['run']}").json()
    assert run["status"] == "termine" and run["result_status"] == "partiellement_couvert"
    assert run["mode"] == "simulation_exploratoire"
    diag = p.get(f"/runs/{demo['run']}/diagnostic").json()["report"]
    codes = {i["code"] for i in diag["missing_data"]}
    assert {"CONTRACT_MISSING", "BRAND_REQUIREMENTS_MISSING"} <= codes
    assert diag["weights_used"]["coverage"] == 1000
    lt = {b["brand"]: b["remaining_minutes"] for b in diag["budgets"] if not b["requirements_defined"]}
    assert lt == {"Lindt": 3840, "Toblerone": 3840}


def test_idempotent_run(demo):
    r = demo["planner"].post(f"/periods/{demo['pid']}/runs", json={"time_limit_s": 30},
                             headers={"Idempotency-Key": "k-1"})
    assert r.json()["idempotent_replay"] and r.json()["run_id"] == demo["run"]


def test_schedule_matches_solver_demo(demo):
    s = demo["planner"].get(f"/periods/{demo['pid']}/schedule").json()
    keys = [a["slot_key"].split("|")[0] for a in s["assignments"]]
    assert sum(k.startswith("GVA3") for k in keys) == 90 and sum(k.startswith("GVA9") for k in keys) == 60
    assert sum(k.startswith("CARTIER") for k in keys) == 8
    # 1 624 h budgétées + 80 h de Pilar (10 shifts du dimanche, sans budget fourni)
    assert sum(a["effective_minutes"] for a in s["assignments"]) == 1704 * 60
    assert sum(k.startswith("PILAR") for k in keys) == 10
    cn = [a for a in s["assignments"] if a["slot_key"].startswith("CN-")]
    assert len(cn) == 17 and all(a["allocations"] == {"Cellcosmet": 240, "Nuxe": 240} for a in cn)
    assert s["uncovered"] == []
    assert demo["planner"].get(f"/periods/{demo['pid']}/conflicts").json()["hard_violations"] == []
    assert not [a for a in s["assignments"] if a["employee"] == "Sabrina" and a["start"] in ("12:00:00", "12:30:00")]


def test_lock_and_partial_reoptimization_preserve_locked(demo):
    p = demo["planner"]
    s = p.get(f"/periods/{demo['pid']}/schedule").json()
    target = next(a for a in s["assignments"] if a["slot_key"].startswith("GVA3") and a["employee"] != "Zaki")
    assert p.post(f"/assignments/{target['assignment_id']}/lock").json()["locked"]
    assert p.put(f"/assignments/{target['assignment_id']}", json={"employee_id": target["employee_id"]}
                 ).status_code == 409
    r = p.post(f"/periods/{demo['pid']}/reoptimize", json={"time_limit_s": 30})
    assert r.status_code == 202
    after = p.get(f"/periods/{demo['pid']}/schedule").json()
    same = next(a for a in after["assignments"] if a["slot_key"] == target["slot_key"])
    assert same["employee_id"] == target["employee_id"] and same["locked"]
    before = {a["slot_key"]: a["employee"] for a in s["assignments"]}
    changed = sum(1 for a in after["assignments"] if before.get(a["slot_key"]) != a["employee"])
    assert changed < 60  # stabilité : la réoptimisation ne rebat pas tout le planning


def _room(s) -> dict:
    """Heures encore disponibles sous le plafond mensuel de l'entreprise (176 h), par collaborateur."""
    used: dict = {}
    for x in s["assignments"]:
        used[x["employee_id"]] = used.get(x["employee_id"], 0) + x["effective_minutes"]
    return {k: 10560 - v for k, v in used.items()}


def _free_on(s, eid, day):
    """Ce collaborateur ne travaille ni ce jour-là ni la veille ou le lendemain (aucun « même jour » ni repos en jeu)."""
    import datetime as _dt
    d = _dt.date.fromisoformat(day)
    near = {(d + _dt.timedelta(days=k)).isoformat() for k in (-1, 0, 1)}
    return not any(x["employee_id"] == eid and x["day"] in near for x in s["assignments"])


def test_monthly_cap_refuses_a_manual_move_beyond_176_hours(demo):
    """Précondition créée explicitement (et non plus supposée du résultat du moteur, désormais équilibré) : le plafond de l'entreprise
    est fixé aux heures actuelles du collaborateur le plus chargé PARMI CEUX qui peuvent recevoir un shift d'un collègue (marques de sa
    fiche : l'habilitation est contrôlée avant le plafond), puis rétabli à 176 h."""
    p, o = demo["planner"], demo["owner"]
    s = p.get(f"/periods/{demo['pid']}/schedule").json()
    used: dict = {}
    for x in s["assignments"]:
        used[x["employee_id"]] = used.get(x["employee_id"], 0) + x["effective_minutes"]
    allowed = {e["id"]: set(e["brands"]) for e in p.get("/employees").json()}
    movable = {eid: next((x for x in s["assignments"] if x["employee_id"] != eid and not x["locked"] and set(x["allocations"]) <= allowed[eid]
                          and _free_on(s, eid, x["day"])), None)
               for eid in used}
    top, top_min = max(((k, v) for k, v in used.items() if movable[k]), key=lambda kv: kv[1])
    assert top_min % 60 == 0
    assert o.put("/settings/monthly-cap", json={"hours": top_min // 60}).status_code == 200
    try:
        a = movable[top]
        r = p.put(f"/assignments/{a['assignment_id']}", json={"employee_id": top})
        # refusé AVANT tout enregistrement (même contrôle que l'attribution depuis la journée), avec le plafond en cause
        d = r.json()["detail"]
        assert r.status_code == 409 and (d["code"] == "monthly_cap" or any(i["code"] == "MONTHLY_CAP" and i["level"] == "blocking" for i in d["issues"]))
        assert f"{top_min // 60} h" in r.text
        assert next(x for x in p.get(f"/periods/{demo['pid']}/schedule").json()["assignments"] if x["assignment_id"] == a["assignment_id"])["employee_id"] == a["employee_id"]
    finally:
        assert o.put("/settings/monthly-cap", json={"hours": 176}).status_code == 200


def test_manual_move_reports_conflicts_immediately(demo):
    p = demo["planner"]
    s = p.get(f"/periods/{demo['pid']}/schedule").json()
    room = _room(s)  # le plafond mensuel de 176 h refuserait un collaborateur déjà au maximum : on en choisit un qui a de la marge
    brands = {e["id"]: e["brands"] for e in p.get("/employees").json()}
    # n'importe quel couple (shift GVA9, collègue déjà sur GVA3 ce jour-là, autorisé sur la marque, avec de la marge) : indépendant de la
    # solution trouvée par le moteur (le premier shift GVA9 n'a pas toujours un tel collègue)
    a, other = next((a, x) for a in s["assignments"] if a["slot_key"].startswith("GVA9") and not a["locked"]
                    for x in s["assignments"] if x["day"] == a["day"] and x["employee_id"] != a["employee_id"] and x["slot_key"].startswith("GVA3")
                    and not x["locked"] and room[x["employee_id"]] >= a["effective_minutes"] and all(b in brands[x["employee_id"]] for b in a["allocations"]))
    # collègue déjà affecté ce jour-là : jamais deux affectations incompatibles — rien n'est enregistré sans « Déplacer »
    r = p.put(f"/assignments/{a['assignment_id']}", json={"employee_id": other["employee_id"], "expected_employee_id": a["employee_id"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "needs_move" and r.json()["detail"]["move"]["shift_id"] == other["shift_id"]
    assert next(x for x in p.get(f"/periods/{demo['pid']}/schedule").json()["assignments"] if x["assignment_id"] == a["assignment_id"])["employee_id"] == a["employee_id"]
    r = p.put(f"/assignments/{a['assignment_id']}", json={"employee_id": other["employee_id"], "expected_employee_id": a["employee_id"], "move_same_day": True})
    if r.status_code == 409 and r.json()["detail"]["code"] in ("needs_confirmation", "forbidden"):
        return  # d'autres règles en jeu (repos avec la veille…) : signalées, jamais appliquées sans confirmation — comportement attendu
    assert r.status_code == 200, r.text
    assert [v["shift_id"] for v in r.json()["vacated"]] == [other["shift_id"]]  # le poste libéré est signalé
    name = next(e["name"] for e in p.get("/employees").json() if e["id"] == other["employee_id"])
    assert not [c for c in r.json()["conflicts"] if ("OVERLAP" in c or "REST" in c) and name in c]  # aucune double affectation enregistrée


def test_versions_compare_and_publish_refused_when_exploratory(demo):
    p = demo["planner"]
    v1 = p.post(f"/periods/{demo['pid']}/versions").json()
    assert v1["exploratory"] is True
    s = p.get(f"/periods/{demo['pid']}/schedule").json()
    a = next(x for x in s["assignments"] if x["slot_key"].startswith("GVA3") and not x["locked"])
    emps = sorted(p.get("/employees").json(), key=lambda e: e["code"])
    room = _room(s)
    alt = next(e for e in emps if e["id"] != a["employee_id"] and room.get(e["id"], 10560) >= a["effective_minutes"] and _free_on(s, e["id"], a["day"])
               and all(b in e["brands"] for b in a["allocations"]))  # pas d'hypothèse sur un prénom ; sous le plafond ; libre ce jour-là
    moved = p.put(f"/assignments/{a['assignment_id']}", json={"employee_id": alt["id"]})
    assert moved.status_code == 200, moved.text
    v2 = p.post(f"/periods/{demo['pid']}/versions").json()
    cmp_ = p.get("/versions/compare", params={"a": v1["id"], "b": v2["id"]}).json()
    assert len(cmp_["changed"]) == 1
    assert p.post(f"/versions/{v2['id']}/publish").status_code == 403  # le planificateur ne publie pas
    assert demo["manager"].post(f"/versions/{v2['id']}/publish").status_code == 409  # exploratoire


def test_exports_filtered_and_scoped(demo):
    p, pid = demo["planner"], demo["pid"]
    emps = {e["code"]: e["id"] for e in p.get("/employees").json()}
    full = p.get(f"/periods/{pid}/export.csv").text.strip().splitlines()
    one = p.get(f"/periods/{pid}/export.csv", params={"employee_id": emps["jane"]}).text.strip().splitlines()
    assert len(full) > len(one) > 1 and all("Jane" in l for l in one[1:])
    cart = p.get(f"/periods/{pid}/export.csv", params={"site": "Cartier"}).text.strip().splitlines()
    assert len(cart) - 1 <= 8
    wb = load_workbook(io.BytesIO(p.get(f"/periods/{pid}/export.xlsx").content))
    assert wb.sheetnames == ["Planning", "Collaborateurs", "Budgets", "Alertes", "Hypothèses"]
    ics = p.get(f"/periods/{pid}/export.ics", params={"employee_id": emps["jane"]}).text
    assert ics.count("BEGIN:VEVENT") == len(one) - 1 and "TZID=Europe/Zurich" in ics
    assert p.get(f"/periods/{pid}/export.pdf").content.startswith(b"%PDF")
    emp_user = demo["login"](f"collaborateur@{demo['domain']}")
    assert emp_user.get(f"/periods/{pid}/export.csv").status_code == 403
    other = make_client()
    import uuid
    from tests.conftest import register
    register(other, "Autre tenant", f"{uuid.uuid4().hex}@example.com")
    assert other.get(f"/periods/{pid}/export.csv").status_code == 404


def test_cancel_and_audit(demo):
    p = demo["planner"]
    assert p.post(f"/runs/{demo['run']}/cancel").status_code == 409  # déjà terminée
    log = demo["manager"].get("/audit").json()
    actions = {a["action"] for a in log}
    assert {"optimization.requested", "optimization.finished", "assignment.lock"} <= actions
    assert "password" not in str(log).lower()


def test_no_contracts_invented_in_seed(demo):
    assert demo["planner"].get("/contracts").json() == []


def test_shift_edit_recomputes_hours_server_side(demo):
    p = demo["planner"]
    s = p.get(f"/periods/{demo['pid']}/schedule").json()
    a = next(x for x in s["assignments"] if x["slot_key"].startswith("CN-") and not x["locked"])
    # horaire autorisé (09h-18h) avec une pause de 90 min : durées recalculées par le serveur
    r = p.patch(f"/shifts/{a['shift_id']}", json={"start_time": "09:00:00", "end_time": "18:00:00", "break_minutes": 90})
    assert r.status_code == 200 and r.json()["presence_minutes"] == 540 and r.json()["effective_minutes"] == 450
    again = p.get(f"/periods/{demo['pid']}/schedule").json()
    cn = next(x for x in again["assignments"] if x["assignment_id"] == a["assignment_id"])
    assert sum(cn["allocations"].values()) == 450 and set(cn["allocations"]) == {"Cellcosmet", "Nuxe"}
    assert p.patch(f"/shifts/{a['shift_id']}", json={"start_time": "09:00", "end_time": "18:00",
                                                     "break_minutes": 700}).status_code == 422
    # remise à l'état initial
    assert p.patch(f"/shifts/{a['shift_id']}", json={"start_time": "09:00:00", "end_time": "18:00:00", "break_minutes": 60}).status_code == 200


def test_schedule_outside_allowed_hours_rejected_for_planner_allowed_for_admin_override(demo):
    p, owner = demo["planner"], demo["owner"]
    s = p.get(f"/periods/{demo['pid']}/schedule").json()
    a = next(x for x in s["assignments"] if x["slot_key"].startswith("CARTIER") and not x["locked"])
    info = p.get(f"/shifts/{a['shift_id']}/allowed-times").json()
    assert [(x["start"][:5], x["end"][:5]) for x in info["allowed"]] == [("08:00", "17:00")] and info["can_override"] is False
    bad = p.patch(f"/shifts/{a['shift_id']}", json={"start_time": "09:00:00", "end_time": "18:00:00", "break_minutes": 60})
    assert bad.status_code == 422 and "Horaires autorisés : 08:00–17:00" in bad.json()["detail"]
    assert owner.get(f"/shifts/{a['shift_id']}/allowed-times").json()["can_override"] is True
    hors = {"start_time": "09:00:00", "end_time": "18:00:00", "break_minutes": 60}
    nok = owner.patch(f"/shifts/{a['shift_id']}", json=hors)  # hors grille : dérogation explicite exigée, rien n'est enregistré avant
    assert nok.status_code == 409 and any(i["code"] == "SCHEDULE_NOT_ALLOWED" for i in nok.json()["detail"]["issues"])
    assert owner.patch(f"/shifts/{a['shift_id']}", json={**hors, "force": True}).json()["detail"]["code"] == "reason_required"  # et motivée
    ok = owner.patch(f"/shifts/{a['shift_id']}", json={**hors, "force": True, "reason": "ouverture tardive"})
    assert ok.status_code == 200
    assert owner.patch(f"/shifts/{a['shift_id']}", json={"start_time": "08:00:00", "end_time": "17:00:00", "break_minutes": 60}).status_code == 200
    assert any(x["action"] == "shift.schedule_override" for x in owner.get("/audit").json())


def test_provided_schedules_are_not_hypotheses_and_limits_stay_flagged(demo):
    p = demo["planner"]
    tpl = {t["code"]: t for t in p.get("/shift-templates").json()}
    # Cailler, Nuxe/Cellcosmet, Valmont, GVA3, Pilar : horaires fournis -> plus d'hypothèse
    for code in ("CAILLER-09", "CN-09", "VALMONT-08", "GVA3-06", "PILAR-06", "PILAR-11"):
        assert not tpl[code]["is_hypothesis"], code
    assert {t["code"] for t in tpl.values() if t["scope_code"] == "Nuxe/Cellcosmet"} == {"CN-09"}  # un seul horaire autorisé
    assert {(t["start_time"][:5], t["end_time"][:5]) for t in tpl.values() if t["scope_code"] == "Pilar"} == {("06:00", "15:00"), ("11:00", "20:00")}
    assert {t["code"] for t in tpl.values() if t["scope_type"] == "group"} == {"ALCOOL-09"}
    report = p.get(f"/runs/{demo['run']}/diagnostic").json()["report"]
    hyp = [i["message"] for i in report["missing_data"] if i["code"] == "HYPOTHESIS"]
    assert any("Pilar" in h and "NON VALIDÉ" in h for h in hyp)
    legal = next(i for i in report["missing_data"] if i["code"] == "LEGAL_REVIEW")
    assert "Non commercialisable" in legal["message"]
    codes = {i["code"] for i in report["missing_data"]}
    assert {"BRAND_BUDGET_MISSING", "SUNDAY_QUOTAS"} <= codes
    wb = load_workbook(io.BytesIO(p.get(f"/periods/{demo['pid']}/export.xlsx").content))
    rows = [r[0] for r in wb["Hypothèses"].iter_rows(values_only=True)]
    assert any("non commercialisable" in str(r) for r in rows)
