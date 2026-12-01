"use client";
import { useEffect, useState } from "react";
import { Badge, Button, Callout, Card, EmptyState, Field, Input, Select } from "@/components/ui/primitives";
import { Modal } from "@/components/ui/Modal";
import { useToast } from "@/components/ui/Toast";
import { useApi } from "@/components/hooks";
import { api } from "@/lib/api";
import { errText } from "@/lib/wfm";
import { brandColor } from "@/lib/brand";
import { invalidate } from "@/lib/invalidate";
import { monthLabel } from "@/lib/months";
import { IntegrationModal, type Added } from "@/components/planning/IntegrationModal";
import { endFor, fmtDuration, shiftMinutes } from "@/lib/hours";
import { parseDetail, type AssignDetail } from "@/lib/manualShift";
import { RuleAlert } from "@/components/planning/RuleAlert";

type Exc = { day: string; kind: "cancel" | "change" | "add"; label: string; note: string | null; headcount: number | null; start?: string; end?: string; break_minutes?: number; effective_minutes?: number };
type Animation = { id: string; code: string; brands: { code: string; name: string }[]; cobranded?: boolean; exceptions?: Exc[]; start: string; end: string; break_minutes: number; weekdays: number[]; headcount: number; mandatory: boolean; valid_from: string | null; valid_to: string | null; shared_schedule: boolean; hypothesis: boolean };
type SiteRow = { code: string; name: string; archived: boolean; archived_from: string | null; animations: Animation[] };
type Cobranding = { partner: string | null; partner_name: string | null; share: number; since: string | null; authorized_both: number | null; history: { from: string; partner: string | null; share: number }[] };
type BrandRow = { code: string; name: string; group_code: string | null; archived: boolean; archived_from: string | null; authorized_employees: number; base_budget_minutes?: number | null; cobranding?: Cobranding; category?: string | null; group_name?: string | null; base_site_budgets?: Record<string, number>; sites?: string[]; animation_sites?: string[]; work_minutes?: number; shift_break_minutes?: number };
type Group = { code: string; name: string; category?: string | null; brands: string[] };
type Catalog = { month: string | null; sites: SiteRow[]; brands: BrandRow[]; groups?: Group[]; categories?: { code: string; label: string }[] };
const CATEGORY_LABEL: Record<string, string> = { alcool: "Alcool", confiserie: "Confiserie", tabac: "Tabac", cosmetiques: "Cosmétiques", office: "Office", renfort: "Renfort" };
const CATEGORY_HELP = "Office : travail de bureau. Renfort : autres missions (ex. Atelier S, AGS).";
const NEW_GROUP = "__new__";

/** Choix du groupe : aucun, un groupe existant, ou un nouveau groupe (nommé à la volée). Rattachement organisationnel seulement. */
function GroupPicker({ groups, value, onChange, newName, onNewName, disabled, label = "Groupe" }: { groups: Group[]; value: string; onChange: (v: string) => void; newName: string; onNewName: (v: string) => void; disabled?: boolean; label?: string }) {
  return (<>
    <Field label={label}>{(p) => <Select {...p} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      <option value="">Aucun groupe</option>{groups.map((g) => <option key={g.code} value={g.code}>{g.name}{g.category ? ` (${CATEGORY_LABEL[g.category]})` : ""}</option>)}<option value={NEW_GROUP}>+ Nouveau groupe…</option></Select>}</Field>
    {value === NEW_GROUP && <Field label="Nom du nouveau groupe">{(p) => <Input {...p} value={newName} maxLength={200} disabled={disabled} onChange={(e) => onNewName(e.target.value)} placeholder="ex. Mondelez" />}</Field>}
  </>);
}
const groupBody = (value: string, newName: string) => (value === NEW_GROUP ? { group_code: "", new_group: newName.trim() } : { group_code: value });
const DOW = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];

const err = (e: unknown) => errText(e); // message du serveur, y compris quand le détail est structuré (ex. doublon)

/**
 * Sites, marques et animations (marque + site + horaire + jours + nombre de personnes). Les codes sont stables : renommer ne change que
 * le nom affiché. Toute modification s'applique À PARTIR du mois choisi ; les mois précédents gardent leur configuration.
 */
export function SitesEditor({ month, canEdit, siteExtras }: { month: string; canEdit: boolean; siteExtras?: React.ReactNode }) {
  const toast = useToast();
  const cat = useApi<Catalog>(`/catalog?month=${month}`);
  const [tab, setTab] = useState<"sites" | "brands">("sites");
  const [siteName, setSiteName] = useState(""); const [brandName, setBrandName] = useState(""); const [brandGroup, setBrandGroup] = useState("");
  const [brandCat, setBrandCat] = useState(""); const [newGroup, setNewGroup] = useState(""); const [catFilter, setCatFilter] = useState("");
  const [auth, setAuth] = useState<BrandRow | null>(null);
  const [co, setCo] = useState<BrandRow | null>(null);
  const [settings, setSettings] = useState<string | null>(null); // code de la marque dont la fiche est ouverte
  const [removing, setRemoving] = useState<{ kind: "site" | "brand"; code: string; name: string } | null>(null);
  const [added, setAdded] = useState<Added | null>(null); // nouvelle marque : proposer son intégration aux plannings existants
  const groups = cat.data?.groups ?? [];
  const shown = (cat.data?.brands ?? []).filter((b) => !catFilter || (catFilter === "none" ? !b.category : b.category === catFilter));
  const done = (msg: string) => { toast.push(msg, "ok"); cat.reload(); invalidate(); };
  async function run(f: () => Promise<unknown>, msg: string) { try { await f(); done(msg); } catch (e) { toast.push(err(e), "bad"); } }
  const brandOpen = cat.data?.brands.find((b) => b.code === settings) ?? null;
  const nSites = cat.data?.sites.length ?? 0, nBrands = cat.data?.brands.length ?? 0;

  return (
    <div className="stack">
      <div className="seg" role="tablist" aria-label="Sites et marques" data-testid="catalog-tabs">
        {([["sites", `Sites${cat.data ? ` (${nSites})` : ""}`], ["brands", `Marques${cat.data ? ` (${nBrands})` : ""}`]] as const).map(([k, l]) => (
          <button key={k} type="button" role="tab" id={`catalog-tab-${k}`} aria-controls={`catalog-panel-${k}`} aria-selected={tab === k} className="btn" onClick={() => setTab(k)}>{l}</button>))}
      </div>
      <Callout kind="info" title={`Modifications à partir de ${monthLabel(month)}`}>Les horaires, jours et besoins modifiés ici s&apos;appliquent à partir de {monthLabel(month)}. Les mois précédents conservent leur configuration et leurs affectations ; renommer un site ou une marque ne change que le nom affiché.</Callout>
      {tab === "sites" && (
        <div className="stack" role="tabpanel" id="catalog-panel-sites" aria-labelledby="catalog-tab-sites">
          {canEdit && (
            <Card title="Ajouter un site">
              <form className="row" style={{ alignItems: "flex-end" }} onSubmit={(e) => { e.preventDefault(); if (siteName.trim()) void run(() => api("/catalog/sites", { method: "POST", json: { name: siteName.trim() } }), `Site « ${siteName.trim()} » créé.`).then(() => setSiteName("")); }}>
                <Field label="Nom du site">{(p) => <Input {...p} value={siteName} onChange={(e) => setSiteName(e.target.value)} placeholder="ex. GVA7" />}</Field>
                <Button type="submit" variant="primary" icon="plus" disabled={!siteName.trim()}>Ajouter le site</Button>
              </form>
            </Card>
          )}
          {!cat.data ? <div className="skeleton" style={{ height: "12rem" }} aria-hidden="true" /> : cat.data.sites.length === 0 ? <EmptyState icon="briefcase" title="Aucun site">Ajoutez un premier site ci-dessus.</EmptyState>
            : cat.data.sites.map((s) => <SiteCard key={s.code} site={s} month={month} brands={cat.data!.brands} canEdit={canEdit} run={run} onDelete={() => setRemoving({ kind: "site", code: s.code, name: s.name })} />)}
          {siteExtras}
        </div>
      )}
      {tab === "brands" && (
        <div className="stack" role="tabpanel" id="catalog-panel-brands" aria-labelledby="catalog-tab-brands">
          {canEdit && (
            <Card title="Ajouter une marque">
              <form className="row" style={{ alignItems: "flex-end" }} onSubmit={(e) => { e.preventDefault(); if (brandName.trim()) void run(async () => { const b = await api<{ code: string; name: string }>("/catalog/brands", { method: "POST", json: { name: brandName.trim(), category: brandCat || null, ...groupBody(brandGroup, newGroup) } }); setAdded({ kind: "brand", code: b.code, name: b.name }); }, `Marque « ${brandName.trim()} » créée.`).then(() => { setBrandName(""); setNewGroup(""); setBrandGroup(""); }); }}>
                <Field label="Nom de la marque (ou marque + boutique)">{(p) => <Input {...p} value={brandName} onChange={(e) => setBrandName(e.target.value)} placeholder="ex. Ploom GVA7" />}</Field>
                <Field label="Catégorie" help={CATEGORY_HELP}>{(p) => <Select {...p} value={brandCat} onChange={(e) => setBrandCat(e.target.value)}><option value="">Non classée</option>{Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>}</Field>
                <GroupPicker groups={groups} value={brandGroup} onChange={setBrandGroup} newName={newGroup} onNewName={setNewGroup} />
                <Button type="submit" variant="primary" icon="plus" disabled={!brandName.trim() || (brandGroup === NEW_GROUP && !newGroup.trim())}>Ajouter la marque</Button>
              </form>
            </Card>
          )}
          {!cat.data ? <div className="skeleton" style={{ height: "12rem" }} aria-hidden="true" /> : (
            <>
            <GroupsCard groups={groups} brands={cat.data.brands} canEdit={canEdit} run={run} catFilter={catFilter} />
            <Card title="Marques et collaborateurs autorisés" actions={<Field label="Filtrer par catégorie">{(p) => <Select {...p} value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
              <option value="">Toutes ({cat.data!.brands.length})</option>{Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v} ({cat.data!.brands.filter((b) => b.category === k).length})</option>)}
              <option value="none">Non classées ({cat.data!.brands.filter((b) => !b.category).length})</option></Select>}</Field>}>
              <div className="table-wrap"><table className="table table-cards" aria-label="Marques">
                <thead><tr><th>Marque</th><th>Catégorie</th><th>Groupe</th><th>Durée type</th><th>Sites</th><th>Budget de base (h / mois)</th><th>Collaborateurs autorisés</th><th>Co-branding</th><th>Statut</th><th><span className="sr-only">Actions</span></th></tr></thead>
                <tbody>{shown.map((b) => (
                  <tr key={b.code}>
                    <td className="cell-main"><span className="row" style={{ flexWrap: "nowrap" }}><i className="dot" style={{ ["--c" as string]: brandColor(b.code) }} /><strong>{b.name}</strong>{b.category && <Badge tone="accent">{CATEGORY_LABEL[b.category]}</Badge>}</span></td>
                    <td data-label="Catégorie">{b.category ? <Badge>{CATEGORY_LABEL[b.category]}</Badge> : <span className="faint">Non classée</span>}</td>
                    <td data-label="Groupe">{b.group_name ? <>{b.group_name}{(() => { const gc = groups.find((x) => x.code === b.group_code)?.category; return gc ? <span className="faint"> · {CATEGORY_LABEL[gc]}</span> : null; })()}</> : <span className="faint">—</span>}</td>
                    <td data-label="Durée type" className="nowrap">{fmtDuration(b.work_minutes ?? 480)} + {b.shift_break_minutes ?? 60} min</td>
                    <td data-label="Sites"><div className="row">{(b.sites ?? []).map((x) => <Badge key={x}>{x}</Badge>)}{!(b.sites ?? []).length && <span className="faint">Aucun</span>}</div></td>
                    <td data-label="Budget de base"><BaseBudget b={b} canEdit={canEdit && !b.archived} run={run} />
                      {(new Set([...(b.sites ?? []), ...(b.animation_sites ?? [])]).size > 1 || Object.keys(b.base_site_budgets ?? {}).length > 0) && <BaseSiteBudgets b={b} canEdit={canEdit && !b.archived} run={run} />}</td>
                    <td data-label="Autorisés" className="num">{b.authorized_employees}</td>
                    <td data-label="Co-branding">{b.cobranding?.partner ? <Badge tone="info">avec {b.cobranding.partner_name} · {b.cobranding.share} %</Badge> : <span className="faint">—</span>}</td>
                    <td data-label="Statut">{b.archived ? <Badge>Archivée depuis {monthLabel(b.archived_from!.slice(0, 7))}</Badge> : <Badge tone="ok">Active</Badge>}</td>
                    <td><div className="row" style={{ flexWrap: "wrap" }}>
                      <Button size="sm" variant="primary" onClick={() => setSettings(b.code)}>Paramètres</Button>
                      {canEdit && <>
                        <Button size="sm" onClick={() => setAuth(b)}>Collaborateurs et priorités</Button>
                        {!b.archived && <Button size="sm" onClick={() => setCo(b)}>Co-branding</Button>}
                        {b.archived ? <Button size="sm" onClick={() => run(() => api(`/catalog/brands/${encodeURIComponent(b.code)}`, { method: "PATCH", json: { archived_from: "" } }), `${b.name} réactivée.`)}>Réactiver</Button>
                          : <Button size="sm" onClick={() => run(() => api(`/catalog/brands/${encodeURIComponent(b.code)}`, { method: "PATCH", json: { archived_from: month } }), `${b.name} archivée à partir de ${monthLabel(month)}.`)}>Archiver</Button>}
                        <Button size="sm" variant="danger" onClick={() => setRemoving({ kind: "brand", code: b.code, name: b.name })}>Supprimer</Button>
                      </>}
                    </div></td>
                  </tr>))}</tbody>
              </table></div>
              {shown.length === 0 && <p className="muted">Aucune marque dans cette catégorie.</p>}
            </Card>
            </>
          )}
        </div>
      )}
      <IntegrationModal added={added} onClose={() => setAdded(null)} />
      <BrandSettingsModal brand={brandOpen} groups={groups} month={month} canEdit={canEdit} onClose={() => setSettings(null)} onSaved={(msg) => done(msg)} />
      <DeleteModal target={removing} month={month} onClose={() => setRemoving(null)} onDone={(msg) => { setRemoving(null); done(msg); }} />
      <CobrandingModal brand={co} brands={cat.data?.brands ?? []} month={month} onClose={() => setCo(null)} onDone={(msg) => { setCo(null); done(msg); }} />
      <AuthorizeModal brand={auth} onClose={() => { setAuth(null); cat.reload(); }} onDone={(n) => done(`${n} collaborateur(s) autorisé(s).`)} />
    </div>
  );
}

/** Groupes de marques : former un groupe à partir de deux marques ou plus (nom et catégorie choisis), puis à tout moment ajouter ou retirer
 *  des marques, renommer, changer la catégorie du groupe, le supprimer (ses marques sont conservées). La catégorie d'un groupe et celles
 *  de ses marques sont indépendantes ; un groupe ne crée ni animation commune ni partage d'heures (co-branding), ni autorisation. */
function GroupsCard({ groups, brands, canEdit, run, catFilter }: { groups: Group[]; brands: BrandRow[]; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void>; catFilter: string }) {
  const [name, setName] = useState(""); const [category, setCategory] = useState(""); const [pick, setPick] = useState<string[]>([]);
  const byCode = new Map(brands.map((b) => [b.code, b]));
  const shown = groups.filter((g) => !catFilter || (catFilter === "none" ? !g.category : g.category === catFilter));
  const active = brands.filter((b) => !b.archived);
  const compose = () => void run(() => api("/catalog/groups", { method: "POST", json: { name: name.trim(), category: category || null, brand_codes: pick } }),
    `Groupe « ${name.trim()} » formé avec ${pick.length} marque(s)${category ? ` (${CATEGORY_LABEL[category]})` : ""}.`).then(() => { setName(""); setCategory(""); setPick([]); });
  return (
    <Card title={`Groupes de marques (${groups.length})`} eyebrow="Rattachement organisationnel : sans animation commune ni partage d'heures">
      <div className="stack" data-testid="brand-groups">
        {shown.length === 0 && <p className="muted">{groups.length ? "Aucun groupe dans cette catégorie." : "Aucun groupe."}</p>}
        {shown.map((g) => <GroupRow key={g.code} g={g} brands={brands} byCode={byCode} canEdit={canEdit} run={run} />)}
        {canEdit && (
          <fieldset className="sheet-section" data-testid="compose-group"><legend className="h2">Former un groupe</legend>
            <span className="label">Marques à associer (deux ou plus)</span>
            <ul className="check-list" aria-label="Marques du nouveau groupe">{active.map((b) => (
              <li key={b.code}><label className="row"><input type="checkbox" checked={pick.includes(b.code)} onChange={(e) => setPick(e.target.checked ? [...pick, b.code] : pick.filter((x) => x !== b.code))} />{b.name}
                {b.group_name && <span className="faint"> (actuellement : {b.group_name})</span>}</label></li>))}</ul>
            <div className="row" style={{ alignItems: "flex-end" }}>
              <Field label="Nom du groupe">{(p) => <Input {...p} value={name} maxLength={200} onChange={(e) => setName(e.target.value)} placeholder="ex. Wella" />}</Field>
              <Field label="Catégorie du groupe" help={CATEGORY_HELP}>{(p) => <Select {...p} value={category} onChange={(e) => setCategory(e.target.value)}><option value="">Sans catégorie</option>{Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>}</Field>
              <Button variant="primary" icon="plus" disabled={pick.length < 2 || !name.trim()} onClick={compose}>Former le groupe{pick.length ? ` (${pick.length})` : ""}</Button>
            </div>
            <p className="help">{pick.length < 2 ? "Sélectionnez au moins deux marques. " : ""}Une marque déjà dans un autre groupe y est remplacée par ce nouveau rattachement. Les catégories des marques ne changent pas.</p>
          </fieldset>)}
      </div>
    </Card>
  );
}

function GroupRow({ g, brands, byCode, canEdit, run }: { g: Group; brands: BrandRow[]; byCode: Map<string, BrandRow>; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  const [rename, setRename] = useState(g.name); const [category, setCategory] = useState(g.category ?? ""); const [pick, setPick] = useState<string[]>([]); const [del, setDel] = useState(false);
  useEffect(() => { setRename(g.name); setCategory(g.category ?? ""); }, [g.name, g.category]);
  const path = `/catalog/groups/${encodeURIComponent(g.code)}`;
  const others = brands.filter((b) => b.group_code !== g.code && !b.archived);
  const dirty = rename.trim() !== g.name || category !== (g.category ?? "");
  return (
    <details className="sheet-section" data-testid={`group-${g.code}`}>
      <summary><strong>{g.name}</strong> {g.category ? <Badge tone="accent">{CATEGORY_LABEL[g.category]}</Badge> : <span className="faint">sans catégorie</span>}
        <span className="faint"> · {g.brands.length} marque(s){g.brands.length ? ` : ${g.brands.map((c) => byCode.get(c)?.name ?? c).join(", ")}` : ""}</span></summary>
      <div className="stack" style={{ marginTop: "var(--sp-2)" }}>
        <ul className="stack" style={{ listStyle: "none", margin: 0, padding: 0, gap: "var(--sp-1)" }} aria-label={`Marques du groupe ${g.name}`}>{g.brands.map((c) => (
          <li key={c} className="row spread"><span>{byCode.get(c)?.name ?? c}{byCode.get(c)?.category && <span className="faint"> · {CATEGORY_LABEL[byCode.get(c)!.category!]}</span>}</span>
            {canEdit && <Button size="sm" variant="ghost" aria-label={`Retirer ${byCode.get(c)?.name ?? c} du groupe ${g.name}`} onClick={() => run(() => api(`/catalog/brands/${encodeURIComponent(c)}`, { method: "PATCH", json: { group_code: "" } }), `${byCode.get(c)?.name ?? c} retirée du groupe ${g.name} (la marque est conservée).`)}>Retirer du groupe</Button>}</li>))}</ul>
        {canEdit && <>
          {others.length > 0 && <div className="stack" style={{ gap: "var(--sp-1)" }}>
            <span className="label">Ajouter des marques au groupe</span>
            <ul className="check-list" aria-label={`Marques à rattacher à ${g.name}`}>{others.map((b) => (
              <li key={b.code}><label className="row"><input type="checkbox" checked={pick.includes(b.code)} onChange={(e) => setPick(e.target.checked ? [...pick, b.code] : pick.filter((x) => x !== b.code))} />{b.name}{b.group_name && <span className="faint"> (actuellement : {b.group_name})</span>}</label></li>))}</ul>
            <div className="row"><Button size="sm" disabled={!pick.length} onClick={() => void run(() => api(`${path}/brands`, { method: "POST", json: { brand_codes: pick } }), `${pick.length} marque(s) rattachée(s) à ${g.name}.`).then(() => setPick([]))}>Rattacher {pick.length || ""}</Button></div>
          </div>}
          <div className="row" style={{ alignItems: "flex-end" }}>
            <Field label={`Nom du groupe ${g.name}`}>{(p) => <Input {...p} value={rename} maxLength={200} onChange={(e) => setRename(e.target.value)} />}</Field>
            <Field label={`Catégorie du groupe ${g.name}`}>{(p) => <Select {...p} value={category} onChange={(e) => setCategory(e.target.value)}><option value="">Sans catégorie</option>{Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>}</Field>
            <Button size="sm" disabled={!rename.trim() || !dirty} onClick={() => run(() => api(path, { method: "PATCH", json: { name: rename.trim(), category } }), `Groupe ${rename.trim()} enregistré.`)}>Enregistrer</Button>
            {!del ? <Button size="sm" variant="danger" onClick={() => setDel(true)}>Supprimer le groupe…</Button>
              : <span className="row"><span className="help">{g.brands.length ? `${g.brands.length} marque(s) seront détachées (conservées).` : "Groupe vide."}</span>
                <Button size="sm" onClick={() => setDel(false)}>Annuler</Button>
                <Button size="sm" variant="danger" onClick={() => run(() => api(`${path}?confirm=true`, { method: "DELETE" }), `Groupe « ${g.name} » supprimé ; ses marques sont conservées.`)}>Oui, supprimer le groupe</Button></span>}
          </div>
          <p className="help">La catégorie du groupe ne modifie pas celles de ses marques (et inversement).</p>
        </>}
      </div>
    </details>
  );
}

const WORK_OPTIONS = Array.from({ length: 17 }, (_, i) => 240 + i * 30); // 4 h à 12 h, par demi-heure
const BREAK_OPTIONS = [0, 15, 20, 30, 45, 60, 75, 90, 120];

/** Fiche d'une marque : identité, durée type des shifts (travail + pause = présence), sites associés. Chaque section s'enregistre à part,
 *  avec un message clair ; la durée type s'applique aux NOUVELLES animations, et aux existantes seulement sur choix explicite. */
function BrandSettingsModal({ brand, groups, month, canEdit, onClose, onSaved }: { brand: BrandRow | null; groups: Group[]; month: string; canEdit: boolean; onClose: () => void; onSaved: (msg: string) => void }) {
  const toast = useToast();
  const [name, setName] = useState(""); const [group, setGroup] = useState(""); const [category, setCategory] = useState(""); const [newG, setNewG] = useState("");
  const [work, setWork] = useState(480); const [brk, setBrk] = useState(60);
  const [busy, setBusy] = useState(false); const [e, setE] = useState("");
  const code = brand ? encodeURIComponent(brand.code) : "";
  const impact = useApi<{ animations: { id: string; site: string; start: string; end: string; break_minutes: number; work_minutes: number; new_end: string }[] }>(brand ? `/catalog/brands/${code}/duration-impact?month=${month}` : null);
  const assoc = useApi<{ sites: { site: string; name: string; archived: boolean; animations: number; running: number }[]; others: { site: string; name: string }[]; unlinked: { site: string; name: string; animations: number }[] }>(brand ? `/catalog/brands/${code}/sites?month=${month}` : null);
  const [pick, setPick] = useState<string[]>([]);
  const [stop, setStop] = useState<{ site: string; name: string } | null>(null); // arrêt des animations : action distincte du retrait
  useEffect(() => { if (brand) { setName(brand.name); setGroup(brand.group_code ?? ""); setCategory(brand.category ?? ""); setNewG(""); setWork(brand.work_minutes ?? 480); setBrk(brand.shift_break_minutes ?? 60); setE(""); setPick([]); setStop(null); } }, [brand?.code]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!brand) return null;
  async function act(f: () => Promise<unknown>, msg: string, after?: () => void) {
    setBusy(true); setE("");
    try { await f(); onSaved(msg); impact.reload(); assoc.reload(); after?.(); } catch (x) { setE(err(x)); toast.push(err(x), "bad"); } finally { setBusy(false); }
  }
  const presence = work + brk;
  const durationDirty = work !== (brand.work_minutes ?? 480) || brk !== (brand.shift_break_minutes ?? 60);
  const incoherent = brk >= work ? "La pause doit être plus courte que la durée de travail." : presence > 14 * 60 ? "Présence de plus de 14 h : durée incohérente." : "";
  const workOpts = WORK_OPTIONS.includes(work) ? WORK_OPTIONS : [...WORK_OPTIONS, work].sort((a, b) => a - b);
  const brkOpts = BREAK_OPTIONS.includes(brk) ? BREAK_OPTIONS : [...BREAK_OPTIONS, brk].sort((a, b) => a - b);
  // « Retirer » : l'association seulement (ni le site, ni les animations, ni leur configuration ne changent)
  const removeSite = (site: string, nm: string) => act(() => api<{ message: string }>(`/catalog/brands/${code}/sites/${encodeURIComponent(site)}`, { method: "DELETE" }),
    `${nm} retiré de ${brand.name} (association uniquement).`);
  return (
    <Modal open onClose={() => !busy && onClose()} title={`Paramètres — ${brand.name}`} description={`Code stable : ${brand.code}. Les modifications s'enregistrent section par section.`}>
      <div className="stack" data-testid="brand-settings">
        <fieldset className="sheet-section"><legend className="h2">Identité</legend>
          <div className="row" style={{ alignItems: "flex-end" }}>
            <Field label="Nom de la marque">{(p) => <Input {...p} value={name} disabled={!canEdit} maxLength={200} onChange={(ev) => setName(ev.target.value)} />}</Field>
            <Field label="Catégorie" help={CATEGORY_HELP}>{(p) => <Select {...p} value={category} disabled={!canEdit} onChange={(ev) => setCategory(ev.target.value)}><option value="">Non classée</option>{Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>}</Field>
            <GroupPicker groups={groups} value={group} onChange={setGroup} newName={newG} onNewName={setNewG} disabled={!canEdit} />
            {canEdit && <Button disabled={busy || !name.trim() || (group === NEW_GROUP && !newG.trim()) || (name.trim() === brand.name && group === (brand.group_code ?? "") && category === (brand.category ?? ""))}
              onClick={() => act(() => api(`/catalog/brands/${code}`, { method: "PATCH", json: { name: name.trim(), category, ...groupBody(group, newG) } }), `Marque « ${name.trim()} » enregistrée.`, () => setNewG(""))}>Enregistrer</Button>}
          </div>
          <p className="help">Le groupe est un rattachement organisationnel : il ne crée ni animation commune, ni partage d&apos;heures (co-branding), ni autorisation de collaborateurs.</p>
        </fieldset>
        <fieldset className="sheet-section" data-testid="brand-duration"><legend className="h2">Durée des shifts</legend>
          <div className="row" style={{ alignItems: "flex-end" }}>
            <Field label="Durée de travail">{(p) => <Select {...p} value={work} disabled={!canEdit} onChange={(ev) => setWork(Number(ev.target.value))}>{workOpts.map((m) => <option key={m} value={m}>{fmtDuration(m)}</option>)}</Select>}</Field>
            <Field label="Durée de pause">{(p) => <Select {...p} value={brk} disabled={!canEdit} onChange={(ev) => setBrk(Number(ev.target.value))}>{brkOpts.map((m) => <option key={m} value={m}>{m} min</option>)}</Select>}</Field>
            <div className="stack" style={{ gap: 2 }}><span className="label">Durée de présence</span><strong className="num" data-testid="presence-total">{fmtDuration(presence)}</strong></div>
          </div>
          <p className="help" data-testid="presence-formula">{fmtDuration(work)} de travail + {brk} min de pause = <strong>{fmtDuration(presence)} de présence</strong> (ex. 09:00–{endFor("09:00", work / 60, brk)}). Seul le travail ({fmtDuration(work)}) est compté dans les heures et les plafonds.</p>
          {incoherent && <Callout kind="bad">{incoherent}</Callout>}
          {canEdit && <div className="row"><Button variant="primary" disabled={busy || !durationDirty || !!incoherent}
            onClick={() => act(() => api(`/catalog/brands/${code}`, { method: "PATCH", json: { work_minutes: work, shift_break_minutes: brk } }), `Durée type de ${brand.name} : ${fmtDuration(work)} + ${brk} min de pause = ${fmtDuration(presence)} de présence (nouvelles animations).`)}>Enregistrer la durée</Button></div>}
          <p className="help">Utilisée pour les nouvelles animations de cette marque. Les animations et les plannings existants ne sont pas modifiés automatiquement.</p>
          {(impact.data?.animations.length ?? 0) > 0 && !durationDirty && (
            <Callout kind="warn" title={`${impact.data!.animations.length} animation(s) ont une autre durée`}>
              <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{impact.data!.animations.map((x) => <li key={x.id}>{x.site} : {x.start}–{x.end} ({fmtDuration(x.work_minutes)} + {x.break_minutes} min) → {x.start}–{x.new_end}</li>)}</ul>
              {canEdit && <div className="row" style={{ marginTop: "var(--sp-2)" }}><Button disabled={busy} onClick={() => act(() => api(`/catalog/brands/${code}/apply-duration`, { method: "POST", json: { from_month: month } }), `Durée appliquée aux animations de ${brand.name} à partir de ${monthLabel(month)} ; les mois précédents ne changent pas.`)}>Appliquer à partir de {monthLabel(month)}</Button></div>}
              <p className="help" style={{ margin: "var(--sp-1) 0 0" }}>Nouvelle version des animations à partir de ce mois : les mois précédents et les plannings déjà enregistrés restent inchangés.</p>
            </Callout>)}
        </fieldset>
        <fieldset className="sheet-section" data-testid="brand-sites"><legend className="h2">Sites associés</legend>
          {!assoc.data ? <div className="skeleton" style={{ height: "4rem" }} aria-hidden="true" /> : assoc.data.sites.length === 0 ? <p className="muted">Aucun site associé.</p> : (
            <ul className="stack" style={{ listStyle: "none", margin: 0, padding: 0, gap: "var(--sp-1)" }} aria-label={`Sites de ${brand.name}`}>{assoc.data.sites.map((x) => (
              <li key={x.site} className="row spread"><span><strong>{x.name}</strong> <span className="faint">{x.animations} animation(s) en {monthLabel(month)}</span>{x.archived && <Badge>Archivé</Badge>}</span>
                {canEdit && <span className="row" style={{ flexWrap: "nowrap" }}>
                  {x.running > 0 && <Button size="sm" disabled={busy} onClick={() => setStop({ site: x.site, name: x.name })}>Arrêter les animations…</Button>}
                  <Button size="sm" variant="ghost" disabled={busy} aria-label={`Retirer ${x.name} de ${brand.name}`} onClick={() => removeSite(x.site, x.name)}>Retirer</Button></span>}</li>))}</ul>)}
          <p className="help">« Retirer » supprime uniquement l&apos;association : le site, les animations et leur configuration ne changent pas. Arrêter des animations est une action distincte.</p>
          {(assoc.data?.unlinked.length ?? 0) > 0 && (
            <Callout kind="info" title="Animations en cours sur des sites non associés">
              <ul style={{ margin: 0, paddingLeft: "1.1rem" }} aria-label="Sites non associés avec animations">{assoc.data!.unlinked.map((x) => (
                <li key={x.site} className="row spread"><span>{x.name} : {x.animations} animation(s) en cours</span>
                  {canEdit && x.animations > 0 && <Button size="sm" disabled={busy} onClick={() => setStop({ site: x.site, name: x.name })}>Arrêter les animations…</Button>}</li>))}</ul>
            </Callout>)}
          {stop && <StopAnimations brand={brand} site={stop} month={month} onCancel={() => setStop(null)} onDone={(msg) => { setStop(null); onSaved(msg); assoc.reload(); impact.reload(); }} />}
          {canEdit && (assoc.data?.others.length ?? 0) > 0 && (
            <div className="stack" style={{ gap: "var(--sp-1)" }}>
              <span className="label">Associer des sites existants</span>
              <ul className="check-list" aria-label="Sites à associer">{assoc.data!.others.map((x) => (
                <li key={x.site}><label className="row"><input type="checkbox" checked={pick.includes(x.site)} onChange={(ev) => setPick(ev.target.checked ? [...pick, x.site] : pick.filter((y) => y !== x.site))} />{x.name}</label></li>))}</ul>
              <div className="row"><Button disabled={busy || !pick.length} onClick={() => act(() => api(`/catalog/brands/${code}/sites`, { method: "POST", json: { site_codes: pick } }), `${pick.length} site(s) associé(s) à ${brand.name}.`, () => setPick([]))}>Associer {pick.length || ""}</Button></div>
            </div>)}
        </fieldset>
        {e && <Callout kind="bad">{e}</Callout>}
        <div className="row modal-actions"><Button onClick={onClose} disabled={busy}>Fermer</Button></div>
      </div>
    </Modal>
  );
}

/** Arrêt des animations d'une marque sur un site : action DISTINCTE du retrait d'association. Date d'effet choisie (1er du mois),
 *  conséquences listées avant confirmation ; les mois précédents, leurs shifts et l'association elle-même ne changent pas. */
function StopAnimations({ brand, site, month, onCancel, onDone }: { brand: BrandRow; site: { site: string; name: string }; month: string; onCancel: () => void; onDone: (msg: string) => void }) {
  const [from, setFrom] = useState(month);
  const path = `/catalog/brands/${encodeURIComponent(brand.code)}/sites/${encodeURIComponent(site.site)}`;
  const pv = useApi<{ animations: { id: string; start: string; end: string; headcount: number; weekdays: number[] }[]; last_day_kept: string }>(`${path}/stop-preview?from_month=${from}`);
  const [busy, setBusy] = useState(false); const [e, setE] = useState("");
  const months = Array.from({ length: 13 }, (_, i) => { const [y, m] = month.split("-").map(Number); const d = new Date(y, m - 1 + i, 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; });
  const n = pv.data?.animations.length ?? 0;
  async function go() {
    setBusy(true); setE("");
    try { const r = await api<{ message: string }>(`${path}/stop-animations`, { method: "POST", json: { from_month: from, confirm: true } }); onDone(r.message); }
    catch (x) { setE(err(x)); } finally { setBusy(false); }
  }
  return (
    <div className="stack surface-2" style={{ padding: "var(--sp-3)" }} role="group" aria-label={`Arrêter les animations de ${brand.name} à ${site.name}`} data-testid="stop-animations">
      <strong>Arrêter les animations de {brand.name} à {site.name}</strong>
      <Field label="Date d'effet (à partir du 1er du mois)">{(p) => <Select {...p} value={from} onChange={(ev) => setFrom(ev.target.value)}>{months.map((m) => <option key={m} value={m}>{monthLabel(m)}</option>)}</Select>}</Field>
      {!pv.data ? <div className="skeleton" style={{ height: "3rem" }} aria-hidden="true" /> : n === 0 ? <p className="muted">Aucune animation en vigueur à partir de {monthLabel(from)}.</p> : (
        <Callout kind="warn" title={`${n} animation(s) s'arrêteront le 1er ${monthLabel(from).toLowerCase()}`}>
          <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{pv.data.animations.map((a) => <li key={a.id}>{a.start}–{a.end}, {a.headcount} personne(s), {a.weekdays.map((d) => DOW[d]).join(" ")}</li>)}</ul>
          <p className="help" style={{ margin: "var(--sp-1) 0 0" }}>Dernier jour conservé : {new Date(`${pv.data.last_day_kept}T12:00:00`).toLocaleDateString("fr-CH")}. Les mois précédents, leurs shifts et l&apos;association avec le site ne changent pas.</p>
        </Callout>)}
      {e && <Callout kind="bad">{e}</Callout>}
      <div className="row modal-actions"><Button onClick={onCancel} disabled={busy}>Annuler</Button>
        <Button variant="danger" disabled={busy || n === 0} aria-busy={busy} onClick={go}>Arrêter à partir de {monthLabel(from)}</Button></div>
    </div>
  );
}

/** Suppression d'un site ou d'une marque : conséquences affichées d'abord. Avec un historique, seule l'archive est possible (l'historique
 *  reste intact) ; sans historique, double confirmation avant la suppression définitive de la configuration liée. */
function DeleteModal({ target, month, onClose, onDone }: { target: { kind: "site" | "brand"; code: string; name: string } | null; month: string; onClose: () => void; onDone: (msg: string) => void }) {
  type Preview = Record<string, number | boolean | string> & { has_history: boolean; archived: boolean };
  const path = target ? `/catalog/${target.kind === "site" ? "sites" : "brands"}/${encodeURIComponent(target.code)}` : "";
  const pv = useApi<Preview>(target ? `${path}/deletion-preview` : null);
  const [step, setStep] = useState(0); const [busy, setBusy] = useState(false); const [e, setE] = useState("");
  useEffect(() => { setStep(0); setE(""); }, [target?.code]);
  if (!target) return null;
  const what = target.kind === "site" ? "le site" : "la marque";
  const d = pv.data;
  const n = (k: string) => Number(d?.[k] ?? 0);
  const history = d ? [n("shifts") && `${n("shifts")} shift(s) planifié(s)`, n("allocations") && `${n("allocations")} imputation(s) d'heures`, n("time_entries") && `${n("time_entries")} relevé(s) d'heures`,
    n("missions") && `${n("missions")} mission(s)`, n("integrations") && `${n("integrations")} intégration(s)`, n("shared_animations") && `${n("shared_animations")} animation(s) partagée(s)`,
    n("archives") && `${n("archives")} archive(s) de planning`, n("versions") && `${n("versions")} version(s) enregistrée(s)`].filter(Boolean) as string[] : [];
  const config = d ? [n("animations") && `${n("animations")} animation(s)`, n("exceptions") && `${n("exceptions")} exception(s)`, n("budgets") && `${n("budgets")} budget(s)`,
    n("brands") && `${n("brands")} association(s) à des marques`, n("sites") && `${n("sites")} association(s) à des sites`, n("employees") && `${n("employees")} autorisation(s) de collaborateurs`].filter(Boolean) as string[] : [];
  async function go(f: () => Promise<{ message?: string } | unknown>, msg: string) {
    setBusy(true); setE("");
    try { const r = await f() as { message?: string } | undefined; onDone(r?.message ?? msg); } catch (x) { setE(err(x)); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={() => !busy && onClose()} variant="confirm" title={`Supprimer ${what} « ${target.name} » ?`} description="Les conséquences sont vérifiées avant toute suppression.">
      <div className="stack" data-testid="catalog-delete">
        {!d ? <div className="skeleton" style={{ height: "4rem" }} aria-hidden="true" /> : d.has_history ? (
          <Callout kind="warn" title="Suppression définitive impossible : historique à protéger">
            <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{history.map((x) => <li key={x}>{x}</li>)}</ul>
            <p className="help" style={{ margin: "var(--sp-1) 0 0" }}>Archivez {what} : il ou elle ne sera plus proposé(e) à partir de {monthLabel(month)}, et l&apos;historique (plannings, heures, archives) reste intact.</p>
          </Callout>
        ) : (
          <Callout kind={step ? "bad" : "info"} title={step ? "Confirmez la suppression définitive" : "Aucun historique : suppression définitive possible"}>
            {config.length ? <><p style={{ margin: 0 }}>Seront aussi supprimés :</p><ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{config.map((x) => <li key={x}>{x}</li>)}</ul></> : <p style={{ margin: 0 }}>Aucune donnée liée.</p>}
            {step === 1 && <p style={{ margin: "var(--sp-1) 0 0" }}><strong>Cette action est irréversible.</strong></p>}
          </Callout>
        )}
        {e && <Callout kind="bad">{e}</Callout>}
        <div className="row modal-actions">
          <Button onClick={onClose} disabled={busy} autoFocus>Annuler</Button>
          {d && (d.has_history || step === 0) && !d.archived && <Button disabled={busy} onClick={() => go(() => api(path, { method: "PATCH", json: { archived_from: month } }), `« ${target.name} » archivé(e) à partir de ${monthLabel(month)} ; l'historique est conservé.`)}>Archiver plutôt</Button>}
          {d && !d.has_history && step === 0 && <Button variant="danger" disabled={busy} onClick={() => setStep(1)}>Supprimer définitivement…</Button>}
          {d && !d.has_history && step === 1 && <Button variant="danger" disabled={busy} aria-busy={busy} onClick={() => go(() => api(path, { method: "DELETE" }), `« ${target.name} » supprimé(e).`)}>Oui, supprimer définitivement</Button>}
        </div>
      </div>
    </Modal>
  );
}

function SiteCard({ site, month, brands, canEdit, run, onDelete }: { site: SiteRow; month: string; brands: BrandRow[]; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void>; onDelete: () => void }) {
  const [name, setName] = useState(site.name);
  const [adding, setAdding] = useState(false);
  const active = brands.filter((b) => !b.archived);
  return (
    <Card title={site.name} eyebrow={`Site · ${site.code}`} actions={<div className="row">
      {site.archived ? <Badge>Archivé depuis {monthLabel(site.archived_from!.slice(0, 7))}</Badge> : <Badge tone="ok">Actif</Badge>}
      {canEdit && (site.archived ? <Button size="sm" onClick={() => run(() => api(`/catalog/sites/${encodeURIComponent(site.code)}`, { method: "PATCH", json: { archived_from: "" } }), `${site.name} réactivé.`)}>Réactiver</Button>
        : <Button size="sm" onClick={() => run(() => api(`/catalog/sites/${encodeURIComponent(site.code)}`, { method: "PATCH", json: { archived_from: month } }), `${site.name} archivé à partir de ${monthLabel(month)} (les mois précédents restent intacts).`)}>Archiver à partir de {monthLabel(month)}</Button>)}
      {canEdit && <Button size="sm" variant="danger" onClick={onDelete}>Supprimer</Button>}
    </div>}>
      <div className="stack">
        {canEdit && (
          <form className="row" style={{ alignItems: "flex-end" }} onSubmit={(e) => { e.preventDefault(); void run(() => api(`/catalog/sites/${encodeURIComponent(site.code)}`, { method: "PATCH", json: { name } }), `Site renommé en « ${name} ».`); }}>
            <Field label="Nom affiché" help="Le code du site ne change jamais : affectations et paramètres sont conservés.">{(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
            <Button type="submit" disabled={!name.trim() || name === site.name}>Renommer</Button>
          </form>
        )}
        {site.animations.length === 0 ? <EmptyState icon="briefcase" title="Aucune animation ce mois-ci">Ajoutez une marque, ses horaires, ses jours et le nombre de personnes nécessaires.</EmptyState> : (
          <div className="table-wrap"><table className="table table-cards" aria-label={`Animations de ${site.name}`}>
            <thead><tr><th>Marque</th><th>Horaire</th><th>Jours</th><th>Personnes</th><th>Obligatoire</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{site.animations.map((a) => <AnimationRow key={a.id} a={a} month={month} canEdit={canEdit} run={run} />)}</tbody>
          </table></div>
        )}
        {canEdit && !site.archived && (adding ? <NewAnimation site={site} brands={active} month={month} onCancel={() => setAdding(false)} run={run} onDone={() => setAdding(false)} />
          : <div><Button icon="plus" onClick={() => setAdding(true)}>Ajouter une animation</Button></div>)}
      </div>
    </Card>
  );
}

function Weekdays({ value, onChange, disabled, label }: { value: number[]; onChange: (v: number[]) => void; disabled?: boolean; label: string }) {
  return (
    <div className="row weekday-pick" role="group" aria-label={label}>
      {DOW.map((d, i) => (
        <label key={d} className="chip-check"><input type="checkbox" checked={value.includes(i)} disabled={disabled} onChange={(e) => onChange(e.target.checked ? [...value, i].sort() : value.filter((x) => x !== i))} /><span>{d}</span></label>
      ))}
    </div>
  );
}

function AnimationRow({ a, month, canEdit, run }: { a: Animation; month: string; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  const init = { start: a.start, end: a.end, break_minutes: a.break_minutes, weekdays: a.weekdays, headcount: a.headcount, mandatory: a.mandatory };
  const [v, setV] = useState(init);
  const dirty = JSON.stringify(v) !== JSON.stringify(init);
  const h = shiftMinutes(v.start, v.end, v.break_minutes);
  const brand = a.brands.map((b) => b.name).join(" + ");
  const [exc, setExc] = useState(false);
  const n = a.exceptions?.length ?? 0;
  return (
    <tr>
      <td className="cell-main"><span className="row" style={{ flexWrap: "nowrap" }}><i className="dot" style={{ ["--c" as string]: brandColor(a.brands[0]?.code ?? "") }} /><strong>{brand}</strong></span>
        {a.hypothesis && <Badge tone="warn">Horaire supposé</Badge>}{a.valid_from && <span className="faint"> depuis {monthLabel(a.valid_from.slice(0, 7))}</span>}
        {n > 0 && <div className="row" style={{ marginTop: "var(--sp-1)" }} data-testid="exception-badges">{a.exceptions!.map((x) => <Badge key={x.day} tone={x.kind === "cancel" ? "warn" : "info"}>{x.day.slice(8, 10)}/{x.day.slice(5, 7)} · {x.label}</Badge>)}</div>}
        <ExceptionsModal open={exc} a={a} brand={brand} month={month} canEdit={canEdit} onClose={() => setExc(false)} run={run} /></td>
      <td data-label="Horaire"><div className="row" style={{ flexWrap: "nowrap" }}>
        <Input aria-label={`Début ${brand}`} type="time" value={v.start} disabled={!canEdit} onChange={(e) => setV({ ...v, start: e.target.value })} style={{ width: "7rem" }} />–
        <Input aria-label={`Fin ${brand}`} type="time" value={v.end} disabled={!canEdit} onChange={(e) => setV({ ...v, end: e.target.value })} style={{ width: "7rem" }} /></div>
        <div className="row" style={{ flexWrap: "nowrap", marginTop: "var(--sp-1)" }}><span className="faint">Pause</span>
          <Input aria-label={`Pause ${brand} ${a.start}`} type="number" min={0} max={240} step={5} value={v.break_minutes} disabled={!canEdit} onChange={(e) => setV({ ...v, break_minutes: Math.max(0, Number(e.target.value) || 0) })} style={{ width: "5rem" }} />
          <span className="faint">min</span></div>
        <span className="help" data-testid="counted-hours">{fmtDuration(h.counted)} comptées (présence {fmtDuration(h.presence)}, pause {v.break_minutes} min)</span></td>
      <td data-label="Jours"><Weekdays label={`Jours ${brand} ${a.start}`} value={v.weekdays} disabled={!canEdit} onChange={(w) => setV({ ...v, weekdays: w })} /></td>
      <td data-label="Personnes"><Input aria-label={`Personnes ${brand} ${a.start}`} type="number" min={1} max={50} value={v.headcount} disabled={!canEdit} onChange={(e) => setV({ ...v, headcount: Math.max(1, Number(e.target.value) || 1) })} style={{ width: "5rem" }} /></td>
      <td data-label="Obligatoire"><input type="checkbox" aria-label={`Obligatoire ${brand} ${a.start}`} checked={v.mandatory} disabled={!canEdit} onChange={(e) => setV({ ...v, mandatory: e.target.checked })} /></td>
      <td>{canEdit && <div className="row" style={{ flexWrap: "nowrap" }}>
        <Button size="sm" variant="primary" disabled={!dirty || !v.weekdays.length} onClick={() => run(() => api(`/catalog/animations/${a.id}`, { method: "PATCH", json: { from_month: month, start: v.start, end: v.end, break_minutes: v.break_minutes, weekdays: v.weekdays, headcount: v.headcount, mandatory: v.mandatory } }), `${brand} : modification enregistrée à partir de ${monthLabel(month)}.`)}>Enregistrer</Button>
        <Button size="sm" onClick={() => setExc(true)}>Exceptions{n ? ` (${n})` : ""}</Button>
        <Button size="sm" onClick={() => run(() => api(`/catalog/animations/${a.id}?from_month=${month}`, { method: "DELETE" }), `${brand} ${a.start}–${a.end} arrêté à partir de ${monthLabel(month)}.`)}>Arrêter</Button>
      </div>}{!canEdit && n > 0 && <Button size="sm" onClick={() => setExc(true)}>Exceptions ({n})</Button>}</td>
    </tr>
  );
}

/** Exceptions ponctuelles d'une animation : UNE date annulée, modifiée (horaires, pause, nombre de personnes) ou ajoutée, sans changer le
 *  reste de l'animation. Le serveur contrôle l'effet sur les shifts déjà attribués AVANT d'enregistrer (disponibilités, autorisations, repos,
 *  plafonds, conflits) : rien n'est modifié sans confirmation ; une règle non dérogeable bloque. Chaque exception est inscrite à l'historique. */
function ExceptionsModal({ open, a, brand, month, canEdit, onClose, run }: { open: boolean; a: Animation; brand: string; month: string; canEdit: boolean; onClose: () => void; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  const first = `${month}-01`;
  const last = new Date(Number(month.slice(0, 4)), Number(month.slice(5, 7)), 0).getDate();
  const empty = { day: first, kind: "change" as Exc["kind"], start: a.start, end: a.end, break_minutes: a.break_minutes, headcount: a.headcount, note: "" };
  const [v, setV] = useState(empty);
  const [busy, setBusy] = useState(false); const [err2, setErr2] = useState("");
  const [problem, setProblem] = useState<{ d: AssignDetail; retry: (reason: string) => Promise<void> } | null>(null);
  const [reason, setReason] = useState("");
  useEffect(() => { if (open) { setV(empty); setProblem(null); setErr2(""); setReason(""); } }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const wd = (iso: string) => (new Date(`${iso}T12:00:00`).getDay() + 6) % 7;
  const usual = a.weekdays.includes(wd(v.day));
  const h = shiftMinutes(v.start, v.end, v.break_minutes);
  const label = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString("fr-CH", { weekday: "long", day: "numeric", month: "long" });
  async function send(f: (force: boolean, reason: string) => Promise<unknown>, ok: string) {
    setBusy(true); setErr2("");
    try { await f(false, ""); setProblem(null); await run(async () => undefined, ok); }
    catch (e) {
      const d = parseDetail(e);
      if (d && d.issues) setProblem({ d, retry: async (r) => { setBusy(true); try { await f(true, r); setProblem(null); await run(async () => undefined, ok); } catch (x) { setErr2(err(x)); } finally { setBusy(false); } } });
      else setErr2(err(e));
    } finally { setBusy(false); }
  }
  const save = () => {
    const body = v.kind === "cancel" ? { kind: "cancel", note: v.note || null } : { kind: v.kind, start: v.start, end: v.end, break_minutes: v.break_minutes, headcount: v.headcount, note: v.note || null };
    void send((force, r) => api(`/catalog/animations/${a.id}/exceptions/${v.day}`, { method: "PUT", json: { ...body, force, reason: r || null } }),
      `${brand} — ${label(v.day)} : exception enregistrée (les autres jours ne changent pas).`);
  };
  const remove = (day: string) => void send((force, r) => api(`/catalog/animations/${a.id}/exceptions/${day}?force=${force}${r ? `&reason=${encodeURIComponent(r)}` : ""}`, { method: "DELETE" }),
    `${brand} — ${label(day)} : retour à l'animation habituelle.`);
  const kinds: [Exc["kind"], string][] = usual ? [["change", "Modifier ce jour-là"], ["cancel", "Annuler ce jour-là"]] : [["add", "Journée exceptionnelle"]];
  useEffect(() => { if (!kinds.some(([k]) => k === v.kind)) setV((x) => ({ ...x, kind: kinds[0][0] })); }, [usual]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Modal open={open} onClose={() => !busy && onClose()} title={`Exceptions ponctuelles — ${brand}`}
      description={`Habituellement ${a.start}–${a.end}, pause ${a.break_minutes} min, ${a.headcount} personne(s). Une exception ne change que la date choisie.`}>
      <div className="stack" data-testid="animation-exceptions">
        {(a.exceptions?.length ?? 0) === 0 ? <p className="muted">Aucune exception en {monthLabel(month)}.</p> : (
          <ul className="stack" style={{ listStyle: "none", margin: 0, padding: 0, gap: "var(--sp-1)" }} aria-label="Exceptions du mois">{a.exceptions!.map((x) => (
            <li key={x.day} className="row spread"><span><strong>{label(x.day)}</strong> · <Badge tone={x.kind === "cancel" ? "warn" : "info"}>{x.label}</Badge>
              {x.kind !== "cancel" && <span className="faint"> {x.start}–{x.end}, pause {x.break_minutes} min{x.headcount ? `, ${x.headcount} personne(s)` : ""} · {fmtDuration(x.effective_minutes ?? 0)} comptées</span>}
              {x.note && <span className="faint"> — {x.note}</span>}</span>
              {canEdit && <Button size="sm" variant="ghost" disabled={busy} onClick={() => remove(x.day)} aria-label={`Retirer l'exception du ${label(x.day)}`}>Retirer</Button>}</li>))}</ul>)}
        {canEdit && !problem && (
          <fieldset className="sheet-section"><legend className="h2">Nouvelle exception</legend>
            <div className="row" style={{ alignItems: "flex-end" }}>
              <Field label="Date">{(p) => <Input {...p} type="date" min={first} max={`${month}-${String(last).padStart(2, "0")}`} value={v.day} onChange={(e) => setV({ ...v, day: e.target.value || first })} />}</Field>
              <Field label="Type d'exception">{(p) => <Select {...p} value={v.kind} onChange={(e) => setV({ ...v, kind: e.target.value as Exc["kind"] })}>{kinds.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select>}</Field>
            </div>
            <p className="help">{label(v.day)} : {usual ? "jour habituel de l'animation" : "l'animation ne fonctionne pas ce jour-là d'habitude"}.</p>
            {v.kind !== "cancel" && <>
              <div className="row" style={{ alignItems: "flex-end" }}>
                <Field label="Début">{(p) => <Input {...p} type="time" value={v.start} onChange={(e) => setV({ ...v, start: e.target.value })} />}</Field>
                <Field label="Fin">{(p) => <Input {...p} type="time" value={v.end} onChange={(e) => setV({ ...v, end: e.target.value })} />}</Field>
                <Field label="Pause (min)">{(p) => <Input {...p} type="number" min={0} max={240} value={v.break_minutes} onChange={(e) => setV({ ...v, break_minutes: Math.max(0, Number(e.target.value) || 0) })} style={{ width: "6rem" }} />}</Field>
                <Field label="Personnes ce jour-là">{(p) => <Input {...p} type="number" min={1} max={50} value={v.headcount} onChange={(e) => setV({ ...v, headcount: Math.max(1, Number(e.target.value) || 1) })} style={{ width: "6rem" }} />}</Field>
              </div>
              <DayLength start={v.start} end={v.end} brk={v.break_minutes} onEnd={(end) => setV({ ...v, end })} />
              <span className="help" data-testid="exception-hours">{fmtDuration(h.counted)} comptées ce jour-là</span>
            </>}
            <Field label="Motif (visible dans l'historique)">{(p) => <Input {...p} value={v.note} maxLength={200} onChange={(e) => setV({ ...v, note: e.target.value })} placeholder="ex. inventaire, fermeture du magasin" />}</Field>
            {err2 && <Callout kind="bad">{err2}</Callout>}
            <div className="row modal-actions"><Button onClick={onClose} disabled={busy}>Fermer</Button><Button variant="primary" onClick={save} disabled={busy} aria-busy={busy}>Enregistrer l&apos;exception</Button></div>
          </fieldset>)}
        {problem && <RuleAlert d={problem.d} reason={reason} setReason={setReason} busy={busy} error={err2} onCancel={() => { setProblem(null); setErr2(""); }} onConfirm={() => void problem.retry(reason)} />}
        {!canEdit && <div className="row modal-actions"><Button onClick={onClose}>Fermer</Button></div>}
      </div>
    </Modal>
  );
}

/** Durée de la journée : 8 h par défaut, adaptable à 7 ou 6 h ; la fin est calculée d'après le début et la pause (non rémunérée).
 *  Présence, pause et heures comptées sont affichées : ce sont les heures retenues partout (planning, compteurs, plafonds, budgets). */
function DayLength({ start, end, brk, onEnd }: { start: string; end: string; brk: number; onEnd: (end: string) => void }) {
  const h = shiftMinutes(start, end, brk);
  return (
    <div className="row" role="group" aria-label="Durée de la journée" data-testid="day-length">
      <span className="label" style={{ margin: 0 }}>Journée de</span>
      {[8, 7, 6].map((n) => <Button key={n} size="sm" variant={h.counted === n * 60 ? "primary" : "ghost"} aria-pressed={h.counted === n * 60} onClick={() => onEnd(endFor(start, n, brk))}>{n} h</Button>)}
      <span className="help">Présence {fmtDuration(h.presence)} · pause {brk} min non comptée · <strong>{fmtDuration(h.counted)} comptées</strong></span>
    </div>
  );
}

function NewAnimation({ site, brands, month, onCancel, onDone, run }: { site: SiteRow; brands: BrandRow[]; month: string; onCancel: () => void; onDone: () => void; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  // marques associées à ce site d'abord ; durée type de la marque proposée (travail + pause = présence), modifiable
  const ordered = [...brands].sort((x, y) => Number((y.sites ?? []).includes(site.code)) - Number((x.sites ?? []).includes(site.code)));
  const typed = (b: BrandRow | undefined, start: string) => ({ break_minutes: b?.shift_break_minutes ?? 60, end: endFor(start, (b?.work_minutes ?? 480) / 60, b?.shift_break_minutes ?? 60) });
  const [v, setV] = useState(() => ({ brand_code: ordered[0]?.code ?? "", start: "09:00", ...typed(ordered[0], "09:00"), weekdays: [0, 1, 2, 3, 4, 5, 6], headcount: 1, mandatory: true }));
  return (
    <form className="surface-2 stack" style={{ padding: "var(--sp-4)" }} aria-label={`Nouvelle animation — ${site.name}`}
      onSubmit={(e) => { e.preventDefault(); void run(() => api("/catalog/animations", { method: "POST", json: { site_code: site.code, ...v, from_month: month } }), `Animation ajoutée sur ${site.name} à partir de ${monthLabel(month)}.`).then(onDone); }}>
      <div className="row" style={{ alignItems: "flex-end" }}>
        <Field label="Marque">{(p) => <Select {...p} value={v.brand_code} onChange={(e) => setV({ ...v, brand_code: e.target.value, ...typed(brands.find((b) => b.code === e.target.value), v.start) })}>{ordered.map((b) => <option key={b.code} value={b.code}>{b.name}{(b.sites ?? []).includes(site.code) ? "" : " (non associée à ce site)"}</option>)}</Select>}</Field>
        <Field label="Début">{(p) => <Input {...p} type="time" value={v.start} onChange={(e) => setV({ ...v, start: e.target.value })} />}</Field>
        <Field label="Fin">{(p) => <Input {...p} type="time" value={v.end} onChange={(e) => setV({ ...v, end: e.target.value })} />}</Field>
        <Field label="Pause (min)">{(p) => <Input {...p} type="number" min={0} max={240} value={v.break_minutes} onChange={(e) => setV({ ...v, break_minutes: Number(e.target.value) || 0 })} style={{ width: "6rem" }} />}</Field>
        <Field label="Personnes nécessaires">{(p) => <Input {...p} type="number" min={1} max={50} value={v.headcount} onChange={(e) => setV({ ...v, headcount: Math.max(1, Number(e.target.value) || 1) })} style={{ width: "6rem" }} />}</Field>
      </div>
      <DayLength start={v.start} end={v.end} brk={v.break_minutes} onEnd={(end) => setV({ ...v, end })} />
      <div><p className="label">Jours d&apos;activité <span className="faint">(du lundi au dimanche par défaut, décochez les jours sans besoin)</span></p><Weekdays label="Jours d'activité" value={v.weekdays} onChange={(w) => setV({ ...v, weekdays: w })} /></div>
      <label className="row"><input type="checkbox" checked={v.mandatory} onChange={(e) => setV({ ...v, mandatory: e.target.checked })} /> Shift obligatoire <span className="faint">— sinon : optionnel, planifié selon le budget</span></label>
      <div className="row modal-actions"><Button onClick={onCancel}>Annuler</Button><Button type="submit" variant="primary" disabled={!v.brand_code || !v.weekdays.length}>Ajouter l&apos;animation</Button></div>
    </form>
  );
}

/** Collaborateurs de la marque et leur niveau (prioritaire, secondaire, renfort) : même réglage que la fiche du collaborateur
 *  (une seule source). Exemple : Cartier — Sahra prioritaire, Zaki secondaire, Chloé en renfort si nécessaire. */
function AuthorizeModal({ brand, onClose, onDone }: { brand: BrandRow | null; onClose: () => void; onDone: (n: number) => void }) {
  type Member = { id: string; name: string; level: string };
  const team = useApi<{ team: Member[]; others: { id: string; name: string }[] }>(brand ? `/catalog/brands/${encodeURIComponent(brand.code)}/team` : null);
  const [sel, setSel] = useState<string[]>([]); const [level, setLevel] = useState("priority"); const [busy, setBusy] = useState(false); const [e, setE] = useState("");
  const code = brand ? encodeURIComponent(brand.code) : "";
  async function act(f: () => Promise<unknown>) {
    setBusy(true); setE("");
    try { await f(); team.reload(); invalidate(); } catch (x) { setE(err(x)); } finally { setBusy(false); }
  }
  const add = () => act(async () => { const r = await api<{ authorized: string[] }>(`/catalog/brands/${code}/authorize`, { method: "POST", json: { employee_ids: sel, level } }); setSel([]); onDone(r.authorized.length); });
  const LEVELS: [string, string][] = [["priority", "Prioritaire"], ["secondary", "Secondaire"], ["reinforce", "Renfort"]];
  return (
    <Modal open={!!brand} onClose={() => !busy && onClose()} title={brand ? `Collaborateurs et priorités — ${brand.name}` : ""}
      description="Prioritaires d'abord, secondaires ensuite, renfort si nécessaire. Le moteur combine ces niveaux avec les disponibilités, les limites et les besoins des autres marques.">
      {brand && <div className="stack" data-testid="brand-team">
        {!team.data ? <div className="skeleton" style={{ height: "6rem" }} aria-hidden="true" /> : team.data.team.length === 0 ? <p className="muted">Aucun collaborateur autorisé : aucun shift de cette marque ne pourra être attribué.</p> : (
          <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0, gap: "var(--sp-1)" }} aria-label="Collaborateurs autorisés">{team.data.team.map((m) => (
            <li key={m.id} className="row spread"><strong>{m.name}</strong>
              <span className="row" style={{ flexWrap: "nowrap" }}>
                <Select aria-label={`Niveau de ${m.name}`} value={m.level} disabled={busy} onChange={(ev) => act(() => api(`/catalog/brands/${code}/authorize`, { method: "POST", json: { employee_ids: [m.id], level: ev.target.value } }))}>
                  {LEVELS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
                <Button size="sm" variant="ghost" disabled={busy} aria-label={`Retirer ${m.name} de ${brand.name}`} onClick={() => act(() => api(`/catalog/brands/${code}/revoke`, { method: "POST", json: { employee_ids: [m.id] } }))}>Retirer</Button>
              </span></li>))}</ul>)}
        {(team.data?.others.length ?? 0) > 0 && (
          <fieldset className="sheet-section"><legend className="h2">Autoriser d&apos;autres collaborateurs</legend>
            <ul className="check-list" aria-label="Collaborateurs à autoriser">{team.data!.others.map((x) => (
              <li key={x.id}><label className="row"><input type="checkbox" checked={sel.includes(x.id)} onChange={(ev) => setSel(ev.target.checked ? [...sel, x.id] : sel.filter((i) => i !== x.id))} />{x.name}</label></li>))}</ul>
            <div className="row" style={{ alignItems: "flex-end" }}>
              <Field label="Niveau">{(p) => <Select {...p} value={level} onChange={(ev) => setLevel(ev.target.value)}>{LEVELS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>}</Field>
              <Button variant="primary" onClick={add} disabled={busy || !sel.length}>Autoriser {sel.length || ""}</Button>
            </div>
          </fieldset>)}
        {e && <Callout kind="bad">{e}</Callout>}
        <div className="row modal-actions"><Button onClick={onClose} disabled={busy}>Fermer</Button></div>
      </div>}
    </Modal>
  );
}

/** Volumes de base PAR SITE d'une marque présente sur plusieurs sites (ex. Ploom : 720 h GVA3, 480 h GVA9) : préremplis dans chaque NOUVEAU
 *  mois, ajustables mois par mois dans la préparation du mois. Les mois déjà créés ne changent jamais. */
function BaseSiteBudgets({ b, canEdit, run }: { b: BrandRow; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  const sites = [...new Set([...(b.sites ?? []), ...(b.animation_sites ?? []), ...Object.keys(b.base_site_budgets ?? {})])].sort();
  return (
    <div className="stack" style={{ gap: 2, marginTop: "var(--sp-1)" }} data-testid={`base-sites-${b.code}`}>
      <span className="label">Par site</span>
      {sites.map((site) => <BaseSite key={site} b={b} site={site} canEdit={canEdit} run={run} />)}
    </div>
  );
}

function BaseSite({ b, site, canEdit, run }: { b: BrandRow; site: string; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  const cur = b.base_site_budgets?.[site] ?? null;
  const [h, setH] = useState(cur === null ? "" : String(cur / 60));
  useEffect(() => setH(cur === null ? "" : String(cur / 60)), [cur]);
  const commit = () => {
    const v = h.trim();
    if ((v === "" && cur === null) || (v !== "" && Math.round(Number(v) * 60) === cur) || (v !== "" && !(Number(v) >= 0))) return;
    void run(() => api(`/catalog/brands/${encodeURIComponent(b.code)}`, { method: "PATCH", json: { base_site_hours: { [site]: v === "" ? null : Number(v) } } }),
      v === "" ? `Volume de base de ${b.name} à ${site} retiré.` : `Volume de base de ${b.name} à ${site} : ${v} h (nouveaux mois uniquement).`);
  };
  return (
    <span className="row" style={{ flexWrap: "nowrap" }}>
      <Badge>{site}</Badge>
      <Input aria-label={`Volume de base ${b.name} à ${site} (heures par mois)`} type="number" min={0} step={0.5} value={h} disabled={!canEdit} placeholder="—"
        onChange={(e) => setH(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") commit(); }} style={{ width: "6.5rem" }} />
      <span className="faint">h</span>
    </span>
  );
}

/** Co-branding : deux marques animées ensemble sur les mêmes shifts. Réglage mémorisé dans la fiche des DEUX marques, à partir d'un mois
 *  (les mois précédents et les heures déjà imputées ne changent pas). Le shift commun exige une personne autorisée pour les deux marques ;
 *  ses heures sont réparties selon la part choisie, jamais comptées deux fois. */
function CobrandingModal({ brand, brands, month, onClose, onDone }: { brand: BrandRow | null; brands: BrandRow[]; month: string; onClose: () => void; onDone: (msg: string) => void }) {
  const cur = brand?.cobranding;
  const [on, setOn] = useState(false); const [partner, setPartner] = useState(""); const [share, setShare] = useState(50);
  const [busy, setBusy] = useState(false); const [e, setE] = useState("");
  useEffect(() => { setOn(!!cur?.partner); setPartner(cur?.partner ?? ""); setShare(cur?.share ?? 50); setE(""); }, [brand?.code, cur?.partner, cur?.share]);
  if (!brand) return null;
  const options = brands.filter((b) => b.code !== brand.code && !b.archived);
  const pname = options.find((b) => b.code === partner)?.name ?? "";
  const split = (m: number) => fmtDuration(Math.round((m * share) / 100));
  async function save() {
    if (!brand) return;
    setBusy(true); setE("");
    try {
      await api(`/catalog/brands/${encodeURIComponent(brand.code)}/cobranding`, { method: "PUT", json: { from_month: month, partner: on ? partner : null, share } });
      onDone(on ? `Co-branding ${brand.name} + ${pname} (${share} % / ${100 - share} %) à partir de ${monthLabel(month)}.` : `Co-branding de ${brand.name} désactivé à partir de ${monthLabel(month)}.`);
    } catch (x) { setE(err(x)); } finally { setBusy(false); }
  }
  return (
    <Modal open onClose={() => !busy && onClose()} title={`Co-branding — ${brand.name}`}
      description={`Shifts animés avec une marque partenaire, à partir de ${monthLabel(month)}. Les mois précédents et les heures déjà enregistrées ne changent pas.`}>
      <div className="stack" data-testid="cobranding">
        <label className="row"><input type="checkbox" checked={on} onChange={(ev) => setOn(ev.target.checked)} /> Animer {brand.name} avec une marque partenaire</label>
        {on && <>
          <div className="row" style={{ alignItems: "flex-end" }}>
            <Field label="Marque partenaire">{(p) => <Select {...p} value={partner} onChange={(ev) => setPartner(ev.target.value)}><option value="">Choisir…</option>{options.map((b) => <option key={b.code} value={b.code}>{b.name}</option>)}</Select>}</Field>
            <Field label={`Part de ${brand.name} (%)`}>{(p) => <Input {...p} type="number" min={1} max={99} value={share} onChange={(ev) => setShare(Math.min(99, Math.max(1, Number(ev.target.value) || 50)))} style={{ width: "6rem" }} />}</Field>
          </div>
          {partner && <p className="help" data-testid="cobranding-split">Journée de 8 h : {split(480)} {brand.name} + {fmtDuration(480 - Math.round((480 * share) / 100))} {pname}, comptées une seule fois pour la personne. Seuls les collaborateurs autorisés pour les deux marques peuvent tenir ces shifts{cur?.partner === partner && cur.authorized_both !== null ? ` (${cur.authorized_both} aujourd'hui)` : ""}.</p>}
        </>}
        {(cur?.history.length ?? 0) > 0 && <details><summary className="help">Historique</summary>
          <ul className="help" style={{ margin: 0 }}>{cur!.history.map((h) => <li key={h.from}>{h.from <= "2000-12" ? "Depuis toujours" : `À partir de ${monthLabel(h.from)}`} : {h.partner ? `avec ${brands.find((b) => b.code === h.partner)?.name ?? h.partner} (${h.share} %)` : "désactivé"}</li>)}</ul></details>}
        {e && <Callout kind="bad">{e}</Callout>}
        <div className="row modal-actions">
          <Button onClick={onClose} disabled={busy}>Annuler</Button>
          <Button variant="primary" onClick={save} disabled={busy || (on && !partner)} aria-busy={busy}>Enregistrer à partir de {monthLabel(month)}</Button>
        </div>
      </div>
    </Modal>
  );
}

/** Budget de base d'une marque (heures de travail effectif par mois) : prérempli dans le budget de chaque NOUVEAU mois, ajustable mois par
 *  mois. Le modifier ne change jamais un mois déjà créé. Vide = non renseigné (rien n'est inventé). */
function BaseBudget({ b, canEdit, run }: { b: BrandRow; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  const cur = b.base_budget_minutes ?? null;
  const [h, setH] = useState(cur === null ? "" : String(cur / 60));
  useEffect(() => setH(cur === null ? "" : String(cur / 60)), [cur]);
  const commit = () => {
    const v = h.trim();
    if (v === "" && cur !== null) void run(() => api(`/catalog/brands/${encodeURIComponent(b.code)}`, { method: "PATCH", json: { clear_base_budget: true } }), `Budget de base de ${b.name} retiré.`);
    else if (v !== "" && Number(v) >= 0 && Math.round(Number(v) * 60) !== cur)
      void run(() => api(`/catalog/brands/${encodeURIComponent(b.code)}`, { method: "PATCH", json: { base_budget_hours: Number(v) } }), `Budget de base de ${b.name} : ${v} h (nouveaux mois uniquement).`);
  };
  return (
    <span className="row" style={{ flexWrap: "nowrap" }}>
      <Input aria-label={`Budget de base ${b.name} (heures par mois)`} type="number" min={0} step={0.5} value={h} disabled={!canEdit} placeholder="Non renseigné"
        onChange={(e) => setH(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") commit(); }} style={{ width: "7.5rem" }} />
      <span className="faint">h</span>
    </span>
  );
}
