/** Heures d'un shift, même règle que le serveur (planning_solver.timecalc) : présence = fin − début (passage de minuit compris),
 *  heures comptées = présence − pause non rémunérée. Sert à l'affichage et aux préréglages ; le serveur recalcule toujours. */
const toMin = (t: string) => { const [h, m] = t.split(":").map(Number); return h * 60 + (m || 0); };
const toTime = (m: number) => { const x = ((m % 1440) + 1440) % 1440; return `${String(Math.floor(x / 60)).padStart(2, "0")}:${String(x % 60).padStart(2, "0")}`; };

export function shiftMinutes(start: string, end: string, breakMinutes: number) {
  let presence = toMin(end) - toMin(start);
  if (presence <= 0) presence += 1440; // shift de nuit
  return { presence, break: breakMinutes, counted: Math.max(0, presence - breakMinutes) };
}

/** Fin d'un shift pour obtenir `countedHours` heures comptées (journée de 8, 7 ou 6 h) avec la pause donnée. */
export function endFor(start: string, countedHours: number, breakMinutes: number): string {
  return toTime(toMin(start) + countedHours * 60 + breakMinutes);
}

export const fmtDuration = (m: number) => (m % 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}` : `${m / 60} h`);
