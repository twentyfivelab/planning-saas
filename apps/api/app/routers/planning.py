import uuid
from datetime import date, time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from .. import models as m
from ..deps import Ctx, audit, get_or_404, require
from .. import regularize
from ..limits import guard_monthly_cap, month_minutes
from ..optimize import enqueue
from ..period_state import ensure_editable, has_official_version, statuses
from ..services_bridge import assignments_for_validation, build_input
from ..readcache import cached_view
from planning_solver.sundays import sunday_summary
from planning_solver.timecalc import shift_hours, split_allocation
from planning_solver.validator import validate
from .crud import serialize

router = APIRouter(tags=["planning"])


class PeriodIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=100)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def _c(self):
        if self.end_date < self.start_date or (self.end_date - self.start_date).days > 92:
            raise ValueError("période invalide (max 93 jours)")
        return self


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field("full", pattern="^(full|partial)$")
    time_limit_s: float = Field(30, gt=0, le=600)
    strict_coverage: bool = False
    weights: dict = {}
    confirm_replace: bool = False  # un planning validé ou publié n'est jamais remplacé sans confirmation explicite
    # paramètres d'un planning qui en conserve déjà : « frozen » (par défaut) = ceux du planning ; « current » = paramètres actuels (choix explicite)
    params: Optional[Literal["frozen", "current"]] = None


def scope_brands(ctx: Ctx) -> Optional[set]:
    """Périmètre d'un responsable de marque (ses marques uniquement) ; None = tout le tenant."""
    return set((ctx.user.scope or {}).get("brands") or []) if ctx.user.role == "brand_manager" else None


@router.get("/periods")
def periods(ctx: Ctx = Depends(require("self.read"))):  # mois et statuts seulement : aucune donnée de collaborateur
    rows = list(ctx.db.scalars(select(m.PlanningPeriod).where(m.PlanningPeriod.deleted_at.is_(None)).order_by(m.PlanningPeriod.start_date)))
    st = statuses(ctx.db, rows)
    return [{**serialize(p), **st[p.id]} for p in rows]


@router.post("/periods", status_code=201)
def create_period(body: PeriodIn, ctx: Ctx = Depends(require("planning.edit"))):
    p = m.PlanningPeriod(tenant_id=ctx.tenant_id, **body.model_dump())
    ctx.db.add(p)
    ctx.db.flush()
    audit(ctx, "period.create", "period", p.id)
    return serialize(p)


@router.get("/periods/{pid}/schedule")
@cached_view("schedule")
def schedule(pid: str, ctx: Ctx = Depends(require("planning.brand"))):
    p = get_or_404(ctx, m.PlanningPeriod, pid)
    scope = scope_brands(ctx)
    emp = {e.id: e for e in ctx.db.scalars(select(m.Employee))}
    site_names = {x.code: x.name for x in ctx.db.scalars(select(m.Site))}  # nom actuel ; le code (stable) reste la référence
    shifts = {s.id: s for s in ctx.db.scalars(select(m.Shift).where(m.Shift.period_id == p.id))}
    allocs: dict = {}
    for b in ctx.db.scalars(select(m.BrandAllocation)):
        allocs.setdefault(b.assignment_id, {})[b.brand_code] = b.minutes
    paid = {br.assignment_id for br in ctx.db.scalars(select(m.Break).join(m.Assignment, m.Assignment.id == m.Break.assignment_id)
                                                          .where(m.Assignment.period_id == p.id, m.Break.paid.is_(True)))}
    assigned = set()
    out = []
    for a in ctx.db.scalars(select(m.Assignment).where(m.Assignment.period_id == p.id)):
        s = shifts[a.shift_id]
        assigned.add(s.id)
        if scope is not None and not (scope & set(allocs.get(a.id, {}))):
            continue
        out.append({"assignment_id": str(a.id), "shift_id": str(s.id), "slot_key": s.slot_key,
                    "day": s.day.isoformat(), "site": s.site_code, "site_name": site_names.get(s.site_code, s.site_code), "start": s.start_time.isoformat(),
                    "end": s.end_time.isoformat(), "presence_minutes": s.presence_minutes,
                    "break_minutes": s.break_minutes, "effective_minutes": s.effective_minutes,
                    # heures payées : travail effectif + pause si elle est payée (réglage du site au moment de l'attribution)
                    "break_paid": a.id in paid, "paid_minutes": s.effective_minutes + (s.break_minutes if a.id in paid else 0),
                    "employee_id": str(a.employee_id), "employee": emp[a.employee_id].name, "locked": a.locked,
                    "source": a.source, "allocations": allocs.get(a.id, {})})
    from .animation_exceptions import exceptions_by_slot
    exc = exceptions_by_slot(ctx.db, [s.slot_key for s in shifts.values()])  # exception ponctuelle visible sur le shift du jour
    key = lambda k: (k.split("|", 1)[0].split("#", 1)[0], k.split("|", 1)[1] if "|" in k else "")  # noqa: E731
    for r in out:
        r["exception"] = exc.get(key(r["slot_key"]))
    out.sort(key=lambda r: (r["day"], r["start"], r["slot_key"]))
    uncovered = [{"shift_id": str(s.id), "slot_key": s.slot_key, "day": s.day.isoformat(), "site": s.site_code, "site_name": site_names.get(s.site_code, s.site_code),
                  "start": s.start_time.isoformat(), "end": s.end_time.isoformat(), "exception": exc.get(key(s.slot_key))}
                 for s in shifts.values() if s.id not in assigned]
    if scope is not None:
        uncovered = []  # un shift non couvert n'a pas encore d'imputation : il n'est pas attribuable à une marque du périmètre
    return {"period": serialize(p), "assignments": out, "uncovered": uncovered}


@router.post("/periods/{pid}/runs", status_code=202)
def start_run(pid: str, body: RunIn, ctx: Ctx = Depends(require("planning.optimize")),
              idempotency_key: Optional[str] = Header(None, max_length=100)):
    p = get_or_404(ctx, m.PlanningPeriod, pid)
    ensure_editable(ctx.db, p.id)
    if idempotency_key:
        prev = ctx.db.scalar(select(m.OptimizationRun).where(m.OptimizationRun.idempotency_key == idempotency_key))
        if prev is not None:
            return {"run_id": str(prev.id), "status": prev.status, "idempotent_replay": True}
    if has_official_version(ctx.db, p.id) and not body.confirm_replace:
        raise HTTPException(409, detail={"code": "official_version", "message": f"{p.name} a une version validée ou publiée : elle reste conservée, mais le planning en cours serait remplacé. Confirmez pour continuer, ou utilisez une simulation."})
    cfg = {"time_limit_s": body.time_limit_s, "strict_coverage": body.strict_coverage, "weights": body.weights}
    if body.params:
        cfg["params"] = body.params
    from ..budgets import init_budgets_from_base
    init_budgets_from_base(ctx.db, ctx.tenant_id, p, ctx.user.id)  # première génération d'un brouillon : budgets de base des marques sans budget
    run = m.OptimizationRun(tenant_id=ctx.tenant_id, period_id=p.id, kind=body.kind, config=cfg,
                            idempotency_key=idempotency_key, requested_by=ctx.user.id)
    ctx.db.add(run)
    ctx.db.flush()
    audit(ctx, "optimization.requested", "run", run.id, {"kind": body.kind, "config": cfg})
    rid, tid = str(run.id), str(ctx.tenant_id)
    _after_commit(ctx, lambda: enqueue(tid, rid))
    return {"run_id": rid, "status": "en_attente"}


def _after_commit(ctx: Ctx, fn) -> None:
    from sqlalchemy import event
    event.listen(ctx.db, "after_commit", lambda s: fn(), once=True)


@router.post("/periods/{pid}/reoptimize", status_code=202)
def reoptimize(pid: str, body: RunIn, ctx: Ctx = Depends(require("planning.optimize")),
               idempotency_key: Optional[str] = Header(None, max_length=100)):
    body.kind = "partial"
    return start_run(pid, body, ctx, idempotency_key)


def _run_view(ctx: Ctx, run: m.OptimizationRun) -> dict:
    res = ctx.db.scalar(select(m.OptimizationResult).where(m.OptimizationResult.run_id == run.id))
    return {"id": str(run.id), "period_id": str(run.period_id), "status": run.status, "kind": run.kind,
            "config": run.config, "started_at": run.started_at, "finished_at": run.finished_at,
            "cancel_requested": run.cancel_requested, "simulation": run.simulation, "applied_at": run.applied_at,
            "result_status": res.status if res else None, "mode": res.mode if res else None,
            "duration_s": res.duration_s if res else None, "progress": run.progress,
            # résultat d'enregistrement (planning remplacé ou conservé, et pourquoi) et temps mesurés de chaque étape
            "save": (res.report or {}).get("save") if res else None, "timing": (res.report or {}).get("timing") if res else None,
            # planning valide (règles obligatoires vérifiées) ≠ optimum prouvé : distinction affichée quand la durée maximale est atteinte
            "proof": {"proved": bool((res.report or {}).get("proved_optimal")), "time_limit_s": (run.config or {}).get("time_limit_s"),
                      "levels": [{"level": lv.get("level"), "proved": bool(lv.get("proved_optimal"))} for lv in ((res.report or {}).get("levels") or [])]} if res else None}


@router.get("/runs")
def runs(ctx: Ctx = Depends(require("planning.read"))):
    gone = select(m.PlanningPeriod.id).where(m.PlanningPeriod.deleted_at.is_not(None))
    return [_run_view(ctx, r) for r in ctx.db.scalars(select(m.OptimizationRun).where(m.OptimizationRun.simulation.is_(False), m.OptimizationRun.period_id.not_in(gone)).order_by(
        m.OptimizationRun.created_at.desc()).limit(50))]


@router.get("/runs/{rid}")
def run(rid: str, ctx: Ctx = Depends(require("planning.read"))):
    return _run_view(ctx, get_or_404(ctx, m.OptimizationRun, rid))


@router.post("/runs/{rid}/cancel", status_code=202)
def cancel(rid: str, ctx: Ctx = Depends(require("planning.optimize"))):
    r = get_or_404(ctx, m.OptimizationRun, rid)
    if r.status in ("termine", "annule", "erreur"):
        raise HTTPException(409, "Exécution déjà terminée")
    r.cancel_requested = True
    audit(ctx, "optimization.cancel", "run", r.id)
    return {"status": "annulation_demandee"}


@router.get("/runs/{rid}/diagnostic")
def diagnostic(rid: str, ctx: Ctx = Depends(require("planning.read"))):
    r = get_or_404(ctx, m.OptimizationRun, rid)
    res = ctx.db.scalar(select(m.OptimizationResult).where(m.OptimizationResult.run_id == r.id))
    if res is None:
        raise HTTPException(409, "Résultat indisponible (exécution en cours ?)")
    return {"run_id": str(r.id), "status": res.status, "mode": res.mode, "duration_s": res.duration_s,
            "report": res.report}


def _set_lock(ctx: Ctx, aid: str, locked: bool) -> dict:
    a = get_or_404(ctx, m.Assignment, aid)
    ensure_editable(ctx.db, a.period_id)
    a.locked = locked
    if locked:
        ctx.db.add(m.LockedAssignment(tenant_id=ctx.tenant_id, assignment_id=a.id, locked_by=ctx.user.id))
    else:
        for l in ctx.db.scalars(select(m.LockedAssignment).where(m.LockedAssignment.assignment_id == a.id)):
            ctx.db.delete(l)
    from ..history import assignment_detail
    who = ctx.db.get(m.Employee, a.employee_id)
    audit(ctx, "assignment.lock" if locked else "assignment.unlock", "assignment", a.id, assignment_detail(ctx.db, ctx.db.get(m.Shift, a.shift_id), who, who))
    return {"id": str(a.id), "locked": a.locked}


@router.post("/assignments/{aid}/lock")
def lock(aid: str, ctx: Ctx = Depends(require("planning.edit"))):
    return _set_lock(ctx, aid, True)


@router.post("/assignments/{aid}/unlock")
def unlock(aid: str, ctx: Ctx = Depends(require("planning.edit"))):
    return _set_lock(ctx, aid, False)


class MoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee_id: uuid.UUID
    expected_employee_id: Optional[uuid.UUID] = None  # titulaire affiché à l'écran : refus si un autre utilisateur l'a changé entre-temps
    force: bool = False  # dérogation explicite (rôle d'administration), tracée ; jamais pour une règle non dérogeable
    reason: Optional[str] = Field(None, max_length=300)
    move_same_day: bool = False  # la personne déjà affectée ce jour-là quitte son shift (qui devient non couvert) pour prendre celui-ci


@router.put("/assignments/{aid}")
def reassign(aid: str, body: MoveIn, ctx: Ctx = Depends(require("planning.edit"))):
    """Modification manuelle : enregistrée, et les conflits sont recalculés et renvoyés immédiatement."""
    from ..concurrency import check_holder, lock_assignment
    a = lock_assignment(ctx.db, aid)
    ensure_editable(ctx.db, a.period_id)
    if a.locked:  # le verrou prime toujours, même pour une demande sans effet
        raise HTTPException(409, "Affectation verrouillée : déverrouiller d'abord")
    if a.employee_id == body.employee_id:  # déjà fait (double clic, nouvel envoi après une coupure) : rien n'est refait
        return {"assignment_id": str(a.id), "already": True, "conflicts": _conflicts(ctx, a.period_id)}
    check_holder(a, body.expected_employee_id)
    if ctx.db.get(m.Employee, body.employee_id) is None:
        raise HTTPException(422, "Collaborateur inconnu")
    new = ctx.db.get(m.Employee, body.employee_id)
    sh0 = ctx.db.get(m.Shift, a.shift_id)
    if new.deleted_at is not None:
        raise HTTPException(422, f"{new.name} a été supprimé·e de l'équipe : plus aucun shift ne peut lui être attribué (réintégrez-le d'abord).")
    month = [(sh0.day.year, sh0.day.month)]
    before_minutes = month_minutes(ctx.db, [new.id, a.employee_id], month)
    brands = {r.brand_code for r in ctx.db.scalars(select(m.BrandAllocation).where(m.BrandAllocation.assignment_id == a.id))}
    missing = sorted(b for b in brands if b not in (new.brands or {}))
    if missing:  # une marque non sélectionnée dans la fiche n'est jamais attribuée
        raise HTTPException(422, f"{', '.join(missing)} n'est pas autorisée pour {new.name} (fiche collaborateur).")
    # mêmes contrôles qu'une attribution depuis la journée, AVANT d'enregistrer : règle non dérogeable -> refus ; dérogation -> confirmation
    # explicite (tracée) ; personne déjà affectée ce jour-là -> « Déplacer » (son shift devient non couvert) ou annuler
    from .manual_shifts import _issues, override_refusal
    p = ctx.db.get(m.PlanningPeriod, a.period_id)
    issues = _issues(ctx, p, new, sh0, a)
    moving = [i for i in issues if i["level"] == "move"]
    if moving and not body.move_same_day:
        raise HTTPException(409, detail={"code": "needs_move", "issues": issues, "can_override": False, "move": moving[0].get("move"),
                                         "message": f"{new.name} est déjà affecté·e ce jour-là : déplacez son affectation (son shift actuel deviendra non couvert) ou annulez."})
    olds = []
    if moving:
        olds = list(ctx.db.execute(select(m.Assignment, m.Shift).join(m.Shift, m.Shift.id == m.Assignment.shift_id)
                                   .where(m.Assignment.employee_id == new.id, m.Shift.day == sh0.day, m.Shift.id != sh0.id).with_for_update(of=m.Assignment)).all())
        if any(oa.locked for oa, _osh in olds):
            raise HTTPException(409, detail={"code": "blocked", "issues": [], "can_override": False,
                                             "message": f"L'affectation actuelle de {new.name} ce jour-là est verrouillée : déverrouillez-la d'abord."})
        issues = _issues(ctx, p, new, sh0, a, released=tuple(osh.id for _oa, osh in olds))
    if any(i["level"] == "blocking" for i in issues):
        raise HTTPException(409, detail={"code": "blocked", "issues": issues, "can_override": False,
                                         "message": "Cette affectation est impossible : une règle non dérogeable est en cause."})
    refusal = override_refusal(ctx, (new.id, a.employee_id))
    if issues and not body.force:
        raise HTTPException(409, detail={"code": "needs_confirmation", "issues": issues, "can_override": refusal is None, "refusal": refusal,
                                         "message": "Des contraintes ne sont pas respectées. Confirmez pour déroger, ou annulez."})
    if issues and refusal is not None:
        raise HTTPException(403, detail={"code": "forbidden", "issues": issues, "can_override": False, "message": refusal})
    from .manual_shifts import require_motive
    require_motive(issues, body.force, body.reason)
    vacated = []
    from ..history import assignment_detail, shift_context
    for oa, osh in olds:
        audit(ctx, "assignment.manual_remove", "assignment", oa.id, {**shift_context(ctx.db, osh), "from": {"id": str(new.id), "name": new.name}, "to": None,
                                                                    "reason": "déplacé·e sur un autre shift du même jour", "vacated": True})
        vacated.append({"shift_id": str(osh.id), "day": osh.day.isoformat(), "site": osh.site_code, "start": osh.start_time.isoformat()[:5], "end": osh.end_time.isoformat()[:5]})
        ctx.db.delete(oa)
    ctx.db.flush()
    old = ctx.db.get(m.Employee, a.employee_id)
    a.employee_id, a.source = body.employee_id, "manual"
    ctx.db.flush()
    guard_monthly_cap(ctx.db, ctx.tenant_id, before_minutes, [new.id], month)
    regularize.resolve(ctx.db, a.period_id)
    regularize.register_doubles(ctx.db, ctx.tenant_id, a.period_id, new.id, a.id, ctx.user.id)  # double affectation : rappel
    extra = {"forced": bool(issues), "reason": body.reason, "issues": [i["message"] for i in issues]} if issues else {}
    audit(ctx, "assignment.reassign", "assignment", a.id, assignment_detail(ctx.db, ctx.db.get(m.Shift, a.shift_id), old, new, **extra))
    return {"id": str(a.id), "conflicts": _conflicts(ctx, a.period_id), "vacated": vacated, "forced": bool(issues)}


def _allowed_schedules(ctx: Ctx, sh: m.Shift) -> list:
    """Horaires autorisés pour la boutique et les marques d'un shift (modèles de shifts à portée). Vide = non restreint."""
    brands = {r.brand_code for r in ctx.db.scalars(
        select(m.BrandAllocation).join(m.Assignment, m.Assignment.id == m.BrandAllocation.assignment_id)
        .where(m.Assignment.shift_id == sh.id))}
    rows = list(ctx.db.scalars(select(m.Brand).where(m.Brand.code.in_(brands)))) if brands else []
    groups = {b.group_code for b in rows if b.group_code}
    cats = {b.category for b in rows if b.category}
    keys = {sh.site_code} | brands | groups | {f"{b}@{sh.site_code}" for b in brands}
    out = []
    for t in ctx.db.scalars(select(m.ShiftTemplate).where(m.ShiftTemplate.scope_code.in_(keys | cats)).order_by(m.ShiftTemplate.start_time)):
        if (t.scope_type == "category") != (t.scope_code in cats and t.scope_code not in keys):
            continue  # une catégorie ne vaut que pour un modèle de portée « catégorie » (et réciproquement)
        out.append({"template": t.code, "start": t.start_time.isoformat(), "end": t.end_time.isoformat(),
                    "break_minutes": t.break_minutes, "scope": t.scope_code})
    seen, uniq = set(), []
    for o in out:
        if (o["start"], o["end"]) not in seen:
            seen.add((o["start"], o["end"]))
            uniq.append(o)
    return uniq


@router.get("/shifts/{sid}/allowed-times")
def allowed_times(sid: str, ctx: Ctx = Depends(require("planning.read"))):
    sh = get_or_404(ctx, m.Shift, sid)
    return {"site": sh.site_code, "allowed": _allowed_schedules(ctx, sh),
            "can_override": ctx.user.role in ("owner", "admin")}


@router.get("/periods/{pid}/sunday-summary")
@cached_view("sunday")
def sunday(pid: str, ctx: Ctx = Depends(require("planning.read"))):
    """Compteur des dimanches calculé sur les vrais shifts et les vrais quotas (jamais une valeur statique)."""
    p = get_or_404(ctx, m.PlanningPeriod, pid)
    inp = build_input(ctx.db, p)
    return sunday_summary(inp, assignments_for_validation(ctx.db, inp, p))


class ShiftPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_time: time
    end_time: time
    break_minutes: int = Field(60, ge=0, le=480)
    # horaires affichés à l'écran : refus si un autre utilisateur les a modifiés entre-temps (jamais d'écrasement silencieux)
    expected_start: Optional[time] = None
    expected_end: Optional[time] = None
    expected_break: Optional[int] = Field(None, ge=0, le=480)
    force: bool = False  # confirmation explicite après avoir vu les alertes (dérogation : motif obligatoire)
    reason: Optional[str] = Field(None, max_length=300)


@router.patch("/shifts/{sid}")
def edit_shift(sid: str, body: ShiftPatch, ctx: Ctx = Depends(require("planning.edit"))):
    """Modification d'horaire : durées recalculées côté serveur, imputations proportionnelles, conflits renvoyés."""
    from ..concurrency import check_times, lock_shift
    sh = lock_shift(ctx.db, sid)
    ensure_editable(ctx.db, sh.period_id)
    if (sh.start_time, sh.end_time, sh.break_minutes) == (body.start_time, body.end_time, body.break_minutes):  # déjà enregistré : rien n'est refait
        return {"shift_id": str(sh.id), "already": True, "conflicts": _conflicts(ctx, sh.period_id)}
    check_times(sh, body.expected_start, body.expected_end, body.expected_break)
    try:
        shift_hours(sh.day, body.start_time, body.end_time, body.break_minutes)
    except ValueError as e:
        raise HTTPException(422, str(e))
    allowed = _allowed_schedules(ctx, sh)
    off_grid = bool(allowed) and not any(a["start"] == body.start_time.isoformat() and a["end"] == body.end_time.isoformat() for a in allowed)
    if off_grid and ctx.user.role not in ("owner", "admin"):
        ok = ", ".join(f"{a['start'][:5]}–{a['end'][:5]}" for a in allowed)
        raise HTTPException(422, f"Horaire non autorisé pour {sh.site_code}. Horaires autorisés : {ok}. Seul un administrateur peut déroger.")
    ass = list(ctx.db.scalars(select(m.Assignment).where(m.Assignment.shift_id == sh.id)))
    if any(a.locked for a in ass):
        raise HTTPException(409, "Affectation verrouillée : déverrouiller d'abord")
    # mêmes contrôles qu'une affectation manuelle, AVANT l'enregistrement, sur le shift tel qu'il deviendrait (repos, jours consécutifs,
    # plafonds, disponibilités…) : règle non dérogeable -> refus ; dérogation -> confirmation explicite et motivée ; rien n'est modifié sinon
    import dataclasses
    from .manual_shifts import Pre, _decide, _issue, _issues
    p0 = ctx.db.get(m.PlanningPeriod, sh.period_id)
    pre = Pre(ctx, p0)
    base_slot = pre.slots.get(sh.slot_key)
    issues: list = []
    if off_grid:
        ok = ", ".join(f"{a['start'][:5]}–{a['end'][:5]}" for a in allowed)
        issues.append(_issue("SCHEDULE_NOT_ALLOWED", "override", f"{body.start_time:%H:%M}–{body.end_time:%H:%M} n'est pas un horaire autorisé pour {sh.site_code}.",
                             rule="Horaires autorisés", limit=ok, reached=f"{body.start_time:%H:%M}–{body.end_time:%H:%M}",
                             consequence="Horaire hors grille, tracé comme dérogation."))
    if base_slot is not None:
        new_slot = dataclasses.replace(base_slot, start=body.start_time, end=body.end_time, break_minutes=body.break_minutes, adhoc=True)
        for a in ass:
            e = ctx.db.get(m.Employee, a.employee_id)
            for i in _issues(ctx, p0, e, sh, None, pre, slot=new_slot, released=(sh.id,)):
                if not (i["code"] == "SAME_DAY" and i["move"]["shift_id"] == str(sh.id)):
                    issues.append(i)
    if issues:
        _decide(ctx, issues, tuple(a.employee_id for a in ass), body.force, "Ce changement d'horaire est", body.reason)
        if off_grid:
            audit(ctx, "shift.schedule_override", "shift", sh.id, {"start": str(body.start_time), "end": str(body.end_time), "reason": body.reason})
    from ..history import shift_context
    before_ctx = {**shift_context(ctx.db, sh), "break_minutes": sh.break_minutes}  # valeurs AVANT la modification (historique)
    month = [(sh.day.year, sh.day.month)]
    before_minutes = month_minutes(ctx.db, [a.employee_id for a in ass], month)
    h = set_shift_times(ctx.db, sh, body.start_time, body.end_time, body.break_minutes)
    guard_monthly_cap(ctx.db, ctx.tenant_id, before_minutes, [a.employee_id for a in ass], month)
    who = [ctx.db.get(m.Employee, a.employee_id) for a in ass]
    audit(ctx, "shift.edit", "shift", sh.id, {**before_ctx, "start": str(body.start_time), "end": str(body.end_time),
                                               "before": {"start": before_ctx["start"], "end": before_ctx["end"], "break_minutes": before_ctx["break_minutes"]},
                                               "after": {"start": body.start_time.isoformat(), "end": body.end_time.isoformat(), "break_minutes": body.break_minutes},
                                               "employees": [{"id": str(e.id), "name": e.name} for e in who if e], "employee_ids": [str(e.id) for e in who if e],
                                               "override": off_grid, "forced": bool(issues), "reason": body.reason, "issues": [i["message"] for i in issues]})
    return {"id": str(sh.id), "presence_minutes": h.presence_minutes, "effective_minutes": h.effective_minutes,
            "conflicts": _conflicts(ctx, sh.period_id)}


def set_shift_times(db, sh: m.Shift, start, end, break_minutes: int):
    """Nouveaux horaires d'un shift enregistré : durées recalculées par le calcul unique (`shift_hours`), imputations réparties au prorata
    (somme = travail effectif, jamais doublée), pauses enregistrées mises à jour. Sert à la modification d'horaire et aux exceptions."""
    try:
        h = shift_hours(sh.day, start, end, break_minutes)
    except ValueError as e:
        raise HTTPException(422, str(e))
    old = sh.effective_minutes or 1
    sh.start_time, sh.end_time, sh.break_minutes = start, end, break_minutes
    sh.presence_minutes, sh.effective_minutes = h.presence_minutes, h.effective_minutes
    for a in db.scalars(select(m.Assignment).where(m.Assignment.shift_id == sh.id)):
        a.source = "manual"
        rows = list(db.scalars(select(m.BrandAllocation).where(m.BrandAllocation.assignment_id == a.id)))
        parts = split_allocation(h.effective_minutes, {r.brand_code: r.minutes / old for r in rows}) if rows else {}
        for r in rows:
            r.minutes = parts[r.brand_code]
        for b in db.scalars(select(m.Break).where(m.Break.assignment_id == a.id)):
            b.minutes = break_minutes
    db.flush()
    return h


def _conflicts(ctx: Ctx, period_id) -> list:
    """Conflits du planning. Calculés une fois par révision et partagés (readcache) : la réponse d'une modification les calcule sur
    l'état qu'elle vient d'écrire — même empreinte que celle visible après validation (horodatage de transaction) —, si bien que les
    écrans des autres managers, qui relisent les conflits juste après, ne refont pas ce calcul. Une transaction annulée laisse une clé
    qui ne correspond plus à aucun état : jamais servie."""
    from ..readcache import cached

    def compute():
        p = ctx.db.get(m.PlanningPeriod, period_id)
        inp = build_input(ctx.db, p)
        return validate(inp, assignments_for_validation(ctx.db, inp, p))
    return cached(ctx, f"_conflicts:{period_id}", compute)


@router.get("/periods/{pid}/break-coverage")
def break_coverage(pid: str, ctx: Ctx = Depends(require("planning.read"))):
    """Pauses sans relève possible sur les sites à présence continue (signalement de couverture, jamais un blocage)."""
    from planning_solver.breaks import break_relief_gaps
    p = get_or_404(ctx, m.PlanningPeriod, pid)
    sites = {s.code for s in ctx.db.scalars(select(m.Site).where(m.Site.continuous_presence.is_(True)))}
    if not sites:
        return {"sites": [], "items": []}
    inp = build_input(ctx.db, p)
    return {"sites": sorted(sites), "items": break_relief_gaps(inp, assignments_for_validation(ctx.db, inp, p), sites)}


@router.get("/periods/{pid}/conflicts")
@cached_view("conflicts")
def conflicts(pid: str, ctx: Ctx = Depends(require("planning.read"))):
    p = get_or_404(ctx, m.PlanningPeriod, pid)
    return {"hard_violations": _conflicts(ctx, p.id)}
