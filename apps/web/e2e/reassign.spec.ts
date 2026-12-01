import { expect, test, type Locator, type Page } from "@playwright/test";

// Prérequis : pile lancée + comptes de démo (E2E_EMAIL / E2E_PASSWORD). Les tests restaurent l'état initial.
test.skip(!process.env.E2E_EMAIL, "E2E_EMAIL non défini");
const API = process.env.API_URL ?? "http://localhost:8000";
test.describe.configure({ mode: "serial" });

type A = { assignment_id: string; slot_key: string; day: string; site: string; start: string; end: string; employee_id: string; employee: string };
let target: A; let other: { id: string; name: string }; let periodId = "";

async function schedule(page: Page): Promise<A[]> {
  const r = await page.request.get(`${API}/periods/${periodId}/schedule`);
  return (await r.json()).assignments as A[];
}
const owner = async (page: Page) => (await schedule(page)).find((a) => a.assignment_id === target.assignment_id)!.employee_id;
async function force(page: Page, empId: string) {
  const me = await (await page.request.get(`${API}/auth/me`)).json();
  await page.request.put(`${API}/assignments/${target.assignment_id}`, { data: { employee_id: empId, force: true, reason: "remise en l'état e2e" }, headers: { "X-CSRF-Token": me.csrf_token } });
}

/** Repos de 11 h respecté avec les shifts de la veille et du lendemain si `id` prenait le shift visé (sinon une dérogation est demandée, à juste titre). */
function restOk(all: A[], id: string) {
  const at = (day: string, hm: string, plus = 0) => new Date(`${day}T${hm.slice(0, 5)}:00Z`).getTime() + plus * 86400000;
  return all.filter((x) => x.employee_id === id && x.day !== target.day).every((x) => at(x.day, x.end, x.end < x.start ? 1 : 0) + 11 * 3600000 <= at(target.day, target.start)
    || at(target.day, target.end) + 11 * 3600000 <= at(x.day, x.start));
}

// vue « Jour » et dates relatives : parcours écrits pour le 17/11/2026 (données de démonstration) ; horloge du navigateur fixée à cette date
test.beforeEach(async ({ page }) => { await page.clock.setFixedTime(new Date("2026-11-17T10:00:00+01:00")); });

/** Le serveur lui-même ne signale AUCUNE alerte si `id` prend le shift visé (même contrôle qu'à l'enregistrement). */
async function clean(page: Page, id: string): Promise<boolean> {
  const r = await page.request.get(`${API}/periods/${periodId}/day-shifts?day=${target.day}&employee_id=${id}`);
  const rows = (await r.json()).shifts as { shift_id: string; slot_key: string; issues: unknown[] }[];
  const row = rows.find((x) => x.slot_key === target.slot_key);
  return !!row && row.issues.length === 0;
}

test.beforeAll(async ({ browser }) => {
  const ctx = await browser.newContext({ storageState: "e2e/.auth/state.json" });
  const page = await ctx.newPage();
  periodId = (await (await page.request.get(`${API}/periods`)).json()).find((p: { start_date: string }) => p.start_date === "2026-11-01").id;
  const all = await schedule(page);
  target = all.find((a) => a.day === "2026-11-02" && a.site === "GVA3" && a.start.startsWith("06:00"))!;
  const emps = (await (await page.request.get(`${API}/employees`)).json()) as { id: string; name: string }[];
  // remplaçant autorisé, libre ce jour-là et avec de la marge sous le plafond mensuel de 176 h (sinon le remplacement est refusé, à juste titre)
  const used = (id: string) => all.filter((a) => a.employee_id === id).reduce((s, a) => s + ((a as unknown as { effective_minutes: number }).effective_minutes ?? 0), 0);
  const eff = (target as unknown as { effective_minutes: number }).effective_minutes ?? 480;
  const pre = emps.filter((e) => e.id !== target.employee_id && !(e as unknown as { deleted_at?: string | null }).deleted_at && (e as unknown as { brands: Record<string, string> }).brands["Ploom GVA3"]
    && !all.some((a) => a.employee_id === e.id && a.day === target.day) && used(e.id) + eff <= 176 * 60 && restOk(all, e.id));
  for (const e of pre) if (await clean(page, e.id)) { other = e; break; } // aucune alerte côté serveur : le remplacement direct est possible
  expect(other, "un remplaçant sans aucune alerte pour ce shift").toBeTruthy();
  await ctx.close();
});
test.afterEach(async ({ page }) => { if ((await owner(page)) !== target.employee_id) await force(page, target.employee_id); });

async function openDay(page: Page): Promise<Locator> {
  await page.goto("/planning");
  await page.getByRole("tab", { name: "Jour", exact: true }).click();
  // en-tête de la vue « Jour » (annoncé aux lecteurs d'écran) ; d'autres panneaux peuvent citer la même date
  await expect(page.locator('strong[aria-live="polite"]').filter({ hasText: /^Lun 2 nov\.$/ })).toBeVisible();
  return page.getByLabel(`Collaborateur pour GVA3 06:00–15:00`);
}
const dialog = (page: Page) => page.getByRole("dialog", { name: "Confirmer le remplacement ?" });
async function pick(page: Page) { const sel = await openDay(page); await sel.selectOption(other.id); return sel; }

test("1. choisir un autre collaborateur n'enregistre rien et ouvre la confirmation complète", async ({ page }) => {
  const sel = await pick(page);
  const d = dialog(page);
  await expect(d).toBeVisible();
  for (const t of [target.employee, other.name, "Lundi 2 novembre 2026", "06h00 à 15h00", "GVA3", "Ploom GVA3", "8 h", "Confirmer le remplacement"]) await expect(d).toContainText(t);
  expect(await owner(page)).toBe(target.employee_id);
  await expect(sel).toHaveValue(target.employee_id); // le sélecteur n'a pas changé
});

test("2. Annuler conserve l'affectation", async ({ page }) => {
  await pick(page);
  await dialog(page).getByRole("button", { name: "Annuler", exact: true }).click();
  await expect(dialog(page)).toBeHidden();
  expect(await owner(page)).toBe(target.employee_id);
});

test("3. Échap annule", async ({ page }) => {
  await pick(page);
  await expect(dialog(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog(page)).toBeHidden();
  expect(await owner(page)).toBe(target.employee_id);
});

test("4. cliquer à l'extérieur ne valide pas", async ({ page }) => {
  await pick(page);
  await expect(dialog(page)).toBeVisible();
  await page.mouse.click(4, 4);
  await expect(dialog(page)).toBeHidden();
  expect(await owner(page)).toBe(target.employee_id);
});

test("5. Confirmer applique la modification et propose d'annuler", async ({ page }) => {
  await pick(page);
  await dialog(page).getByRole("button", { name: "Confirmer le remplacement" }).click();
  await expect(dialog(page)).toBeHidden();
  await expect(page.getByText(/Shift réaffecté à/)).toBeVisible();
  await expect(page.getByRole("region", { name: "Notifications" }).getByRole("button", { name: "Annuler" })).toBeVisible();
  expect(await owner(page)).toBe(other.id);
});

test("8. l'action « Annuler » de la notification restaure l'affectation précédente", async ({ page }) => {
  await pick(page);
  await dialog(page).getByRole("button", { name: "Confirmer le remplacement" }).click();
  await expect(page.getByText(/Shift réaffecté à/)).toBeVisible();
  expect(await owner(page)).toBe(other.id);
  await page.getByRole("region", { name: "Notifications" }).getByRole("button", { name: "Annuler" }).click();
  // soit restauré directement, soit (si le retour déclenche une alerte) la confirmation habituelle s'ouvre avec les alertes
  const done = page.getByText(/Modification annulée/), ask = dialog(page).getByRole("alertdialog");
  await expect(done.or(ask).first()).toBeVisible();
  if (await ask.isVisible()) {
    const motive = ask.getByLabel(/Motif de la dérogation/);
    if (await motive.isVisible().catch(() => false)) await motive.fill("annulation e2e");
    await ask.getByRole("button", { name: "Accepter quand même" }).click();
  }
  await expect.poll(() => owner(page)).toBe(target.employee_id);
});

test("6. le glisser-déposer demande aussi une confirmation", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 2400 }); // source et cible visibles ensemble : un glisser-déposer natif ne défile pas
  await page.goto("/planning");
  await expect(page.getByRole("region", { name: /Planning général/ })).toBeVisible();
  await expect(page.getByRole("group", { name: "Compteur des dimanches" })).toBeVisible(); // mise en page stable avant de glisser
  const cell = (name: string) => page.locator(`.cal-cell[aria-label="${name}, Lun 2 nov."]`);
  // carte repérée par son texte visible (horaire, marque), comme le voit le manager
  const card = cell(target.employee).locator(".shift").filter({ hasText: "06:00–15:00" }).filter({ hasText: "Ploom GVA3" }).first();
  await card.dragTo(cell(other.name));
  await expect(dialog(page)).toBeVisible();
  await expect(dialog(page)).toContainText(other.name);
  expect(await owner(page)).toBe(target.employee_id); // rien n'est enregistré avant confirmation
  await dialog(page).getByRole("button", { name: "Annuler", exact: true }).click();
  expect(await owner(page)).toBe(target.employee_id);
  await card.dragTo(cell(other.name));
  await dialog(page).getByRole("button", { name: "Confirmer le remplacement" }).click();
  await expect.poll(() => owner(page)).toBe(other.id);
});

test("fiche détaillée : « Réaffecter » passe aussi par la confirmation", async ({ page }) => {
  await page.goto("/planning");
  await page.locator(`.cal-cell[aria-label^="${target.employee}, "]`).locator(".shift").filter({ hasText: "06:00–15:00" }).filter({ hasText: "Ploom GVA3" }).first().click();
  await page.getByLabel("Réaffecter à").selectOption(other.id);
  await page.getByRole("button", { name: "Réaffecter", exact: true }).click();
  await expect(dialog(page)).toBeVisible();
  expect(await owner(page)).toBe(target.employee_id);
  await dialog(page).getByRole("button", { name: "Annuler", exact: true }).click();
  expect(await owner(page)).toBe(target.employee_id);
});

test("7. une erreur de sauvegarde conserve l'ancien collaborateur et s'affiche en français", async ({ page }) => {
  await pick(page);
  await page.route("**/assignments/*", (r) => (r.request().method() === "PUT" ? r.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "Erreur interne" }) }) : r.continue()));
  await dialog(page).getByRole("button", { name: "Confirmer le remplacement" }).click();
  const alert = dialog(page).getByRole("alert");
  await expect(alert).toContainText("n'a pas pu être enregistré");
  await expect(alert).toContainText("conservée");
  await expect(dialog(page)).toBeVisible(); // reste ouverte : réessayer ou annuler
  expect(await owner(page)).toBe(target.employee_id);
  await page.unroute("**/assignments/*");
  await dialog(page).getByRole("button", { name: "Annuler", exact: true }).click();
  expect(await owner(page)).toBe(target.employee_id);
});

test("9a. clavier : focus initial sur Annuler ; Entrée n'y confirme jamais ; Tab puis Entrée confirme", async ({ page }) => {
  await pick(page);
  const cancel = dialog(page).getByRole("button", { name: "Annuler", exact: true });
  await expect(cancel).toBeFocused();
  const confirmBtn = dialog(page).getByRole("button", { name: "Confirmer le remplacement" });
  await expect(async () => { await cancel.focus(); await page.keyboard.press("Tab"); await expect(confirmBtn).toBeFocused({ timeout: 1000 }); }).toPass(); // Tab depuis « Annuler » -> « Confirmer »
  await page.keyboard.press("Shift+Tab");
  await expect(cancel).toBeFocused();
  await page.keyboard.press("Enter"); // Entrée sur « Annuler » = annuler
  await expect(dialog(page)).toBeHidden();
  expect(await owner(page)).toBe(target.employee_id);
  await pick(page);
  await expect(dialog(page).getByRole("button", { name: "Annuler", exact: true })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(dialog(page).getByRole("button", { name: "Confirmer le remplacement" })).toBeFocused();
  await page.keyboard.press("Enter"); // focus explicite sur « Confirmer »
  await expect.poll(() => owner(page)).toBe(other.id);
});

test("9b. mobile : la modale tient dans l'écran, boutons atteignables, annulation et confirmation", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await pick(page);
  const d = dialog(page);
  await expect(d).toBeVisible();
  const box = (await d.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0); expect(box.x + box.width).toBeLessThanOrEqual(390.5);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  await d.getByRole("button", { name: "Annuler", exact: true }).click();
  expect(await owner(page)).toBe(target.employee_id);
  await pick(page);
  await d.getByRole("button", { name: "Confirmer le remplacement" }).tap().catch(() => d.getByRole("button", { name: "Confirmer le remplacement" }).click());
  await expect.poll(() => owner(page)).toBe(other.id);
});

test("9. remplaçant déjà affecté ce jour-là : rien sans choix, « Déplacer » libère son shift (jamais deux affectations)", async ({ page }) => {
  const all = await schedule(page);
  const emps = (await (await page.request.get(`${API}/employees`)).json()) as { id: string; name: string; brands: Record<string, string>; deleted_at?: string | null }[];
  const mine = (id: string) => all.filter((a) => a.employee_id === id);
  // collègue dont le SEUL obstacle est d'être déjà affecté ce jour-là : repos de 11 h respecté avec la veille et le lendemain, plafond non dépassé
  const at = (day: string, hm: string, plus = 0) => new Date(`${day}T${hm.slice(0, 5)}:00Z`).getTime() + plus * 86400000;
  const restOk = (id: string) => mine(id).every((x) => x.day === target.day
    || (at(x.day, x.end, x.end < x.start ? 1 : 0) + 11 * 3600000 <= at(target.day, target.start)) || (at(target.day, target.end) + 11 * 3600000 <= at(x.day, x.start)));
  const minutes = (id: string) => mine(id).reduce((t, x) => t + ((x as unknown as { effective_minutes: number }).effective_minutes ?? 0), 0);
  const busy = emps.find((e) => e.id !== target.employee_id && !e.deleted_at && e.brands["Ploom GVA3"] && mine(e.id).filter((a) => a.day === target.day).length === 1
    && !(mine(e.id).find((a) => a.day === target.day) as unknown as { locked: boolean }).locked && restOk(e.id) && minutes(e.id) <= 176 * 60);
  test.skip(!busy, "aucun collègue autorisé déjà affecté ce jour-là");
  const held = mine(busy!.id).find((a) => a.day === target.day)! as A & { shift_id: string };
  const H = { "X-CSRF-Token": (await (await page.request.get(`${API}/auth/me`)).json()).csrf_token };
  try {
    const sel = await openDay(page); await sel.selectOption(busy!.id);
    await dialog(page).getByRole("button", { name: "Confirmer le remplacement" }).click();
    await expect(dialog(page).getByTestId("move-consequence")).toContainText("non couvert");
    expect(await owner(page)).toBe(target.employee_id); // rien n'est enregistré avant le choix
    await dialog(page).getByRole("button", { name: `Déplacer ${busy!.name}` }).click();
    await expect(page.getByText(/maintenant non couvert, à pourvoir/)).toBeVisible();
    await expect.poll(() => owner(page)).toBe(busy!.id);
    const after = await schedule(page);
    expect(after.filter((a) => a.employee_id === busy!.id && a.day === target.day)).toHaveLength(1); // une seule affectation ce jour-là
    expect(after.some((a) => a.assignment_id === held.assignment_id)).toBe(false); // son ancien shift est libéré, le besoin reste à pourvoir
  } finally {
    await force(page, target.employee_id);
    if (!(await schedule(page)).some((a) => a.employee_id === busy!.id && a.day === target.day))
      await page.request.post(`${API}/periods/${periodId}/manual-assign`, { headers: H, data: { employee_id: busy!.id, shift_id: held.shift_id, force: true, reason: "remise en l'état e2e" } });
  }
});
