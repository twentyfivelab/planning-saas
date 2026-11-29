"use client";
import { Button, Callout, Field, Input } from "@/components/ui/primitives";
import type { AssignDetail } from "@/lib/manualShift";

/** Alertes renvoyées par le serveur AVANT l'enregistrement (exception ponctuelle, changement d'horaire) : règle non dérogeable -> seule
 *  l'annulation est possible ; dérogation -> motif obligatoire, inscrit dans l'historique ; conséquence simple -> confirmation. */
export function RuleAlert({ d, reason, setReason, busy, error, onCancel, onConfirm }: { d: AssignDetail; reason: string; setReason: (s: string) => void; busy: boolean; error: string; onCancel: () => void; onConfirm: () => void }) {
  const blocked = d.code === "blocked" || d.code === "forbidden";
  const rules = (d.issues ?? []).some((i) => i.level !== "soft");
  return (
    <div className="stack" role="alertdialog" aria-label="Contrôles avant enregistrement" data-testid="rule-alert">
      <Callout kind={blocked ? "bad" : "warn"} title={blocked ? "Modification impossible" : "À confirmer avant l'enregistrement"}>
        <p style={{ margin: 0 }}>{d.message}</p>
        <ul style={{ margin: "var(--sp-1) 0 0", paddingLeft: "1.1rem" }}>{(d.issues ?? []).map((i) => <li key={i.code + i.message}><strong>{i.rule ?? i.code}</strong> : {i.message}
          {i.limit && <span className="faint"> (autorisé : {i.limit}{i.reached ? ` · atteint : ${i.reached}` : ""})</span>}</li>)}</ul>
        {d.refusal && <p className="help" style={{ marginTop: "var(--sp-1)" }}>{d.refusal}</p>}
      </Callout>
      {!blocked && rules && <Field label="Motif de la dérogation">{(p) => <Input {...p} value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} placeholder="Pourquoi confirmer malgré ces alertes ?" />}</Field>}
      {error && <Callout kind="bad">{error}</Callout>}
      <div className="row modal-actions"><Button onClick={onCancel} disabled={busy} autoFocus>Annuler</Button>
        {!blocked && <Button variant="primary" onClick={onConfirm} disabled={busy || (rules && !reason.trim())} aria-busy={busy}>{rules ? "Déroger et enregistrer" : "Confirmer"}</Button>}</div>
    </div>
  );
}
