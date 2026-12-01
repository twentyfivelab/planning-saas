"""Ajout des marques demandées (01/12/2026), sans doublon, par l'API de l'application (mêmes contrôles et même journal que l'écran).

Idempotent : une marque est reconnue sans tenir compte des majuscules, des accents ni des espaces ; si elle existe, sa configuration est
conservée et seuls la catégorie (si elle n'est pas renseignée) et le groupe demandé sont complétés. Une seconde exécution ne crée rien.
Aucune catégorie n'est devinée : une marque existante hors liste et sans activité connue reste « non classée » (signalée)."""
import unicodedata
from typing import Dict, List, Optional, Tuple

# (entrée, catégorie, groupe demandé ou None)
WANTED: List[Tuple[str, str, Optional[str]]] = [
    ("Camille Bloch", "confiserie", None), ("AGS", "renfort", None), ("C Lynx", "renfort", None),
    ("Estée Lauder", "cosmetiques", "Estée Lauder"), ("Clinique", "cosmetiques", "Estée Lauder"), ("Etter", "alcool", None),
    ("Genève Aéroport", "renfort", None), ("Globe Travel Retail", "office", None), ("Jägermeister", "alcool", None),
    ("Lagardère", "renfort", None), ("Lindt", "confiserie", None), ("Luxottica", "renfort", None), ("Maestrani", "confiserie", None),
    ("Avelines", "confiserie", None), ("Moët Hennessy", "alcool", None), ("Milka", "confiserie", "Mondelez"),
    ("Toblerone", "confiserie", "Mondelez"), ("Cailler", "confiserie", "Nestlé"), ("KitKat", "confiserie", "Nestlé"),
    ("Ricola", "confiserie", None), ("Villars", "confiserie", None), ("Valrhona", "confiserie", None),
    ("Wella", "cosmetiques", "Wella"), ("OPI", "cosmetiques", "Wella"),
]
# marques déjà présentes hors liste : catégorie selon leur activité connue dans l'application (préfixe du nom)
KNOWN_ACTIVITY = {"ploom": "tabac", "valmont": "cosmetiques", "cellcosmet": "cosmetiques", "nuxe": "cosmetiques", "atelier s": "renfort"}


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "")
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).casefold().split())


def _ok(r, what: str):
    if r.status_code >= 400:
        raise RuntimeError(f"{what} : HTTP {r.status_code} {r.text[:300]}")
    return r.json() if r.content else {}


def run(client, prefix: str = "") -> Dict[str, list]:
    """`client` : client HTTP authentifié (httpx ou TestClient) ; `prefix` : préfixe des routes. Renvoie le compte rendu."""
    report: Dict[str, list] = {"added": [], "existing": [], "completed": [], "groups_created": [], "unchanged_conflicts": [], "unclassified": []}
    cat = _ok(client.get(f"{prefix}/catalog"), "lecture du catalogue")
    groups = {norm(g["name"]): g["code"] for g in cat.get("groups", [])}
    groups.update({norm(g["code"]): g["code"] for g in cat.get("groups", [])})
    brands = {}
    for b in cat["brands"]:
        brands[norm(b["name"])] = b
        brands[norm(b["code"])] = b

    def group_code(name: str) -> str:
        if norm(name) not in groups:
            g = _ok(client.post(f"{prefix}/catalog/groups", json={"name": name}), f"création du groupe {name}")
            groups[norm(name)] = g["code"]
            report["groups_created"].append(name)
        return groups[norm(name)]

    for name, category, group in WANTED:
        gcode = group_code(group) if group else None
        b = brands.get(norm(name))
        if b is None:
            body = {"name": name, "category": category, "group_code": gcode or ""}
            created = _ok(client.post(f"{prefix}/catalog/brands", json=body), f"création de {name}")
            brands[norm(name)] = {**created, "category": category, "group_code": gcode}
            report["added"].append(f"{name} ({category}{', groupe ' + group if group else ''})")
            continue
        report["existing"].append(b["name"])
        patch: dict = {}
        if not b.get("category"):
            patch["category"] = category
        elif b["category"] != category:
            report["unchanged_conflicts"].append(f"{b['name']} : catégorie existante « {b['category']} » conservée (demandée : {category})")
        if gcode and b.get("group_code") != gcode:
            patch["group_code"] = gcode
        if patch:
            _ok(client.patch(f"{prefix}/catalog/brands/{b['code']}", json=patch), f"mise à jour de {b['name']}")
            b.update(patch)
            report["completed"].append(f"{b['name']} : " + ", ".join(f"{k} → {v}" for k, v in patch.items()))
    wanted = {norm(n) for n, _c, _g in WANTED}
    seen = set()
    for b in cat["brands"]:
        if b["code"] in seen or norm(b["name"]) in wanted or norm(b["code"]) in wanted:
            continue
        seen.add(b["code"])
        if b.get("category"):
            continue
        guess = next((c for k, c in KNOWN_ACTIVITY.items() if norm(b["name"]).startswith(k)), None)
        if guess is None:
            report["unclassified"].append(b["name"])
            continue
        _ok(client.patch(f"{prefix}/catalog/brands/{b['code']}", json={"category": guess}), f"catégorie de {b['name']}")
        report["completed"].append(f"{b['name']} : category → {guess}")
    return report
