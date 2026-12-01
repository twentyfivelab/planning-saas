import { expect, test, type Page } from "@playwright/test";
import { getJson } from "./api";

// Onglet « Sites et marques » : sous-onglets, gestion des sites et des marques, fiche d'une marque (durée type, sites associés),
// suppression protégée. Données fictives créées puis supprimées par le test ; les sites existants ne sont jamais modifiés.
test.skip(!process.env.E2E_EMAIL, "E2E_EMAIL non défini");
test.describe.configure({ mode: "serial" });
const j = (page: Page, path: string) => getJson(page, path);
const ID = Date.now().toString(36).slice(-5);
const SITE = `Site essai ${ID}`, SITE2 = `Site essai bis ${ID}`, BRAND = `Marque essai ${ID}`;
type Cat = { sites: { code: string; name: string }[]; brands: { code: string; name: string; work_minutes: number; shift_break_minutes: number; sites: string[] }[] };
const cat = async (page: Page) => (await j(page, "/catalog")) as Cat;
const tab = (page: Page, n: "Sites" | "Marques") => page.getByRole("tablist", { name: "Sites et marques" }).getByRole("tab", { name: new RegExp(`^${n}`) });

async function open(page: Page) {
  await page.goto("/catalog"); await page.waitForLoadState("networkidle");
  await expect(tab(page, "Sites")).toHaveAttribute("aria-selected", "true");
}

test("sous-onglets « Sites » et « Marques » : navigation simple", async ({ page }) => {
  await open(page);
  await expect(page.getByRole("button", { name: "Ajouter le site" })).toBeVisible();
  await expect(page.getByTestId("site-rules")).toBeVisible(); // réglages des sites, dans « Sites »
  await tab(page, "Marques").click();
  await expect(tab(page, "Marques")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("table", { name: "Marques" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Ajouter le site" })).toBeHidden();
});

test("sites : ajout, modification, suppression confirmée", async ({ page }) => {
  await open(page);
  for (const n of [SITE, SITE2]) {
    await page.getByLabel("Nom du site").fill(n); await page.getByRole("button", { name: "Ajouter le site" }).click();
    await expect(page.getByText(`Site « ${n} » créé.`)).toBeVisible();
  }
  const card = page.locator("section", { hasText: SITE2 }).first();
  await card.getByLabel("Nom affiché").fill(`${SITE2} renommé`);
  await card.getByRole("button", { name: "Renommer" }).click();
  await expect(page.getByText(`Site renommé en « ${SITE2} renommé ».`)).toBeVisible();
  await expect.poll(async () => (await cat(page)).sites.some((s) => s.name === `${SITE2} renommé`)).toBe(true);
  await page.locator("section", { hasText: `${SITE2} renommé` }).first().getByRole("button", { name: "Supprimer" }).click();
  const dlg = page.getByTestId("catalog-delete");
  await expect(dlg).toContainText("Aucun historique");
  await dlg.getByRole("button", { name: "Supprimer définitivement…" }).click();
  await expect(dlg).toContainText("irréversible");
  await dlg.getByRole("button", { name: "Oui, supprimer définitivement" }).click();
  await expect(page.getByText(/supprimé, avec 0 animation/)).toBeVisible();
  await expect.poll(async () => (await cat(page)).sites.some((s) => s.name.startsWith(SITE2))).toBe(false);
});

test("site avec historique : suppression refusée et expliquée, l'archivage est proposé (rien n'est modifié en annulant)", async ({ page }) => {
  await open(page);
  const gva3 = page.locator("section", { hasText: "Site · GVA3" }).first();
  await gva3.getByRole("button", { name: "Supprimer" }).click();
  const dlg = page.getByTestId("catalog-delete");
  await expect(dlg).toContainText("Suppression définitive impossible : historique à protéger");
  await expect(dlg).toContainText("shift(s) planifié(s)");
  await expect(dlg.getByRole("button", { name: /Supprimer définitivement/ })).toHaveCount(0);
  await expect(dlg.getByRole("button", { name: "Archiver plutôt" })).toBeVisible();
  await dlg.getByRole("button", { name: "Annuler" }).click();
  expect((await cat(page)).sites.some((s) => s.code === "GVA3")).toBe(true);
});

test("marque : ajout, fiche (8 h + 60 min = 9 h de présence), durée modifiée, sites associés, suppression", async ({ page }) => {
  await open(page);
  await tab(page, "Marques").click();
  await page.getByLabel("Nom de la marque (ou marque + boutique)").fill(BRAND);
  await page.getByRole("button", { name: "Ajouter la marque" }).click();
  await expect(page.getByText(`Marque « ${BRAND} » créée.`)).toBeVisible();
  const later = page.getByTestId("integration-modal").getByRole("button", { name: "Décider plus tard" });
  if (await later.waitFor({ timeout: 4000 }).then(() => true).catch(() => false)) await later.click(); // plannings existants : décider plus tard
  const row = page.getByRole("table", { name: "Marques" }).getByRole("row").filter({ hasText: BRAND });
  await expect(row).toContainText("8 h + 60 min");
  await row.getByRole("button", { name: "Paramètres" }).click();
  const fiche = page.getByTestId("brand-settings");
  // durée par défaut : 8 h de travail + 60 min de pause = 9 h de présence
  await expect(fiche.getByLabel("Durée de travail")).toHaveValue("480");
  await expect(fiche.getByLabel("Durée de pause")).toHaveValue("60");
  await expect(fiche.getByTestId("presence-total")).toHaveText("9 h");
  await expect(fiche.getByTestId("presence-formula")).toContainText("8 h de travail + 60 min de pause = 9 h de présence (ex. 09:00–18:00)");
  // durée modifiée : 7 h 30 + 45 min = 8 h 15
  await fiche.getByLabel("Durée de travail").selectOption("450");
  await fiche.getByLabel("Durée de pause").selectOption("45");
  await expect(fiche.getByTestId("presence-total")).toHaveText("8 h 15");
  await fiche.getByRole("button", { name: "Enregistrer la durée" }).click();
  await expect(page.getByText(/Durée type de .* 7 h 30 \+ 45 min de pause = 8 h 15 de présence/)).toBeVisible();
  await expect.poll(async () => (await cat(page)).brands.find((b) => b.name === BRAND)?.work_minutes).toBe(450);
  // identité
  await fiche.getByLabel("Nom de la marque").fill(`${BRAND} bis`);
  await fiche.getByRole("button", { name: "Enregistrer", exact: true }).click();
  await expect(page.getByText(`Marque « ${BRAND} bis » enregistrée.`)).toBeVisible();
  // sites associés : deux sites existants, puis retrait de l'un (l'association seulement)
  const sites = fiche.getByTestId("brand-sites");
  const siteCode = (await cat(page)).sites.find((s) => s.name === SITE)!.code;
  await sites.getByRole("list", { name: "Sites à associer" }).getByLabel(SITE, { exact: true }).check();
  await sites.getByRole("list", { name: "Sites à associer" }).getByLabel("GVA9", { exact: true }).check();
  await sites.getByRole("button", { name: /^Associer 2/ }).click();
  await expect(page.getByText(/2 site\(s\) associé\(s\)/)).toBeVisible();
  await expect(sites.getByRole("list", { name: /^Sites de / })).toContainText(SITE);
  await expect(sites.getByRole("list", { name: "Sites à associer" }).getByLabel(SITE, { exact: true })).toHaveCount(0); // jamais en double
  await sites.getByRole("button", { name: new RegExp(`^Retirer GVA9 de `) }).click();
  await expect(page.getByText(/GVA9 retiré de/)).toBeVisible();
  await expect.poll(async () => (await cat(page)).brands.find((b) => b.name === `${BRAND} bis`)?.sites).toEqual([siteCode]);
  expect((await cat(page)).sites.some((s) => s.code === "GVA9")).toBe(true); // le site GVA9 existe toujours
  await fiche.getByRole("button", { name: "Fermer" }).click();
  // nouvelle animation : la durée type de la marque est proposée (09:00 + 7 h 30 + 45 min = 17:15, pause 45 min)
  await tab(page, "Sites").click();
  const card = page.locator("section", { hasText: SITE }).filter({ hasNot: page.getByText(`${SITE2}`) }).first();
  await card.getByRole("button", { name: "Ajouter une animation" }).click();
  const form = card.getByRole("form", { name: `Nouvelle animation — ${SITE}` });
  await expect(form.getByLabel("Marque")).toHaveValue((await cat(page)).brands.find((b) => b.name === `${BRAND} bis`)!.code);
  await expect(form.getByLabel("Fin")).toHaveValue("17:15");
  await expect(form.getByLabel("Pause (min)")).toHaveValue("45");
  await form.getByRole("button", { name: "Annuler" }).click();
  // suppression de la marque (aucun historique) : double confirmation
  await tab(page, "Marques").click();
  await page.getByRole("table", { name: "Marques" }).getByRole("row").filter({ hasText: `${BRAND} bis` }).getByRole("button", { name: "Supprimer" }).click();
  const dlg = page.getByTestId("catalog-delete");
  await expect(dlg).toContainText("Aucun historique");
  await expect(dlg).toContainText("1 association(s) à des sites");
  await dlg.getByRole("button", { name: "Supprimer définitivement…" }).click();
  await dlg.getByRole("button", { name: "Oui, supprimer définitivement" }).click();
  await expect(page.getByText(/Marque « .* » supprimée/)).toBeVisible();
  await expect.poll(async () => (await cat(page)).brands.some((b) => b.name.startsWith(BRAND))).toBe(false);
});

test.afterAll(async ({ browser }) => {
  // nettoyage des données d'essai restantes (site principal de l'essai), sans toucher aux autres
  const ctx = await browser.newContext({ storageState: "e2e/.auth/state.json" });
  const page = await ctx.newPage();
  const API = process.env.API_URL ?? "http://localhost:8000";
  const H = { "X-CSRF-Token": (await j(page, "/auth/me")).csrf_token as string };
  const c = await cat(page);
  for (const b of c.brands.filter((x) => x.name.startsWith(BRAND))) await page.request.delete(`${API}/catalog/brands/${encodeURIComponent(b.code)}`, { headers: H });
  for (const s of c.sites.filter((x) => x.name.startsWith(SITE))) await page.request.delete(`${API}/catalog/sites/${encodeURIComponent(s.code)}`, { headers: H });
  await ctx.close();
});

test("« Retirer » ne supprime que l'association ; l'arrêt des animations est une action distincte, avec date d'effet et conséquences", async ({ page }) => {
  const API = process.env.API_URL ?? "http://localhost:8000";
  const H = { "X-CSRF-Token": (await j(page, "/auth/me")).csrf_token as string };
  const site = `Site retrait ${ID}`, brand = `Marque retrait ${ID}`;
  expect((await page.request.post(`${API}/catalog/sites`, { headers: H, data: { name: site } })).ok()).toBe(true);
  expect((await page.request.post(`${API}/catalog/brands`, { headers: H, data: { name: brand } })).ok()).toBe(true);
  const c0 = await cat(page);
  const sc = c0.sites.find((s) => s.name === site)!.code, bc = c0.brands.find((b) => b.name === brand)!.code;
  expect((await page.request.post(`${API}/catalog/animations`, { headers: H, data: { site_code: sc, brand_code: bc, start: "09:00", end: "18:00", weekdays: [0, 1, 2, 3, 4], headcount: 1, from_month: "2027-05" } })).ok()).toBe(true);
  const anims = async () => ((await j(page, "/catalog?month=2027-06")) as { sites: { code: string; animations: { id: string; start: string; end: string; valid_to: string | null }[] }[] }).sites.find((s) => s.code === sc)!.animations;
  const before = await anims();
  try {
    await open(page);
    await tab(page, "Marques").click();
    await page.getByRole("table", { name: "Marques" }).getByRole("row").filter({ hasText: brand }).getByRole("button", { name: "Paramètres" }).click();
    const sites = page.getByTestId("brand-settings").getByTestId("brand-sites");
    await expect(sites.getByRole("list", { name: /^Sites de / })).toContainText(site); // associé à la création de l'animation
    await sites.getByRole("button", { name: `Retirer ${site} de ${brand}` }).click();
    await expect(page.getByText(`${site} retiré de ${brand} (association uniquement).`)).toBeVisible();
    await expect.poll(async () => (await cat(page)).brands.find((b) => b.code === bc)!.sites).toEqual([]);
    expect(await anims()).toEqual(before); // animation et configuration inchangées
    // action distincte, depuis les animations en cours sur des sites non associés
    const unl = sites.getByRole("list", { name: "Sites non associés avec animations" });
    await expect(unl).toContainText(`${site} : 1 animation(s) en cours`);
    await unl.getByRole("button", { name: "Arrêter les animations…" }).click();
    const stop = page.getByTestId("stop-animations");
    await stop.getByLabel("Date d'effet (à partir du 1er du mois)").selectOption("2027-06");
    await expect(stop).toContainText("1 animation(s) s'arrêteront le 1er juin 2027");
    await expect(stop).toContainText("Dernier jour conservé : 31.05.2027");
    await stop.getByRole("button", { name: "Annuler" }).click();
    expect(await anims()).toEqual(before); // annuler : rien n'est modifié
    await unl.getByRole("button", { name: "Arrêter les animations…" }).click();
    await page.getByTestId("stop-animations").getByLabel("Date d'effet (à partir du 1er du mois)").selectOption("2027-06");
    await page.getByTestId("stop-animations").getByRole("button", { name: "Arrêter à partir de Juin 2027" }).click();
    await expect(page.getByText(/1 animation\(s\) de .* arrêtée\(s\) à partir du 01\/06\/2027/)).toBeVisible();
    await expect.poll(anims).toEqual([]);
    const may = ((await j(page, "/catalog?month=2027-05")) as { sites: { code: string; animations: unknown[] }[] }).sites.find((s) => s.code === sc)!.animations;
    expect(may).toHaveLength(1); // mai 2027 conservé
  } finally {
    await page.request.delete(`${API}/catalog/brands/${encodeURIComponent(bc)}`, { headers: H });
    await page.request.delete(`${API}/catalog/sites/${encodeURIComponent(sc)}`, { headers: H });
  }
});

test("catégorie et groupe : création, filtre, groupes dépliables, modification et retrait depuis la fiche", async ({ page }) => {
  const API = process.env.API_URL ?? "http://localhost:8000";
  const H = { "X-CSRF-Token": (await j(page, "/auth/me")).csrf_token as string };
  const g = `Groupe essai ${ID}`, b1 = `Confiserie essai ${ID}`, b2 = `Confiserie bis ${ID}`;
  try {
    await open(page);
    await tab(page, "Marques").click();
    // création : catégorie + nouveau groupe depuis la liste déroulante
    await page.getByLabel("Nom de la marque (ou marque + boutique)").fill(b1);
    await page.getByLabel("Catégorie", { exact: true }).selectOption("confiserie");
    await page.getByLabel("Groupe", { exact: true }).selectOption("__new__");
    await page.getByLabel("Nom du nouveau groupe").fill(g);
    await page.getByRole("button", { name: "Ajouter la marque" }).click();
    await expect(page.getByText(`Marque « ${b1} » créée.`)).toBeVisible();
    const later = page.getByTestId("integration-modal").getByRole("button", { name: "Décider plus tard" });
    if (await later.waitFor({ timeout: 4000 }).then(() => true).catch(() => false)) await later.click();
    // doublon refusé (majuscules et espaces ignorés)
    await page.getByLabel("Nom de la marque (ou marque + boutique)").fill(`  ${b1.toUpperCase()} `);
    await page.getByRole("button", { name: "Ajouter la marque" }).click();
    await expect(page.getByText(/existe déjà/)).toBeVisible();
    // seconde marque sans groupe, rattachée plus tard depuis la section des groupes
    await page.getByLabel("Nom de la marque (ou marque + boutique)").fill(b2);
    await page.getByLabel("Catégorie", { exact: true }).selectOption("confiserie");
    await page.getByLabel("Groupe", { exact: true }).selectOption("");
    await page.getByRole("button", { name: "Ajouter la marque" }).click();
    await expect(page.getByText(`Marque « ${b2} » créée.`)).toBeVisible();
    if (await later.waitFor({ timeout: 4000 }).then(() => true).catch(() => false)) await later.click();
    const grp = page.getByTestId(`group-${g}`); // section du groupe (son code = son nom à la création)
    await grp.locator("summary").click();
    await grp.getByRole("list", { name: `Marques à rattacher à ${g}` }).getByLabel(b2).check();
    await grp.getByRole("button", { name: /^Rattacher 1/ }).click();
    await expect(page.getByText(`1 marque(s) rattachée(s) à ${g}.`)).toBeVisible();
    await expect(grp.locator("summary")).toContainText(`2 marque(s)`);
    // filtre par catégorie
    await page.getByLabel("Filtrer par catégorie").selectOption("confiserie");
    const table = page.getByRole("table", { name: "Marques" });
    await expect(table).toContainText(b1); await expect(table).toContainText(b2);
    await page.getByLabel("Filtrer par catégorie").selectOption("tabac");
    await expect(table).not.toContainText(b1);
    await page.getByLabel("Filtrer par catégorie").selectOption("");
    // fiche : catégorie modifiée, groupe retiré (la marque est conservée)
    await table.getByRole("row").filter({ hasText: b2 }).getByRole("button", { name: "Paramètres" }).click();
    const fiche = page.getByTestId("brand-settings");
    await fiche.getByLabel("Catégorie").selectOption("renfort");
    await fiche.getByLabel("Groupe", { exact: true }).selectOption("");
    await fiche.getByRole("button", { name: "Enregistrer", exact: true }).click();
    await expect(page.getByText(`Marque « ${b2} » enregistrée.`)).toBeVisible();
    await fiche.getByRole("button", { name: "Fermer" }).click();
    const c = (await j(page, "/catalog")) as { brands: { name: string; category: string | null; group_code: string | null }[]; groups: { name: string; brands: string[] }[] };
    expect(c.brands.find((x) => x.name === b2)).toMatchObject({ category: "renfort", group_code: null });
    expect(c.groups.find((x) => x.name === g)!.brands).toHaveLength(1);
  } finally {
    const c = (await j(page, "/catalog")) as { brands: { code: string; name: string }[]; groups: { code: string; name: string }[] };
    for (const x of c.brands.filter((y) => y.name === b1 || y.name === b2)) await page.request.delete(`${API}/catalog/brands/${encodeURIComponent(x.code)}`, { headers: H });
    for (const x of c.groups.filter((y) => y.name === g)) await page.request.delete(`${API}/catalog/groups/${encodeURIComponent(x.code)}?confirm=true`, { headers: H });
  }
});

test("former un groupe : deux marques sélectionnées, nom et catégorie choisis, puis catégorie modifiée sans toucher aux marques", async ({ page }) => {
  const API = process.env.API_URL ?? "http://localhost:8000";
  const H = { "X-CSRF-Token": (await j(page, "/auth/me")).csrf_token as string };
  const g = `Wella essai ${ID}`, a = `Wella marque ${ID}`, b = `OPI marque ${ID}`;
  for (const n of [a, b]) expect((await page.request.post(`${API}/catalog/brands`, { headers: H, data: { name: n, category: "renfort" } })).ok()).toBe(true);
  try {
    await open(page);
    await tab(page, "Marques").click();
    const form = page.getByTestId("compose-group");
    const list = form.getByRole("list", { name: "Marques du nouveau groupe" });
    await list.getByLabel(a).check();
    await expect(form.getByRole("button", { name: /^Former le groupe/ })).toBeDisabled(); // deux marques au minimum
    await list.getByLabel(b).check();
    await form.getByLabel("Nom du groupe").fill(g);
    await form.getByLabel("Catégorie du groupe").selectOption("cosmetiques");
    await form.getByRole("button", { name: "Former le groupe (2)" }).click();
    await expect(page.getByText(`Groupe « ${g} » formé avec 2 marque(s) (Cosmétiques).`)).toBeVisible();
    const row = page.getByTestId(`group-${g}`);
    await expect(row.locator("summary")).toContainText("Cosmétiques");
    await expect(row.locator("summary")).toContainText(`${a}, ${b}`.split(", ").sort().join(", "));
    // filtre : le groupe apparaît sous Cosmétiques, ses marques (Renfort) restent sous Renfort
    await page.getByLabel("Filtrer par catégorie").selectOption("cosmetiques");
    await expect(row).toBeVisible();
    await expect(page.getByRole("table", { name: "Marques" })).not.toContainText(a);
    await page.getByLabel("Filtrer par catégorie").selectOption("");
    // catégorie du groupe modifiée : les marques gardent la leur
    await row.locator("summary").click();
    await row.getByLabel(`Catégorie du groupe ${g}`).selectOption("office");
    await row.getByRole("button", { name: "Enregistrer", exact: true }).click();
    await expect(page.getByText(`Groupe ${g} enregistré.`)).toBeVisible();
    const c = (await j(page, "/catalog")) as { brands: { name: string; category: string | null }[]; groups: { name: string; category: string | null }[] };
    expect(c.groups.find((x) => x.name === g)!.category).toBe("office");
    expect(c.brands.filter((x) => x.name === a || x.name === b).map((x) => x.category)).toEqual(["renfort", "renfort"]);
  } finally {
    const c = (await j(page, "/catalog")) as { brands: { code: string; name: string }[]; groups: { code: string; name: string }[] };
    for (const x of c.groups.filter((y) => y.name === g)) await page.request.delete(`${API}/catalog/groups/${encodeURIComponent(x.code)}?confirm=true`, { headers: H });
    for (const x of c.brands.filter((y) => y.name === a || y.name === b)) await page.request.delete(`${API}/catalog/brands/${encodeURIComponent(x.code)}`, { headers: H });
  }
});
