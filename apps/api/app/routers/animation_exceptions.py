"""Exceptions ponctuelles sur une animation : UNE date modifiée sans toucher au reste de l'animation (ni aux autres jours, ni aux autres mois).

Types : « cancel » (pas d'animation ce jour-là), « change » (horaires, pause ou nombre de personnes du jour), « add » (journée exceptionnelle
un jour où l'animation ne fonctionne pas d'habitude). L'exception est rattachée au code STABLE du besoin et appliquée par `build_input` :
génération, contrôles, couverture et bilans la voient de la même façon.

Si un planning existe déjà pour ce jour, l'effet sur les shifts enregistrés est contrôlé AVANT l'enregistrement, avec les mêmes contrôles
qu'une modification manuelle (disponibilités, autorisations, repos, jours consécutifs, plafonds, conflits) : règle non dérogeable -> refus ;
dérogation -> confirmation explicite, motivée et tracée ; personne qui perdrait son shift -> confirmation. Rien n'est modifié sans ce choix.
Chaque exception (création, modification, retrait) est inscrite au journal, avec les personnes concernées."""
from datetime import date, time
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from planning_solver.timecalc import shift_hours

from .. import models as m
from ..deps import Ctx, audit, get_or_404, require
from ..history import shift_context
from ..limits import guard_monthly_cap, month_minutes
from ..optimize import ensure_frozen
from ..period_state import ensure_editable
from ..services_bridge import build_input
from .manual_shifts import Pre, _decide, _issue, _issues
from .planning import _conflicts, set_shift_times

router = APIRouter(tags=["exceptions ponctuelles"])
DAYS_FR = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
KIND_LABEL = {"cancel": "Annulée ce jour-là", "change": "Modifiée ce jour-là", "add": "Journée exceptionnelle"}


def _base_code(slot_key: str) -> str:
    return slot_key.split("|", 1)[0].split("#", 1)[0]


def _version_on(ctx: Ctx, rid: str, day: date) -> m.StaffingRequirement:
    """Version du besoin (même code stable) en vigueur à cette date."""
    r0 = get_or_404(ctx, m.StaffingRequirement, rid)
    for r in ctx.db.scalars(select(m.StaffingRequirement).where(m.StaffingRequirement.code == r0.code)):
        if (r.valid_from is None or r.valid_from <= day) and (r.valid_to is None or r.valid_to >= day):
            return r
    raise HTTPException(422, f"Cette animation n'est pas en vigueur le {day:%d/%m/%Y}.")


def _runs_on(r: m.StaffingRequirement, day: date) -> bool:
    return (day.isoformat() in (r.dates or [])) if r.dates else (day.weekday() in (r.weekdays or []))


def _hhmm(v: Optional[str]) -> Optional[time]:
    if v is None or v == "":
        return None
    try:
        return time.fromisoformat(v)
    except ValueError:
        raise HTTPException(422, "Horaire invalide (HH:MM)")


def _view(x: m.RequirementException, t: m.ShiftTemplate) -> dict:
    st, en = x.start_time or t.start_time, x.end_time or t.end_time
    brk = x.break_minutes if x.break_minutes is not None else t.break_minutes
    out = {"day": x.day.isoformat(), "kind": x.kind, "label": KIND_LABEL[x.kind], "note": x.note, "headcount": x.headcount}
    if x.kind != "cancel":
        h = shift_hours(x.day, st, en, brk)
        out.update(start=st.isoformat()[:5], end=en.isoformat()[:5], break_minutes=brk, effective_minutes=h.effective_minutes)
    return out


@router.get("/catalog/animations/{rid}/exceptions")
def list_exceptions(rid: str, ctx: Ctx = Depends(require("referential.read"))):
    r = get_or_404(ctx, m.StaffingRequirement, rid)
    t = ctx.db.get(m.ShiftTemplate, r.template_id)
    rows = ctx.db.scalars(select(m.RequirementException).where(m.RequirementException.requirement_code == r.code).order_by(m.RequirementException.day))
    return [_view(x, t) for x in rows]


class ExceptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["cancel", "change", "add"]
    start: Optional[str] = None
    end: Optional[str] = None
    break_minutes: Optional[int] = Field(None, ge=0, le=240)
    headcount: Optional[int] = Field(None, ge=1, le=50)
    note: Optional[str] = Field(None, max_length=200)
    force: bool = False  # confirmation explicite (dérogation ou retrait d'un shift attribué) après avoir vu les conséquences
    reason: Optional[str] = Field(None, max_length=300)


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False
    reason: Optional[str] = Field(None, max_length=300)


def _apply(ctx: Ctx, r: m.StaffingRequirement, day: date, write, force: bool, reason: Optional[str], action: str, detail: dict) -> dict:
    """Contrôle puis applique l'effet de `write()` (écriture de l'exception) sur les plannings existants de ce jour. Tout ou rien."""
    periods = list(ctx.db.scalars(select(m.PlanningPeriod).where(m.PlanningPeriod.start_date <= day, m.PlanningPeriod.end_date >= day,
                                                                  m.PlanningPeriod.deleted_at.is_(None))))
    for p in periods:
        ensure_editable(ctx.db, p.id)  # planning archivé : consultable, jamais modifié en douce
    before = {p.id: Pre(ctx, p) for p in periods}  # état AVANT l'exception (référence des contrôles)
    write()
    ctx.db.flush()
    plan, issues, people = [], [], set()
    for p in periods:
        inp = build_input(ctx.db, p, {"cap": "current"})
        target = {s.id: s for s in inp.slots if s.day == day and _base_code(s.id) == r.code}
        shifts = [sh for sh in ctx.db.scalars(select(m.Shift).where(m.Shift.period_id == p.id, m.Shift.day == day)) if _base_code(sh.slot_key) == r.code]
        have = {sh.slot_key for sh in shifts}
        for sh in shifts:
            a = ctx.db.scalar(select(m.Assignment).where(m.Assignment.shift_id == sh.id))
            e = ctx.db.get(m.Employee, a.employee_id) if a else None
            label = f"{sh.site_code} {sh.start_time:%H:%M}–{sh.end_time:%H:%M}"
            ts = target.get(sh.slot_key)
            if ts is None:  # shift supprimé ce jour-là (animation annulée ou moins de personnes)
                if e is not None:
                    people.add(e.id)
                    issues.append(_issue("SHIFT_CANCELLED", "soft", f"{e.name} perd son shift du {DAYS_FR[day.weekday()]} {day:%d/%m} ({label}).",
                                         rule="Exception ponctuelle", consequence=f"Le shift est retiré du planning de {e.name}."))
                plan.append(("remove", p, sh, a, e, None))
            elif (sh.start_time, sh.end_time, sh.break_minutes) != (ts.start, ts.end, ts.break_minutes):
                if e is not None:  # mêmes contrôles qu'une affectation manuelle, sur le shift tel qu'il deviendrait
                    people.add(e.id)
                    if a.locked:
                        issues.append(_issue("LOCKED", "override", f"Le shift de {e.name} est verrouillé : le modifier demande une autorisation.",
                                             rule="Verrouillage", consequence="Le shift garde son titulaire et son verrou avec les nouveaux horaires."))
                    for i in _issues(ctx, p, e, sh, None, before[p.id], slot=ts, released=(sh.id,)):
                        if i["code"] != "SAME_DAY" or i["move"]["shift_id"] != str(sh.id):
                            issues.append({**i, "message": f"{i['message']} (nouvel horaire {ts.start:%H:%M}–{ts.end:%H:%M})"})
                plan.append(("change", p, sh, a, e, ts))
        for key, ts in target.items():
            if key not in have and ts.mandatory:
                plan.append(("create", p, None, None, None, ts))
    rule = [i for i in issues if i["level"] != "soft"]
    if rule:
        _decide(ctx, issues, tuple(people), force, "Cette exception est", reason)
    elif issues and not force:
        raise HTTPException(409, detail={"code": "needs_confirmation", "issues": issues, "can_override": True,
                                         "message": "Cette exception retire ou modifie des shifts déjà attribués. Confirmez, ou annulez : rien n'a été modifié."})
    months = [(day.year, day.month)]
    minutes_before = month_minutes(ctx.db, list(people), months)
    effects: dict = {}
    for kind, p, sh, a, e, ts in plan:
        ctx_ = shift_context(ctx.db, sh) if sh is not None else None
        row = effects.setdefault(p.id, {"period": p, "removed": [], "changed": [], "created": []})
        if kind == "remove":
            if a is not None:
                audit(ctx, "assignment.manual_remove", "assignment", a.id, {**ctx_, "from": {"id": str(e.id), "name": e.name}, "to": None,
                                                                            "employee_ids": [str(e.id)], "reason": f"exception ponctuelle : {detail.get('label')}"})
                ctx.db.delete(a)
                ctx.db.flush()
            ctx.db.delete(sh)
            row["removed"].append({"site": ctx_["site"], "start": ctx_["start"][:5], "end": ctx_["end"][:5], "employee": e.name if e else None})
        elif kind == "change":
            old = (ctx_["start"][:5], ctx_["end"][:5], sh.break_minutes)
            set_shift_times(ctx.db, sh, ts.start, ts.end, ts.break_minutes)
            row["changed"].append({"site": sh.site_code, "before": {"start": old[0], "end": old[1], "break_minutes": old[2]},
                                   "after": {"start": f"{ts.start:%H:%M}", "end": f"{ts.end:%H:%M}", "break_minutes": ts.break_minutes},
                                   "employee": e.name if e else None})
        else:
            h = ts.hours
            ctx.db.add(m.Shift(tenant_id=ctx.tenant_id, period_id=p.id, slot_key=ts.id, day=ts.day, site_code=ts.site, start_time=ts.start, end_time=ts.end,
                               break_minutes=ts.break_minutes, presence_minutes=h.presence_minutes, effective_minutes=h.effective_minutes))
            row["created"].append({"site": ts.site, "start": f"{ts.start:%H:%M}", "end": f"{ts.end:%H:%M}"})
    ctx.db.flush()
    guard_monthly_cap(ctx.db, ctx.tenant_id, minutes_before, list(people), months)  # filet de sécurité : tout ou rien
    extra = {"forced": bool(issues), "reason": reason, "issues": [i["message"] for i in issues]}
    affected = [x for x in effects.values() if x["removed"] or x["changed"] or x["created"]]
    for x in affected:
        ensure_frozen(ctx.db, x["period"])
        audit(ctx, action, "requirement", r.id, {**detail, **extra, "period_id": str(x["period"].id), "period": x["period"].name,
                                                 "removed": x["removed"], "changed": x["changed"], "created": x["created"]})
    if not affected:
        audit(ctx, action, "requirement", r.id, {**detail, **extra, "removed": [], "changed": [], "created": []})
    return {"forced": bool(issues), "removed": sum(len(x["removed"]) for x in affected), "changed": sum(len(x["changed"]) for x in affected),
            "created": sum(len(x["created"]) for x in affected), "conflicts": _conflicts(ctx, affected[0]["period"].id) if affected else []}


def _detail(ctx: Ctx, r: m.StaffingRequirement, day: date, x: Optional[m.RequirementException], t: m.ShiftTemplate) -> dict:
    brand = next(iter(r.allocations or {}), "")
    site = ctx.db.scalar(select(m.Site.name).where(m.Site.code == r.site_code)) or r.site_code
    v = _view(x, t) if x is not None else None
    return {"code": r.code, "day": day.isoformat(), "site": r.site_code, "site_name": site, "brands": [brand] if brand else [],
            "usual": {"start": t.start_time.isoformat()[:5], "end": t.end_time.isoformat()[:5], "break_minutes": t.break_minutes, "headcount": r.headcount or 1},
            "exception": v, "label": v["label"] if v else "retour à l'animation habituelle"}


@router.put("/catalog/animations/{rid}/exceptions/{day}")
def set_exception(rid: str, day: date, body: ExceptionIn, ctx: Ctx = Depends(require("referential.write"))):
    """Crée ou remplace l'exception d'UNE date. Les autres jours et les autres mois de l'animation ne changent pas."""
    r = _version_on(ctx, rid, day)
    t = ctx.db.get(m.ShiftTemplate, r.template_id)
    runs = _runs_on(r, day)
    if body.kind in ("cancel", "change") and not runs:
        raise HTTPException(422, f"Cette animation ne fonctionne pas le {DAYS_FR[day.weekday()]} {day:%d/%m} : choisissez « Journée exceptionnelle ».")
    if body.kind == "add" and runs:
        raise HTTPException(422, f"Cette animation fonctionne déjà le {DAYS_FR[day.weekday()]} {day:%d/%m} : choisissez « Modifier ce jour-là ».")
    st, en = _hhmm(body.start), _hhmm(body.end)
    if body.kind != "cancel":
        try:
            shift_hours(day, st or t.start_time, en or t.end_time, body.break_minutes if body.break_minutes is not None else t.break_minutes)
        except ValueError as e:
            raise HTTPException(422, str(e))
        same = ((st or t.start_time), (en or t.end_time)) == (t.start_time, t.end_time) and body.break_minutes in (None, t.break_minutes) \
            and body.headcount in (None, r.headcount or 1)
        if body.kind == "change" and same:
            raise HTTPException(422, "Rien ne change ce jour-là par rapport à l'animation habituelle.")
    cur = ctx.db.scalar(select(m.RequirementException).where(m.RequirementException.requirement_code == r.code, m.RequirementException.day == day))
    before = _view(cur, t) if cur is not None else None
    new = m.RequirementException(tenant_id=ctx.tenant_id, requirement_code=r.code, day=day, kind=body.kind, note=(body.note or "").strip() or None,
                                 created_by=ctx.user.id, start_time=None if body.kind == "cancel" else st, end_time=None if body.kind == "cancel" else en,
                                 break_minutes=None if body.kind == "cancel" else body.break_minutes, headcount=None if body.kind == "cancel" else body.headcount)
    detail = {**_detail(ctx, r, day, new, t), "before": before}

    def write():
        if cur is not None:
            ctx.db.delete(cur)
            ctx.db.flush()
        ctx.db.add(new)

    res = _apply(ctx, r, day, write, body.force, body.reason, "animation.exception", detail)
    return {**res, "exception": _view(new, t)}


@router.delete("/catalog/animations/{rid}/exceptions/{day}")
def remove_exception(rid: str, day: date, force: bool = False, reason: Optional[str] = None, ctx: Ctx = Depends(require("referential.write"))):
    """Retire l'exception : la date reprend l'animation habituelle, avec les mêmes contrôles avant l'enregistrement."""
    r = _version_on(ctx, rid, day)
    t = ctx.db.get(m.ShiftTemplate, r.template_id)
    cur = ctx.db.scalar(select(m.RequirementException).where(m.RequirementException.requirement_code == r.code, m.RequirementException.day == day))
    if cur is None:
        raise HTTPException(404, "Aucune exception à cette date.")
    detail = {**_detail(ctx, r, day, None, t), "before": _view(cur, t)}
    return _apply(ctx, r, day, lambda: ctx.db.delete(cur), force, reason, "animation.exception_removed", detail)


def exceptions_by_slot(db, keys: List[str]) -> dict:
    """{(code, jour iso): {kind, label, note}} pour signaler les exceptions sur les shifts du planning."""
    days = {k.split("|", 1)[1] for k in keys if "|" in k and not k.startswith("MANUAL|")}
    if not days:
        return {}
    rows = db.scalars(select(m.RequirementException).where(m.RequirementException.day.in_([date.fromisoformat(x) for x in days])))
    return {(x.requirement_code, x.day.isoformat()): {"kind": x.kind, "label": KIND_LABEL[x.kind], "note": x.note} for x in rows}
