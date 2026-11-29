"""Interface d'entrée/sortie du moteur. Aucune dépendance à la base de données."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date, datetime, time
from typing import Dict, List, Optional, Set, Tuple

from .timecalc import shift_bounds, shift_hours

# Niveaux d'éligibilité marque -> coût de "renfort" appliqué par le solveur.
PRIORITY = "priority"  # prioritaire : aucun coût
SECONDARY = "secondary"  # secondaire : petit coût
REINFORCE = "reinforce"  # renfort : coût plus élevé, seulement si nécessaire
BRAND_LEVELS = (PRIORITY, SECONDARY, REINFORCE)


@dataclass(frozen=True)
class Slot:
    """Un shift à pourvoir (présence). Les allocations imputent le travail effectif aux budgets."""
    id: str
    day: date
    site: str
    start: time
    end: time
    break_minutes: int
    allocations: Dict[str, int]  # marque -> minutes effectives imputées (somme == effectif)
    tag: str = "day"  # open | day | mid | close
    template_id: str = ""
    required_skills: Tuple[str, ...] = ()
    mandatory: bool = True  # False: shift optionnel piloté par un budget (le solveur choisit les jours)
    day_group: Optional[str] = None  # au plus un slot rempli par groupe
    stagger_group: Optional[str] = None
    priority: int = 3  # 1 (basse) … 5 (critique) : pondère la pénalité de non-couverture (missions prioritaires)
    mission: Optional[str] = None  # code de la mission client à l'origine du besoin (None = animation permanente)
    adhoc: bool = False  # exception ponctuelle validée sur une animation (horaire du jour décidé explicitement : hors grille autorisée admis)

    @property
    def hours(self):
        return shift_hours(self.day, self.start, self.end, self.break_minutes)

    @property
    def effective_minutes(self) -> int:
        return self.hours.effective_minutes

    @property
    def bounds(self) -> Tuple[datetime, datetime]:
        return shift_bounds(self.day, self.start, self.end)

    @property
    def brands(self) -> Tuple[str, ...]:
        return tuple(self.allocations)


@dataclass(frozen=True)
class Contract:
    """Uniquement des valeurs réellement saisies ; None = non renseigné (jamais deviné)."""
    activity_rate: Optional[float] = None
    monthly_min_minutes: Optional[int] = None
    monthly_target_minutes: Optional[int] = None
    monthly_max_minutes: Optional[int] = None
    weekly_max_minutes: Optional[int] = None
    overtime_allowed: bool = False
    hourly_cost_cents: Optional[int] = None  # coût horaire employeur saisi (jamais supposé) : sert aux estimations de coût


RELATION_KINDS = ("avoid_together", "work_together", "mentor")
RELATION_SCOPES = ("site_day", "day", "overlap", "full")  # « horaires opposés » : champ opposite_of (historique)


@dataclass(frozen=True)
class Relation:
    """Relation entre deux collaborateurs, sans aucun nom codé dans le moteur :
    - avoid_together : ne pas travailler le même jour sur le même site ;
    - work_together : travailler en binôme (même jour, même site) ;
    - mentor : quand ce collaborateur travaille, `other` (expérimenté) est présent le même jour sur le même site
      (plusieurs relations « mentor » = au moins un des tuteurs).
    strict = contrainte dure (avoid_together, mentor) ; sinon préférence pénalisée.
    scope — avoid_together : « site_day » même jour sur le même site (défaut) ; « day » même jour, tous sites ; « overlap » horaires
    qui se chevauchent, tous sites. mentor et work_together (même site) : « site_day » présent le même jour (défaut) ; « overlap »
    CHEVAUCHEMENT SIMPLE (au moins un moment en commun) ; « full » COUVERTURE COMPLÈTE : présent pendant toute la plage du shift du
    collaborateur accompagné (seul ou à plusieurs tuteurs qui se relaient). Les pauses ne sont pas déduites de la présence."""
    kind: str
    other: str
    strict: bool = False
    scope: str = "site_day"


@dataclass
class Employee:
    id: str
    name: str
    brands: Dict[str, str]  # marque -> PRIORITY | REINFORCE
    skills: Set[str] = field(default_factory=set)
    contract: Optional[Contract] = None
    available_weekdays: Optional[Set[int]] = None  # None = non déclaré
    unavailable_weekdays: Set[int] = field(default_factory=set)
    unavailable_dates: Set[date] = field(default_factory=set)  # congés / absences
    forbidden_tags: Set[str] = field(default_factory=set)  # contrainte dure
    max_days_per_week: Optional[int] = None  # contrainte dure
    weekly_rest_days_pref: Optional[int] = None
    weekly_rest_days_hard: bool = False
    weight: float = 1.0  # poids d'attribution (préférence souple)
    latest_start: Optional[time] = None
    preferred_times: Set[Tuple[time, time]] = field(default_factory=set)
    preferred_tags: Set[str] = field(default_factory=set)
    preference_strength: int = 1
    opposite_of: Optional[str] = None  # « shifts différents » : jamais sur le même moment de la journée s'ils travaillent le même jour
    opposite_strict: bool = False  # True : règle obligatoire ; False : préférence (pénalisée)
    prior_consecutive_days: int = 0
    excluded: bool = False  # hors de l'effectif du mois : aucun shift (fiche et autres mois inchangés)
    # --- paramètres de la fiche collaborateur ---
    max_days_count: Optional[int] = None  # nombre max de jours travaillés (contrainte dure)
    max_days_period: Optional[str] = None  # "week" | "month" ; None = pas de préférence
    time_pref: Optional[str] = None  # "matin" | "middle" | "soir" ; None = pas de préférence
    time_pref_strict: bool = False  # True : obligatoire (dur) ; False : souple
    sunday_quota: Optional[int] = None  # nombre de dimanches sur la période ; None = pas de préférence
    sunday_mode: str = "max"  # "max" : plafond dur ; "exact" : objectif (plafond dur + manque pénalisé)
    rest_weekdays_hard: Set[int] = field(default_factory=set)  # jours de repos obligatoires (0 = lundi)
    rest_weekdays_soft: Set[int] = field(default_factory=set)  # jours de repos souhaités (préférence)
    allowed_sites: Optional[Set[str]] = None  # sites autorisés (strict) ; None = tous
    preferred_sites: Set[str] = field(default_factory=set)  # sites préférés (souple)
    relations: List[Relation] = field(default_factory=list)
    legal_weekly_max_minutes: Optional[int] = None  # plafond hebdomadaire du régime applicable (référentiel juridique) ; None = règle non activée
    # jours travaillés par mois civil (une journée compte une fois, même avec plusieurs affectations) ; None = pas de préférence
    min_days_month: Optional[int] = None  # limite dure, comme le maximum ; impossible -> calcul bloqué avec la raison
    min_days_week: Optional[int] = None  # limite dure sur les semaines complètes de la période, dans la limite des jours possibles
    max_days_month: Optional[int] = None  # limite dure
    left_on: Optional[date] = None  # retiré de l'équipe (suppression) à partir de cette date : plus aucun shift, l'historique antérieur reste
    # absences partielles : (jour, début, fin) ; seuls les shifts qui chevauchent ce créneau sont impossibles, le reste du jour reste ouvert
    unavailable_windows: Set[Tuple[date, time, time]] = field(default_factory=set)
    # horaires obligatoires (contrainte dure) : chaque shift commence au plus tôt à [0] et se termine au plus tard à [1], le même jour
    work_window: Optional[Tuple[time, time]] = None
    # historique des mois précédents (équité sur plusieurs mois) : {"weekends": jours de week-end travaillés, "sundays": dimanches travaillés}
    history: Dict[str, int] = field(default_factory=dict)

    def blocked(self, d: date) -> bool:
        wd = d.weekday()
        if wd in self.unavailable_weekdays or d in self.unavailable_dates:
            return True
        return self.available_weekdays is not None and wd not in self.available_weekdays


@dataclass
class BrandBudget:
    brand: str
    target_minutes: int
    requirements_defined: bool = True
    strict: bool = True  # strict : plafond dur ; sinon dépassement autorisé mais pénalisé
    site: Optional[str] = None  # volume d'UN site de la marque (ex. Ploom : 720 h à GVA3, 480 h à GVA9) ; None = toute la marque

    @property
    def key(self) -> str:
        return self.brand if self.site is None else f"{self.brand}@{self.site}"

    @property
    def label(self) -> str:
        return self.brand if self.site is None else f"{self.brand} ({self.site})"

    def minutes_of(self, site: str, allocations: Dict[str, int]) -> int:
        """Minutes imputées à CE budget par un shift du site `site` (0 si hors périmètre) : un seul calcul pour moteur, évaluateur, contrôle."""
        if self.brand not in allocations or (self.site is not None and site != self.site):
            return 0
        return allocations[self.brand]


@dataclass(frozen=True)
class OutsideShift:
    """Shift réalisé hors de la période planifiée (période voisine) : sert aux semaines à cheval sur deux mois,
    aux jours consécutifs et au repos à la frontière. Jamais deviné : fourni par les plannings existants."""
    employee_id: str
    day: date
    start: time
    end: time
    minutes: int = 0  # travail effectif (compté dans les plafonds hebdomadaires des semaines à cheval)


DEFAULT_WEIGHTS: Dict[str, int] = {
    "coverage": 1000,  # par heure effective non couverte
    "budget": 800,  # par heure de budget non planifiée (shifts optionnels)
    "secondary": 4,  # par heure sur une marque secondaire
    "reinforce": 12,  # par heure en renfort
    "preference": 10,  # par préférence horaire/tag non respectée (x force)
    "fairness": 3,  # par demi-heure d'écart à la cible commune atteignable (context.realized_targets)
    "overtime": 20,
    "site_change": 6,
    "balance": 4,
    "fatigue": 6,
    "family": 15,
    "stagger": 10,
    "rest_days": 40,
    "stability": 25,
    "time_pref": 20,  # par shift hors préférence horaire souple (x force) : « privilégier »
    "sunday_quota": 500,  # par dimanche manquant d'un objectif exact
    "budget_over": 800,  # par heure au-delà d'un budget non strict
    # priorité individuelle (poids d'allocation) : 0 par défaut — ni ancienneté ni mérite ne créent de priorité automatique ; activable
    # seulement par un choix explicite dans les pondérations (base 1 par heure et par point d'écart)
    "individual": 0,
    "sunday_balance": 6,  # par dimanche du collaborateur le plus chargé (collaborateurs sans quota)
    "alternation": 3,  # par passage matin -> soir (ou soir -> matin) sur deux jours consécutifs
    "days_balance": 3,  # par jour travaillé du collaborateur le plus chargé en jours
    "cost": 1,  # par franc de coût horaire estimé (uniquement si le coût horaire du contrat est renseigné)
    # équité sur plusieurs mois : par shift de week-end (ou de dimanche) et par unité d'excédent du collaborateur sur la moyenne de
    # l'équipe dans les mois précédents ; les week-ends vont d'abord à ceux qui en ont eu le moins
    "history": 5,
}

# Optimisation hiérarchisée : chaque niveau est optimisé puis figé avant le suivant (les contraintes dures, niveau 1, priment toujours).
LEVELS = (
    ("couverture", ("coverage", "budget")),
    ("engagements", ("overtime", "sunday_quota", "budget_over")),
    # décision D7 (20/11/2026) : l'équité des heures passe avant la préférence d'éviter le renfort ; « prioritaire », « secondaire » et
    # « renfort », comme les autres préférences, départagent ensuite des répartitions d'équité égale
    ("equite", ("fairness",)),
    ("optimisation", None),  # tous les autres critères pondérés
)


@dataclass
class SolverConfig:
    rest_hours: int = 11  # référence initiale, à valider juridiquement
    max_consecutive_days: int = 6  # plafond interne initial
    stagger_minutes: int = 60
    weights: Dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    time_limit_s: float = 30.0
    workers: int = 8
    strict_coverage: bool = False  # True: toute couverture obligatoire devient dure (diagnostic de noyau)
    seed: int = 1
    hierarchical: bool = True  # optimisation lexicographique (couverture, puis engagements, puis le reste)
    break_rules: List[Tuple[int, int]] = field(default_factory=list)  # référentiel juridique : (travail effectif au-delà de N min, pause minimale en min)
    # règle interne de l'entreprise (pas une valeur légale) : travail effectif maximal par collaborateur et par mois civil, tous sites et
    # toutes marques cumulés ; None = aucun plafond
    monthly_cap_minutes: Optional[int] = None
    min_days_core: bool = False  # interne : minimums de jours posés en hypothèses pour nommer ceux qui rendent le problème impossible


@dataclass
class SolverInput:
    period_start: date
    period_end: date
    slots: List[Slot]
    employees: List[Employee]
    budgets: List[BrandBudget]
    config: SolverConfig = field(default_factory=SolverConfig)
    locked: Dict[str, str] = field(default_factory=dict)  # slot_id -> employee_id
    previous: Dict[str, str] = field(default_factory=dict)  # affectations existantes (stabilité)
    leaves_provided: bool = False
    hypotheses: List[str] = field(default_factory=list)
    outside_shifts: List[OutsideShift] = field(default_factory=list)
    history_provided: bool = False  # des plannings voisins ont été fournis pour les semaines à cheval
    site_starts: Dict[str, List[time]] = field(default_factory=dict)  # horaires autorisés par boutique (début)
    allowed_times: Dict[str, List[Tuple[time, time]]] = field(default_factory=dict)  # scope (site|marque) -> horaires
    frozen_empty: Set[str] = field(default_factory=set)  # réoptimisation locale : shifts hors périmètre laissés sans titulaire
    # temps de déplacement entre deux sites (minutes, dans les deux sens) : écart minimal entre deux shifts d'un même collaborateur
    travel_minutes: Dict[Tuple[str, str], int] = field(default_factory=dict)

    def travel(self, a: str, b: str) -> int:
        if a == b:
            return 0
        return max(self.travel_minutes.get((a, b), 0), self.travel_minutes.get((b, a), 0))


@dataclass
class Assignment:
    slot_id: str
    employee_id: str
    day: date
    start: time
    end: time
    presence_minutes: int
    break_minutes: int
    effective_minutes: int
    allocations: Dict[str, int]
    locked: bool = False


@dataclass
class Issue:
    code: str
    severity: str  # info | warning | blocking
    message: str
    slots: List[str] = field(default_factory=list)
    constraints: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)
    employee: Optional[str] = None  # collaborateur concerné (identifiant du moteur), si le diagnostic en vise un seul


@dataclass
class SolverResult:
    status: str  # optimal | faisable | partiellement_couvert | infaisable | interrompu
    mode: str  # simulation_exploratoire | validable
    validable: bool
    duration_s: float
    assignments: List[Assignment]
    uncovered_slots: List[str]
    budgets: List[dict]
    objective: Dict[str, int]
    weights: Dict[str, int]
    preferences: Dict[str, dict]
    avoided_violations: Dict[str, int]
    missing_data: List[Issue]
    diagnostics: List[Issue]
    hard_violations: List[str]
    employee_hours: Dict[str, int]
    sunday: Dict[str, object] = field(default_factory=dict)  # compteur et quotas des dimanches
    levels: List[dict] = field(default_factory=list)  # optimisation hiérarchisée : valeur et preuve d'optimalité par niveau
    model: Dict[str, int] = field(default_factory=dict)  # taille du problème : variables de décision, affectations écartées par le préfiltrage
    proved_optimal: bool = False  # True seulement si le solveur a PROUVÉ l'optimalité (tous les niveaux)
    metrics: Dict[str, object] = field(default_factory=dict)  # indicateurs recalculés indépendamment (couverture, équité…)
    # temps mesurés (secondes) : construction du modèle (comptée dans la durée maximale), recherche du solveur (bornée par ce qui reste de
    # la durée maximale), contrôles après la recherche (vérificateur indépendant, coûts, indicateurs : en plus de la durée maximale)
    timing: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# ---- préférence horaire : catégories selon l'heure de début ----
CATEGORIES = ("matin", "middle", "apres_midi", "soir")
CATEGORY_LABEL = {"matin": "Matin", "middle": "Intermédiaire", "apres_midi": "Après-midi", "soir": "Soir"}
LATE_CATEGORIES = ("apres_midi", "soir")  # alternance : passer d'un horaire tardif à un horaire du matin le lendemain (ou l'inverse)
MONTHS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


def month_label(year: int, month: int) -> str:
    return f"{MONTHS_FR[month - 1]} {year}"


def fmt_minutes(m: int) -> str:
    """1 050 -> « 17 h 30 » ; 10 560 -> « 176 h »."""
    h, r = divmod(int(m), 60)
    return f"{h} h {r:02d}" if r else f"{h} h"


def time_category(start: time) -> str:
    """Matin : début avant 9 h (6 h, 7 h, 8 h) ; intermédiaire : 9 h à 11 h 59 (10 h, 11 h) ; après-midi : 12 h à 13 h 59 (12 h, 12 h 30) ;
    soir : à partir de 14 h."""
    h = start.hour + start.minute / 60
    return "matin" if h < 9 else ("middle" if h < 12 else ("apres_midi" if h < 14 else "soir"))


def site_start_times(inp: "SolverInput") -> Dict[str, List[time]]:
    """Horaires réellement disponibles par boutique : paramètres si fournis, sinon début des shifts générés."""
    out: Dict[str, set] = {}
    for site, starts in inp.site_starts.items():
        out.setdefault(site, set()).update(starts)
    for sl in inp.slots:
        if sl.site not in inp.site_starts:
            out.setdefault(sl.site, set()).add(sl.start)
    return {k: sorted(v) for k, v in out.items()}


def slot_category(slot: "Slot", starts_by_site: Dict[str, List[time]]) -> Optional[str]:
    """Catégorie du shift, ou None (neutre) si la boutique n'a qu'un seul horaire : aucune préférence n'a de sens."""
    if len(starts_by_site.get(slot.site, [slot.start])) < 2:
        return None
    return time_category(slot.start)
