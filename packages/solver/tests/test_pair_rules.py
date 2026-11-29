"""Contraintes entre collaborateurs (exigence 7) : trois règles distinctes, chacune appliquée exactement. Données fictives.
6 h–15 h et 12 h–21 h sont des shifts DIFFÉRENTS (matin / après-midi) qui SE CHEVAUCHENT pendant 3 h."""
from datetime import date, time

from planning_solver import solve
from planning_solver.model import PRIORITY, Assignment, Employee, Relation, Slot, SolverConfig, SolverInput
from planning_solver.validator import violations

D = date(2026, 11, 2)


def sl(sid, h0, h1):
    tmp = Slot(sid, D, "S", time(h0), time(h1), 60, {"A": 0})
    return Slot(sid, D, "S", time(h0), time(h1), 60, {"A": tmp.effective_minutes})


def inp(slots, emps):
    return SolverInput(D, D, slots, emps, [], config=SolverConfig(time_limit_s=10, workers=4))


def plan(i, pairs):
    s = {x.id: x for x in i.slots}
    return [Assignment(sid, eid, D, s[sid].start, s[sid].end, s[sid].hours.presence_minutes, 60, s[sid].effective_minutes, dict(s[sid].allocations)) for eid, sid in pairs]


def codes(i, pairs):
    return {v.code for v in violations(i, plan(i, pairs))}


def test_shifts_differents_autorise_un_chevauchement_mais_pas_le_meme_moment():
    mila = Employee("mila", "Mila", {"A": PRIORITY}, opposite_of="abdu", opposite_strict=True)
    abdu = Employee("abdu", "Abdu", {"A": PRIORITY}, opposite_of="mila", opposite_strict=True)
    i = inp([sl("m6", 6, 15), sl("m7", 7, 16), sl("a12", 12, 21)], [mila, abdu])
    assert "RELATION_SAME_SHIFT" not in codes(i, [("mila", "m6"), ("abdu", "a12")])  # matin / après-midi : autorisé (3 h de chevauchement)
    assert "RELATION_SAME_SHIFT" in codes(i, [("mila", "m6"), ("abdu", "m7")])       # deux shifts du matin : interdit
    res = solve(i)
    got = {a.employee_id: a.slot_id for a in res.assignments}
    assert not ({got.get("mila"), got.get("abdu")} >= {"m6", "m7"}), got  # le moteur ne les met jamais tous deux le matin


def test_pas_de_chevauchement_interdit_6h15h_avec_12h21h():
    a = Employee("a", "A", {"A": PRIORITY}, relations=[Relation("avoid_together", "b", True, "overlap")])
    b = Employee("b", "B", {"A": PRIORITY})
    i = inp([sl("m6", 6, 15), sl("a12", 12, 21)], [a, b])
    assert "RELATION_AVOID" in codes(i, [("a", "m6"), ("b", "a12")])
    res = solve(i)
    assert len({x.employee_id for x in res.assignments}) <= 1 or len(res.assignments) < 2


def test_pas_le_meme_jour():
    a = Employee("a", "A", {"A": PRIORITY}, relations=[Relation("avoid_together", "b", True, "day")])
    b = Employee("b", "B", {"A": PRIORITY})
    i = inp([sl("m6", 6, 10), sl("s17", 17, 21)], [a, b])  # sans chevauchement, mais le même jour
    assert "RELATION_AVOID" in codes(i, [("a", "m6"), ("b", "s17")])
