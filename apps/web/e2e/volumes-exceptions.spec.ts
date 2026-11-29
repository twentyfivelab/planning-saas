import { expect, test, type Page } from "@playwright/test";
import { API, getJson } from "./api";

// Volumes mensuels par site d'une même marque, exceptions ponctuelles sur une animation, contrôle AVANT enregistrement d'un changement
// d'horaire. Données fictives ; mois d'avril 2027 réservé à ces essais (aucun autre test n'y touche) ; novembre 2026 laissé inchangé.
test.skip(!process.env.E2E_EMAIL, "E2E_EMAIL non défini");
test.describe.configure({ mode: "serial" });
const BRAND = "Marque multi-sites e2e";
const j = (page: Page, path: string) => getJson(page, path);
const csrf = async (page: Page) => (await j(page, "/auth/me")).csrf_token as string;

test.beforeAll(async ({ browser }) => {
  const ctx = await browser.newContext({ storageState: "e2e/.auth/state.json" });
  const page = await ctx.newPage();
  const H = { "X-CSRF-Token": await csrf(page) };
  const cat = await j(page, "/catalog?month=2027-04");
  if (!cat.brands.some((b: { code: string }) => b.code === BRAND)) {
    expect((await page.request.post(`${API}/catalog/brands`, { headers: H, data: { name: BRAND } })).ok()).toBe(true);
  }
  const sites = cat.sites.filter((s: { animations: { brands: { code: string }[] }[] }) => s.animations.some((a) => a.brands.some((b) => b.code === BRAND)));
  for (const site of ["GVA3", "GVA9"]) {
    if (sites.some((s: { code: string }) => s.code === site)) continue;
    const r = await page.request.post(`${API}/catalog/animations`, { headers: H, data: { site_code: site, brand_code: BRAND, start: "09:00", end: "18:00", weekdays: [0, 1, 2, 3, 4, 5, 6],
      headcount: 1, mandatory: false, from_month: "2027-04" } });
    expect(r.ok(), await r.text()).toBe(true);
  }
  await page.request.post(`${API}/periods/ensure`, { headers: H, data: { year: 2027, month: 4 } });
  await ctx.close();
});

async function openAprilBrands(page: Page) {
  await page.goto("/plannings/new"); await page.waitForLoadState("networkidle");
  await page.getByLabel("Année", { exact: true }).selectOption("2027");
  await page.getByLabel("Mois", { exact: true }).selectOption("4");
  const go = page.getByRole("button", { name: /Créer le planning de Avril 2027 et continuer|Modifier ses paramètres|Reprendre le brouillon/ });
  await go.first().click();
  await page.getByRole("list", { name: "Étapes de création" }).getByRole("button", { name: /Marques et sites$/ }).click();
  await expect(page.getByRole("table", { name: "Marques du mois" })).toBeVisible();
}

test("volumes par site : saisis dans la préparation du mois, suivis séparément, total sans double compte", async ({ page }) => {
  await openAprilBrands(page);
  const box = page.getByTestId(`site-volumes-${BRAND}`);
  await expect(box).toBeVisible();
  for (const [site, h] of [["GVA3", "72"], ["GVA9", "48"]] as const) {
    const input = box.getByLabel(`Volume ${BRAND} à ${site} (heures)`);
    await input.fill(h); await input.blur();
  }
  const pid = ((await j(page, "/periods")) as { id: string; start_date: string }[]).find((p) => p.start_date === "2027-04-01")!.id;
  await expect.poll(async () => {
    const b = ((await j(page, `/periods/${pid}/brands`)) as { code: string; site_budgets: { site: string; budget_minutes: number | null }[]; volume_minutes: number | null }[]).find((x) => x.code === BRAND)!;
    return [b.site_budgets.map((x) => `${x.site}:${x.budget_minutes}`).join(","), b.volume_minutes];
  }).toEqual(["GVA3:4320,GVA9:2880", 7200]);
  await expect(box).toContainText("Volume du mois : 120 h (somme des sites)");
});

test("exception ponctuelle : une date modifiée (journée de 6 h) puis retirée, le reste de l'animation inchangé", async ({ page }) => {
  await openAprilBrands(page);
  await page.getByRole("button", { name: "Ajouter ou modifier des sites et marques" }).click();
  const editor = page.getByRole("dialog", { name: "Sites et marques" });
  const row = editor.getByRole("row").filter({ hasText: BRAND }).filter({ has: page.getByLabel(`Début ${BRAND}`) }).first();
  await row.getByRole("button", { name: /^Exceptions/ }).click();
  const dlg = page.getByRole("dialog", { name: `Exceptions ponctuelles — ${BRAND}` });
  await dlg.getByLabel("Date").fill("2027-04-07");
  await expect(dlg.getByLabel("Type d'exception")).toHaveValue("change");
  await dlg.getByRole("group", { name: "Durée de la journée" }).getByRole("button", { name: "6 h" }).click();
  await expect(dlg.getByTestId("exception-hours")).toContainText("6 h comptées");
  await dlg.getByLabel("Motif (visible dans l'historique)").fill("Inventaire e2e");
  await dlg.getByRole("button", { name: "Enregistrer l'exception" }).click();
  await expect(page.getByText(/exception enregistrée \(les autres jours ne changent pas\)/)).toBeVisible();
  const anim = async () => ((await j(page, "/catalog?month=2027-04")).sites as { code: string; animations: { id: string; start: string; end: string; brands: { code: string }[]; exceptions: { day: string; end: string; note: string }[] }[] }[])
    .find((s) => s.code === "GVA3")!.animations.find((a) => a.brands.some((b) => b.code === BRAND))!;
  await expect.poll(async () => (await anim()).exceptions.map((x) => `${x.day} ${x.end} ${x.note}`)).toEqual(["2027-04-07 16:00 Inventaire e2e"]);
  expect([(await anim()).start, (await anim()).end]).toEqual(["09:00", "18:00"]); // l'animation elle-même ne change pas
  await page.getByRole("button", { name: /^Retirer l'exception du/ }).first().click();
  await expect(page.getByText(/retour à l'animation habituelle/)).toBeVisible();
  await expect.poll(async () => (await anim()).exceptions.length).toBe(0);
});

test("exception sur un jour déjà attribué : conséquences affichées AVANT l'enregistrement, « Annuler » ne change rien", async ({ page }) => {
  const nov = ((await j(page, "/periods")) as { id: string; start_date: string }[]).find((p) => p.start_date === "2026-11-01")!.id;
  const before = (await j(page, `/periods/${nov}/schedule`)).assignments as { assignment_id: string; slot_key: string; day: string; site: string; employee_id: string; end: string }[];
  const a = before.find((x) => x.site === "GVA3" && x.day === "2026-11-30")!;
  const code = a.slot_key.split("|")[0].split("#")[0];
  const cat = await j(page, "/catalog?month=2026-11");
  const rid = cat.sites.flatMap((s: { animations: { id: string; code: string }[] }) => s.animations).find((x: { code: string }) => x.code === code)!.id;
  const r = await page.request.put(`${API}/catalog/animations/${rid}/exceptions/2026-11-30`, { headers: { "X-CSRF-Token": await csrf(page) }, data: { kind: "cancel", note: "essai" } });
  expect(r.status()).toBe(409);
  const d = (await r.json()).detail;
  expect(d.issues.some((i: { code: string }) => i.code === "SHIFT_CANCELLED")).toBe(true); // la personne qui perdrait son shift est nommée
  const after = (await j(page, `/periods/${nov}/schedule`)).assignments as typeof before;
  expect(after.find((x) => x.assignment_id === a.assignment_id)?.employee_id).toBe(a.employee_id); // rien n'a été modifié
  expect(((await j(page, `/catalog/animations/${rid}/exceptions`)) as unknown[]).length).toBe(0);
});

test("changement d'horaire hors grille : alerte avant l'enregistrement, motif obligatoire pour déroger, « Annuler » ne change rien", async ({ page }) => {
  const nov = ((await j(page, "/periods")) as { id: string; start_date: string }[]).find((p) => p.start_date === "2026-11-01")!.id;
  const rows = (await j(page, `/periods/${nov}/schedule`)).assignments as { assignment_id: string; site: string; day: string; start: string; end: string; locked: boolean; employee: string }[];
  const a = rows.find((x) => x.site === "GVA3" && !x.locked && x.day === "2026-11-16")!;
  await page.goto("/planning"); await page.waitForLoadState("networkidle");
  await page.locator(`[data-assignment="${a.assignment_id}"]`).first().click();
  const slot = page.getByLabel("Horaire autorisé");
  await slot.selectOption("custom");
  await page.getByLabel("Début", { exact: true }).fill("10:15");
  await page.getByLabel("Fin", { exact: true }).fill("17:15");
  await page.getByRole("button", { name: "Modifier l'horaire" }).click();
  const dlg = page.getByRole("dialog", { name: "Changement d'horaire à confirmer" });
  await expect(dlg.getByTestId("rule-alert")).toContainText("Horaires autorisés");
  await expect(dlg.getByRole("button", { name: "Déroger et enregistrer" })).toBeDisabled(); // motif obligatoire
  await dlg.getByRole("button", { name: "Annuler" }).click();
  const now = ((await j(page, `/periods/${nov}/schedule`)).assignments as typeof rows).find((x) => x.assignment_id === a.assignment_id)!;
  expect([now.start, now.end]).toEqual([a.start, a.end]); // rien n'a été enregistré
});
