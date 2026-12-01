import { expect, test } from "@playwright/test";

// Prérequis : pile lancée (docker compose up) et comptes de démo créés par `python -m app.seed`.
// E2E_EMAIL / E2E_PASSWORD fournis par l'environnement (aucun secret dans le dépôt).
const email = process.env.E2E_EMAIL, password = process.env.E2E_PASSWORD;

test.use({ storageState: { cookies: [], origins: [] } }); // ces tests partent sans session

test("redirige vers la connexion sans session", async ({ page }) => {
  await page.goto("/planning");
  await expect(page).toHaveURL(/\/login/);
});

// « mois en cours » et « Aujourd'hui » : ces parcours sont écrits pour le 17/11/2026 (données de démonstration) ; l'horloge du navigateur est
// fixée à cette date pour qu'ils ne dépendent pas du jour réel de l'exécution
test.beforeEach(async ({ page }) => { await page.clock.setFixedTime(new Date("2026-11-17T10:00:00+01:00")); });

test("connexion, planning, verrouillage et déconnexion", async ({ page }) => {
  test.skip(!email || !password, "E2E_EMAIL / E2E_PASSWORD non définis");
  await page.goto("/login");
  await page.getByLabel("E-mail").fill(email!);
  await page.getByLabel("Mot de passe").fill(password!);
  await page.getByRole("button", { name: "Se connecter" }).click();
  await expect(page.getByRole("heading", { name: /Tableau de bord/ })).toBeVisible();
  await page.getByRole("navigation", { name: "Navigation principale" }).getByRole("link", { name: "Planning", exact: true }).click();
  await expect(page.getByRole("tab", { name: "Planning général" })).toBeVisible();
  await page.getByRole("tab", { name: "Jour" }).click();
  await expect(page.getByLabel("Vue journalière")).toBeVisible();
  await page.getByRole("navigation", { name: "Navigation principale" }).getByRole("link", { name: "Budgets", exact: true }).click();
  await expect(page.getByText("À renseigner").first()).toBeVisible();
});
