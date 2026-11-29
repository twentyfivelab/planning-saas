"use client";
import { useEffect, useState } from "react";
import { Badge, Button, Callout, Card, EmptyState, Field, Input, Select } from "@/components/ui/primitives";
import { Modal } from "@/components/ui/Modal";
import { useToast } from "@/components/ui/Toast";
import { useApi } from "@/components/hooks";
import { api } from "@/lib/api";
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
type BrandRow = { code: string; name: string; group_code: string | null; archived: boolean; archived_from: string | null; authorized_employees: number; base_budget_minutes?: number | null; cobranding?: Cobranding; base_site_budgets?: Record<string, number>; sites?: string[] };
type Catalog = { month: string | null; sites: SiteRow[]; brands: BrandRow[] };
const DOW = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];

const err = (e: unknown) => (e instanceof Error ? e.message : "Opération impossible");

/**
 * Sites, marques et animations (marque + site + horaire + jours + nombre de personnes). Les codes sont stables : renommer ne change que
 * le nom affiché. Toute modification s'applique À PARTIR du mois choisi ; les mois précédents gardent leur configuration.
 */
export function SitesEditor({ month, canEdit }: { month: string; canEdit: boolean }) {
  const toast = useToast();
  const cat = useApi<Catalog>(`/catalog?month=${month}`);
  const [siteName, setSiteName] = useState(""); const [brandName, setBrandName] = useState(""); const [brandGroup, setBrandGroup] = useState("");
  const [auth, setAuth] = useState<BrandRow | null>(null);
  const [co, setCo] = useState<BrandRow | null>(null);
  const [added, setAdded] = useState<Added | null>(null); // nouvelle marque : proposer son intégration aux plannings existants
  const groups = [...new Set((cat.data?.brands ?? []).map((b) => b.group_code).filter(Boolean))] as string[];
  const done = (msg: string) => { toast.push(msg, "ok"); cat.reload(); invalidate(); };
  async function run(f: () => Promise<unknown>, msg: string) { try { await f(); done(msg); } catch (e) { toast.push(err(e), "bad"); } }

  return (
    <div className="stack">
      <Callout kind="info" title={`Modifications à partir de ${monthLabel(month)}`}>Les horaires, jours et besoins modifiés ici s&apos;appliquent à partir de {monthLabel(month)}. Les mois précédents conservent leur configuration et leurs affectations ; renommer un site ou une marque ne change que le nom affiché.</Callout>
      {canEdit && (
        <div className="grid-2">
          <Card title="Ajouter un site">
            <form className="row" style={{ alignItems: "flex-end" }} onSubmit={(e) => { e.preventDefault(); if (siteName.trim()) void run(() => api("/catalog/sites", { method: "POST", json: { name: siteName.trim() } }), `Site « ${siteName.trim()} » créé.`).then(() => setSiteName("")); }}>
              <Field label="Nom du site">{(p) => <Input {...p} value={siteName} onChange={(e) => setSiteName(e.target.value)} placeholder="ex. GVA7" />}</Field>
              <Button type="submit" variant="primary" icon="plus" disabled={!siteName.trim()}>Ajouter le site</Button>
            </form>
          </Card>
          <Card title="Ajouter une marque">
            <form className="row" style={{ alignItems: "flex-end" }} onSubmit={(e) => { e.preventDefault(); if (brandName.trim()) void run(async () => { const b = await api<{ code: string; name: string }>("/catalog/brands", { method: "POST", json: { name: brandName.trim(), group_code: brandGroup || null } }); setAdded({ kind: "brand", code: b.code, name: b.name }); }, `Marque « ${brandName.trim()} » créée.`).then(() => setBrandName("")); }}>
              <Field label="Nom de la marque (ou marque + boutique)">{(p) => <Input {...p} value={brandName} onChange={(e) => setBrandName(e.target.value)} placeholder="ex. Ploom GVA7" />}</Field>
              <Field label="Groupe">{(p) => <Select {...p} value={brandGroup} onChange={(e) => setBrandGroup(e.target.value)}><option value="">Aucun</option>{groups.map((g) => <option key={g} value={g}>{g}</option>)}</Select>}</Field>
              <Button type="submit" variant="primary" icon="plus" disabled={!brandName.trim()}>Ajouter la marque</Button>
            </form>
          </Card>
        </div>
      )}
      {!cat.data ? <div className="skeleton" style={{ height: "12rem" }} aria-hidden="true" /> : (
        <>
          {cat.data.sites.map((s) => <SiteCard key={s.code} site={s} month={month} brands={cat.data!.brands} canEdit={canEdit} run={run} />)}
          <Card title="Marques et collaborateurs autorisés">
            <div className="table-wrap"><table className="table table-cards">
              <thead><tr><th>Marque</th><th>Groupe</th><th>Budget de base (h / mois)</th><th>Collaborateurs autorisés</th><th>Co-branding</th><th>Statut</th><th><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>{cat.data.brands.map((b) => (
                <tr key={b.code}>
                  <td className="cell-main"><span className="row" style={{ flexWrap: "nowrap" }}><i className="dot" style={{ ["--c" as string]: brandColor(b.code) }} /><strong>{b.name}</strong></span></td>
                  <td data-label="Groupe">{b.group_code ?? "—"}</td>
                  <td data-label="Budget de base"><BaseBudget b={b} canEdit={canEdit && !b.archived} run={run} />
                    {((b.sites ?? []).length > 1 || Object.keys(b.base_site_budgets ?? {}).length > 0) && <BaseSiteBudgets b={b} canEdit={canEdit && !b.archived} run={run} />}</td>
                  <td data-label="Autorisés" className="num">{b.authorized_employees}</td>
                  <td data-label="Co-branding">{b.cobranding?.partner ? <Badge tone="info">avec {b.cobranding.partner_name} · {b.cobranding.share} %</Badge> : <span className="faint">—</span>}</td>
                  <td data-label="Statut">{b.archived ? <Badge>Archivée depuis {monthLabel(b.archived_from!.slice(0, 7))}</Badge> : <Badge tone="ok">Active</Badge>}</td>
                  <td>{canEdit && <div className="row" style={{ flexWrap: "nowrap" }}>
                    <Button size="sm" onClick={() => setAuth(b)}>Collaborateurs et priorités</Button>
                    {!b.archived && <Button size="sm" onClick={() => setCo(b)}>Co-branding</Button>}
                    {b.archived ? <Button size="sm" onClick={() => run(() => api(`/catalog/brands/${encodeURIComponent(b.code)}`, { method: "PATCH", json: { archived_from: "" } }), `${b.name} réactivée.`)}>Réactiver</Button>
                      : <Button size="sm" onClick={() => run(() => api(`/catalog/brands/${encodeURIComponent(b.code)}`, { method: "PATCH", json: { archived_from: month } }), `${b.name} archivée à partir de ${monthLabel(month)}.`)}>Archiver</Button>}
                  </div>}</td>
                </tr>))}</tbody>
            </table></div>
          </Card>
        </>
      )}
      <IntegrationModal added={added} onClose={() => setAdded(null)} />
      <CobrandingModal brand={co} brands={cat.data?.brands ?? []} month={month} onClose={() => setCo(null)} onDone={(msg) => { setCo(null); done(msg); }} />
      <AuthorizeModal brand={auth} onClose={() => { setAuth(null); cat.reload(); }} onDone={(n) => done(`${n} collaborateur(s) autorisé(s).`)} />
    </div>
  );
}

function SiteCard({ site, month, brands, canEdit, run }: { site: SiteRow; month: string; brands: BrandRow[]; canEdit: boolean; run: (f: () => Promise<unknown>, msg: string) => Promise<void> }) {
  const [name, setName] = useState(site.name);
  const [adding, setAdding] = useState(false);
  const active = brands.filter((b) => !b.archived);
  return (
    <Card title={site.name} eyebrow={`Site · ${site.code}`} actions={<div className="row">
      {site.archived ? <Badge>Archivé depuis {monthLabel(site.archived_from!.slice(0, 7))}</Badge> : <Badge tone="ok">Actif</Badge>}
      {canEdit && (site.archived ? <Button size="sm" onClick={() => run(() => api(`/catalog/sites/${encodeURIComponent(site.code)}`, { method: "PATCH", json: { archived_from: "" } }), `${site.name} réactivé.`)}>Réactiver</Button>
        : <Button size="sm" onClick={() => run(() => api(`/catalog/sites/${encodeURIComponent(site.code)}`, { method: "PATCH", json: { archived_from: month } }), `${site.name} archivé à partir de ${monthLabel(month)} (les mois précédents restent intacts).`)}>Archiver à partir de {monthLabel(month)}</Button>)}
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
  const [v, setV] = useState({ brand_code: brands[0]?.code ?? "", start: "09:00", end: "18:00", break_minutes: 60, weekdays: [0, 1, 2, 3, 4, 5, 6], headcount: 1, mandatory: true });
  return (
    <form className="surface-2 stack" style={{ padding: "var(--sp-4)" }} aria-label={`Nouvelle animation — ${site.name}`}
      onSubmit={(e) => { e.preventDefault(); void run(() => api("/catalog/animations", { method: "POST", json: { site_code: site.code, ...v, from_month: month } }), `Animation ajoutée sur ${site.name} à partir de ${monthLabel(month)}.`).then(onDone); }}>
      <div className="row" style={{ alignItems: "flex-end" }}>
        <Field label="Marque">{(p) => <Select {...p} value={v.brand_code} onChange={(e) => setV({ ...v, brand_code: e.target.value })}>{brands.map((b) => <option key={b.code} value={b.code}>{b.name}</option>)}</Select>}</Field>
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
  const sites = [...new Set([...(b.sites ?? []), ...Object.keys(b.base_site_budgets ?? {})])].sort();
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
