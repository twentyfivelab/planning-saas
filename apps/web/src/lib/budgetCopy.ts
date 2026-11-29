import { api } from "./api";
import { shiftMonthKey } from "./months";

type B = { brand_code: string; site_code?: string | null; month: string; target_minutes: number; requirements_defined: boolean; strict?: boolean };
const scope = (b: B) => `${b.brand_code}@${b.site_code ?? ""}`; // marque entière ou un site de la marque

/** Copie EXPLICITE (jamais silencieuse) des budgets du mois précédent vers `month` ; retourne le nombre de budgets créés. */
export async function copyPreviousBudgets(month: string): Promise<number> {
  const prev = `${shiftMonthKey(month, -1)}-01`, target = `${month}-01`;
  const all = await api<B[]>("/budgets");
  const have = new Set(all.filter((b) => b.month === target).map(scope));
  const todo = all.filter((b) => b.month === prev && !have.has(scope(b)));
  for (const b of todo) await api("/budgets", { method: "POST", json: { brand_code: b.brand_code, site_code: b.site_code ?? null, month: target, target_minutes: b.target_minutes, requirements_defined: b.requirements_defined, strict: b.strict ?? true } });
  return todo.length;
}
