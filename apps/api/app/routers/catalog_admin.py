"""Gestion des sites et des marques (onglet « Sites et marques ») : suppression protégée, associations marque ↔ site, durée type des shifts.

- Suppression d'un site ou d'une marque : aperçu des conséquences d'abord. Avec un historique (shifts, heures, missions, archives ou
  versions qui le mentionnent), la suppression définitive est refusée et l'archivage proposé : l'historique n'est jamais détruit.
  Sans historique, la configuration liée (animations, exceptions, budgets, associations, réglages du mois) est supprimée avec lui.
- Association marque ↔ site : la retirer ne supprime que l'association ; les animations encore en vigueur sur ce site sont arrêtées À PARTIR
  d'un mois, après confirmation (les mois précédents et leurs shifts restent intacts).
- Durée type d'une marque (travail + pause = présence) : proposée pour les nouvelles animations ; l'appliquer aux animations existantes est
  un choix explicite, à partir d'un mois (versions d'animation : les mois précédents et les plannings existants ne sont pas réécrits)."""
from datetime import date, datetime, time, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text

from planning_solver.timecalc import shift_hours

from .. import models as m
from ..deps import Ctx, audit, require
from .catalog import _in_month, _template, _version
from .months import parse_month

router = APIRouter(tags=["sites et marques"])


def _month_end(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _site(ctx: Ctx, code: str) -> m.Site:
    s = ctx.db.scalar(select(m.Site).where(m.Site.code == code))
    if s is None:
        raise HTTPException(404, "Site inconnu")
    return s


def _brand(ctx: Ctx, code: str) -> m.Brand:
    b = ctx.db.scalar(select(m.Brand).where(m.Brand.code == code))
    if b is None:
        raise HTTPException(404, "Marque inconnue")
    return b


def _mentions(ctx: Ctx, code: str) -> dict:
    """Archives de plannings supprimés et versions enregistrées qui citent ce code (recherche prudente : en cas de doute, protégé)."""
    like = f"%{code}%"
    arch = ctx.db.scalar(select(func.count()).select_from(m.PlanningPeriod).where(m.PlanningPeriod.deletion_archive.is_not(None),
                                                                                   text("deletion_archive::text LIKE :l"))
                         .params(l=like)) or 0
    vers = ctx.db.scalar(select(func.count()).select_from(m.ScheduleVersion).where(text("snapshot::text LIKE :l")).params(l=like)) or 0
    return {"archives": arch, "versions": vers}


# ------------------------------------------------------------------------------------------------------------------ suppression d'un site
def _site_usage(ctx: Ctx, code: str) -> dict:
    q = lambda stmt: ctx.db.scalar(stmt) or 0  # noqa: E731
    reqs = list(ctx.db.scalars(select(m.StaffingRequirement).where(m.StaffingRequirement.site_code == code)))
    out = {
        "shifts": q(select(func.count()).select_from(m.Shift).where(m.Shift.site_code == code)),
        "time_entries": q(select(func.count()).select_from(m.TimeEntry).where(m.TimeEntry.site_code == code)),
        "missions": q(select(func.count()).select_from(m.Mission).where(text("missions.site_codes ? :c")).params(c=code)),
        **_mentions(ctx, code),
        "animations": len(reqs),
        "exceptions": q(select(func.count()).select_from(m.RequirementException)
                        .where(m.RequirementException.requirement_code.in_([r.code for r in reqs] or [""]))),
        "budgets": q(select(func.count()).select_from(m.MonthlyBudget).where(m.MonthlyBudget.site_code == code)),
        "brands": q(select(func.count()).select_from(m.BrandSite).where(m.BrandSite.site_code == code)),
    }
    out["has_history"] = any(out[k] for k in ("shifts", "time_entries", "missions", "archives", "versions"))
    return out


@router.get("/catalog/sites/{code}/deletion-preview")
def site_deletion_preview(code: str, ctx: Ctx = Depends(require("referential.read"))):
    s = _site(ctx, code)
    return {"code": s.code, "name": s.name, "archived": s.archived_from is not None, **_site_usage(ctx, code)}


@router.delete("/catalog/sites/{code}")
def delete_site(code: str, ctx: Ctx = Depends(require("referential.write"))):
    """Suppression définitive d'un site SANS historique. Avec un historique : refus expliqué (archivez-le : les mois passés restent intacts)."""
    s = _site(ctx, code)
    u = _site_usage(ctx, code)
    if u["has_history"]:
        raise HTTPException(409, detail={"code": "has_history", **u, "message": f"{s.name} a un historique (shifts, heures ou archives) : il ne peut "
                                         "pas être supprimé définitivement. Archivez-le : il ne sera plus proposé, l'historique reste intact."})
    reqs = list(ctx.db.scalars(select(m.StaffingRequirement).where(m.StaffingRequirement.site_code == code)))
    codes = {r.code for r in reqs}
    tids = {r.template_id for r in reqs}
    for x in ctx.db.scalars(select(m.RequirementException).where(m.RequirementException.requirement_code.in_(codes or {""}))):
        ctx.db.delete(x)
    for r in reqs:
        ctx.db.delete(r)
    for model, cond in ((m.MonthlyBudget, m.MonthlyBudget.site_code == code), (m.BrandSite, m.BrandSite.site_code == code),
                        (m.PeriodSite, m.PeriodSite.site_code == code), (m.SiteTravel, (m.SiteTravel.from_site == code) | (m.SiteTravel.to_site == code))):
        for x in ctx.db.scalars(select(model).where(cond)):
            ctx.db.delete(x)
    for b in ctx.db.scalars(select(m.Brand)):
        if code in (b.base_site_budgets or {}):
            b.base_site_budgets = {k: v for k, v in b.base_site_budgets.items() if k != code}
    ctx.db.flush()
    for t in ctx.db.scalars(select(m.ShiftTemplate).where((m.ShiftTemplate.scope_code == code) | m.ShiftTemplate.id.in_(tids or {None}))):
        if ctx.db.scalar(select(m.StaffingRequirement.id).where(m.StaffingRequirement.template_id == t.id).limit(1)) is None:
            ctx.db.delete(t)
    ctx.db.delete(s)
    ctx.db.flush()
    audit(ctx, "catalog.site_delete", "site", s.id, {"code": code, "name": s.name, **{k: v for k, v in u.items() if k != "has_history"}})
    return {"deleted": code, "message": f"Site « {s.name} » supprimé, avec {u['animations']} animation(s) et sa configuration."}


# ------------------------------------------------------------------------------------------------------------------ suppression d'une marque
def _brand_usage(ctx: Ctx, code: str) -> dict:
    q = lambda stmt: ctx.db.scalar(stmt) or 0  # noqa: E731
    reqs = list(ctx.db.scalars(select(m.StaffingRequirement).where(text("staffing_requirements.allocations ? :c")).params(c=code)))
    out = {
        "allocations": q(select(func.count()).select_from(m.BrandAllocation).where(m.BrandAllocation.brand_code == code)),
        "time_entries": q(select(func.count()).select_from(m.TimeEntry).where(text("time_entries.allocations ? :c")).params(c=code)),
        "missions": q(select(func.count()).select_from(m.Mission).where(m.Mission.brand_code == code)),
        "integrations": q(select(func.count()).select_from(m.PeriodIntegration).where(m.PeriodIntegration.brand_code == code)),
        "shared_animations": sum(1 for r in reqs if len(r.allocations or {}) > 1),
        **_mentions(ctx, code),
        "animations": len(reqs),
        "budgets": q(select(func.count()).select_from(m.MonthlyBudget).where(m.MonthlyBudget.brand_code == code)),
        "sites": q(select(func.count()).select_from(m.BrandSite).where(m.BrandSite.brand_code == code)),
        "employees": q(select(func.count()).select_from(m.Employee).where(text("employees.brands ? :c")).params(c=code)),
    }
    out["has_history"] = any(out[k] for k in ("allocations", "time_entries", "missions", "integrations", "shared_animations", "archives", "versions"))
    return out


@router.get("/catalog/brands/{code}/deletion-preview")
def brand_deletion_preview(code: str, ctx: Ctx = Depends(require("referential.read"))):
    b = _brand(ctx, code)
    return {"code": b.code, "name": b.name, "archived": b.archived_from is not None, **_brand_usage(ctx, code)}


@router.delete("/catalog/brands/{code}")
def delete_brand(code: str, ctx: Ctx = Depends(require("referential.write"))):
    """Suppression définitive d'une marque SANS historique (jamais imputée à un shift, ni mission, ni archive). Sinon : archivage proposé."""
    b = _brand(ctx, code)
    u = _brand_usage(ctx, code)
    if u["has_history"]:
        raise HTTPException(409, detail={"code": "has_history", **u, "message": f"{b.name} a un historique (heures imputées, missions ou archives) : "
                                         "elle ne peut pas être supprimée définitivement. Archivez-la : elle ne sera plus proposée, l'historique reste intact."})
    reqs = list(ctx.db.scalars(select(m.StaffingRequirement).where(text("staffing_requirements.allocations ? :c")).params(c=code)))
    for x in ctx.db.scalars(select(m.RequirementException).where(m.RequirementException.requirement_code.in_({r.code for r in reqs} or {""}))):
        ctx.db.delete(x)
    tids = {r.template_id for r in reqs}
    for r in reqs:
        ctx.db.delete(r)
    for model, cond in ((m.MonthlyBudget, m.MonthlyBudget.brand_code == code), (m.BrandSite, m.BrandSite.brand_code == code),
                        (m.PeriodBrand, m.PeriodBrand.brand_code == code)):
        for x in ctx.db.scalars(select(model).where(cond)):
            ctx.db.delete(x)
    for e in ctx.db.scalars(select(m.Employee).where(text("employees.brands ? :c")).params(c=code)):
        e.brands = {k: v for k, v in (e.brands or {}).items() if k != code}  # autorisation retirée (la marque n'existe plus)
    for other in ctx.db.scalars(select(m.Brand).where(m.Brand.code != code)):
        if any(x.get("partner") == code for x in (other.cobranding or [])):
            other.cobranding = [x for x in other.cobranding if x.get("partner") != code]
    for usr in ctx.db.scalars(select(m.User)):
        if code in ((usr.scope or {}).get("brands") or []):
            usr.scope = {**usr.scope, "brands": [x for x in usr.scope["brands"] if x != code]}
    ctx.db.flush()
    for t in ctx.db.scalars(select(m.ShiftTemplate).where((m.ShiftTemplate.scope_code == code) | (m.ShiftTemplate.scope_code.like(f"{code}@%"))
                                                          | m.ShiftTemplate.id.in_(tids or {None}))):
        if ctx.db.scalar(select(m.StaffingRequirement.id).where(m.StaffingRequirement.template_id == t.id).limit(1)) is None:
            ctx.db.delete(t)
    ctx.db.delete(b)
    ctx.db.flush()
    audit(ctx, "catalog.brand_delete", "brand", b.id, {"code": code, "name": b.name, **{k: v for k, v in u.items() if k != "has_history"}})
    return {"deleted": code, "message": f"Marque « {b.name} » supprimée, avec {u['animations']} animation(s) et sa configuration."}


# ------------------------------------------------------------------------------------------------------------------ associations marque ↔ site
def _associated(ctx: Ctx, code: str) -> List[str]:
    return sorted(ctx.db.scalars(select(m.BrandSite.site_code).where(m.BrandSite.brand_code == code)))


def ensure_association(ctx: Ctx, brand: str, site: str) -> bool:
    """Association créée si absente (création d'une animation) ; jamais en double (contrainte d'unicité en base)."""
    if ctx.db.scalar(select(m.BrandSite.id).where(m.BrandSite.brand_code == brand, m.BrandSite.site_code == site)) is not None:
        return False
    ctx.db.add(m.BrandSite(tenant_id=ctx.tenant_id, brand_code=brand, site_code=site))
    ctx.db.flush()
    return True


def _running(ctx: Ctx, brand: str, site: str, first: date) -> List[m.StaffingRequirement]:
    """Animations de la marque sur ce site encore en vigueur à partir du mois `first`."""
    return [r for r in ctx.db.scalars(select(m.StaffingRequirement).where(m.StaffingRequirement.site_code == site,
                                                                          text("staffing_requirements.allocations ? :c")).params(c=brand))
            if r.valid_to is None or r.valid_to >= first]


@router.get("/catalog/brands/{code}/sites")
def brand_sites(code: str, month: Optional[str] = None, ctx: Ctx = Depends(require("referential.read"))):
    b = _brand(ctx, code)
    first = parse_month(month) if month else date.today().replace(day=1)
    sites = {s.code: s for s in ctx.db.scalars(select(m.Site))}
    mine = _associated(ctx, code)
    rows = []
    for sc in mine:
        s = sites.get(sc)
        anim = [r for r in ctx.db.scalars(select(m.StaffingRequirement).where(m.StaffingRequirement.site_code == sc,
                                                                              text("staffing_requirements.allocations ? :c")).params(c=code)) if _in_month(r, first)]
        rows.append({"site": sc, "name": s.name if s else sc, "archived": bool(s and s.archived_from and s.archived_from <= first), "animations": len(anim)})
    others = [{"site": s.code, "name": s.name} for s in sorted(sites.values(), key=lambda x: x.name)
              if s.code not in mine and not (s.archived_from and s.archived_from <= first)]
    return {"brand": b.code, "name": b.name, "sites": rows, "others": others}


class SitesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_codes: List[str] = Field(min_length=1, max_length=100)


@router.post("/catalog/brands/{code}/sites")
def add_brand_sites(code: str, body: SitesIn, ctx: Ctx = Depends(require("referential.write"))):
    """Associe un ou plusieurs sites existants. Un site déjà associé est refusé (jamais d'association en double)."""
    b = _brand(ctx, code)
    if len(set(body.site_codes)) != len(body.site_codes):
        raise HTTPException(422, "Un même site est sélectionné deux fois.")
    known = {s.code: s for s in ctx.db.scalars(select(m.Site).where(m.Site.code.in_(body.site_codes)))}
    missing = [c for c in body.site_codes if c not in known]
    if missing:
        raise HTTPException(422, f"Site(s) inconnu(s) : {', '.join(missing)}")
    already = [known[c].name for c in body.site_codes if c in _associated(ctx, code)]
    if already:
        raise HTTPException(409, f"Déjà associé(s) à {b.name} : {', '.join(already)}.")
    for c in body.site_codes:
        ensure_association(ctx, code, c)
    audit(ctx, "catalog.brand_sites_add", "brand", b.id, {"code": code, "sites": body.site_codes})
    names = ", ".join(known[c].name for c in body.site_codes)
    return {"added": body.site_codes, "message": f"{names} associé(s) à {b.name}."}


@router.delete("/catalog/brands/{code}/sites/{site}")
def remove_brand_site(code: str, site: str, from_month: Optional[str] = None, confirm: bool = False, ctx: Ctx = Depends(require("referential.write"))):
    """Retire l'association (le site n'est pas supprimé). Si des animations de la marque y sont encore en vigueur, les conséquences sont
    affichées d'abord ; après confirmation, elles s'arrêtent À PARTIR du mois choisi (mois précédents et shifts enregistrés conservés)."""
    b, s = _brand(ctx, code), _site(ctx, site)
    row = ctx.db.scalar(select(m.BrandSite).where(m.BrandSite.brand_code == code, m.BrandSite.site_code == site))
    if row is None:
        raise HTTPException(404, f"{s.name} n'est pas associé à {b.name}.")
    first = parse_month(from_month) if from_month else date.today().replace(day=1)
    running = _running(ctx, code, site, first)
    if running and not confirm:
        t = {x.id: x for x in ctx.db.scalars(select(m.ShiftTemplate).where(m.ShiftTemplate.id.in_({r.template_id for r in running})))}
        raise HTTPException(409, detail={"code": "needs_confirmation", "from_month": first.isoformat()[:7],
                                         "animations": [{"start": t[r.template_id].start_time.isoformat()[:5], "end": t[r.template_id].end_time.isoformat()[:5],
                                                         "headcount": r.headcount or 1} for r in running],
                                         "message": f"{len(running)} animation(s) de {b.name} à {s.name} seront arrêtées à partir de ce mois. "
                                                    "Les mois précédents et leurs shifts restent intacts."})
    ended = 0
    for r in running:
        if r.valid_from is not None and r.valid_from >= first:
            for x in ctx.db.scalars(select(m.RequirementException).where(m.RequirementException.requirement_code == r.code,
                                                                         m.RequirementException.day >= first)):
                ctx.db.delete(x)
            ctx.db.delete(r)
        else:
            r.valid_to = first - timedelta(days=1)
        ended += 1
    ctx.db.delete(row)
    ctx.db.flush()
    audit(ctx, "catalog.brand_sites_remove", "brand", b.id, {"code": code, "site": site, "from": first.isoformat(), "animations_ended": ended})
    return {"removed": site, "animations_ended": ended,
            "message": f"{s.name} retiré de {b.name}" + (f" ; {ended} animation(s) arrêtée(s) à partir de ce mois." if ended else ".")}


# ------------------------------------------------------------------------------------------------------------------ durée type d'une marque
def _add(t0: time, minutes: int) -> time:
    return (datetime.combine(date(2026, 1, 5), t0) + timedelta(minutes=minutes)).time()


def _differing(ctx: Ctx, b: m.Brand, first: date) -> list:
    out = []
    for r in ctx.db.scalars(select(m.StaffingRequirement).where(text("staffing_requirements.allocations ? :c")).params(c=b.code)):
        if r.mission_id is not None or not _in_month(r, first) or (r.valid_to is not None and r.valid_to < first):
            continue
        t = ctx.db.get(m.ShiftTemplate, r.template_id)
        h = shift_hours(first, t.start_time, t.end_time, t.break_minutes)
        if (h.effective_minutes, t.break_minutes) != (b.work_minutes, b.shift_break_minutes):
            out.append((r, t, h))
    return out


@router.get("/catalog/brands/{code}/duration-impact")
def duration_impact(code: str, month: str, ctx: Ctx = Depends(require("referential.read"))):
    """Animations de la marque dont la durée diffère de sa durée type (rien n'est modifié)."""
    b = _brand(ctx, code)
    first = parse_month(month)
    sites = {s.code: s.name for s in ctx.db.scalars(select(m.Site))}
    rows = [{"id": str(r.id), "site": sites.get(r.site_code, r.site_code), "start": t.start_time.isoformat()[:5], "end": t.end_time.isoformat()[:5],
             "break_minutes": t.break_minutes, "work_minutes": h.effective_minutes,
             "new_end": _add(t.start_time, b.work_minutes + b.shift_break_minutes).isoformat()[:5]} for r, t, h in _differing(ctx, b, first)]
    return {"work_minutes": b.work_minutes, "break_minutes": b.shift_break_minutes, "presence_minutes": b.work_minutes + b.shift_break_minutes, "animations": rows}


class ApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_month: str


@router.post("/catalog/brands/{code}/apply-duration")
def apply_duration(code: str, body: ApplyIn, ctx: Ctx = Depends(require("referential.write"))):
    """Applique EXPLICITEMENT la durée type aux animations de la marque à partir d'un mois : même début, fin = début + travail + pause.
    Nouvelle version d'animation : les mois précédents, leurs shifts et les plannings déjà enregistrés ne sont pas réécrits."""
    b = _brand(ctx, code)
    first = parse_month(body.from_month)
    changed = []
    for r, t, _h in _differing(ctx, b, first):
        v = _version(ctx, r, first)
        end = _add(t.start_time, b.work_minutes + b.shift_break_minutes)
        try:
            v.template_id = _template(ctx, v.site_code, code, t.start_time, end, b.shift_break_minutes).id
        except ValueError as e:
            raise HTTPException(422, str(e))
        changed.append({"site": v.site_code, "before": f"{t.start_time:%H:%M}–{t.end_time:%H:%M} (pause {t.break_minutes} min)",
                        "after": f"{t.start_time:%H:%M}–{end:%H:%M} (pause {b.shift_break_minutes} min)"})
    ctx.db.flush()
    audit(ctx, "catalog.brand_duration_apply", "brand", b.id, {"code": code, "from": first.isoformat(), "changed": changed})
    return {"changed": len(changed), "message": f"{len(changed)} animation(s) de {b.name} mise(s) à jour à partir de ce mois ; les mois précédents ne changent pas."}
