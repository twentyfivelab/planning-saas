"use client";
import { useMe } from "@/components/Shell";
import { usePeriod } from "@/components/hooks";
import { MonthSwitcher } from "@/components/MonthSwitcher";
import { SiteRules } from "@/components/planning/SiteRules";
import { SitesEditor } from "@/components/planning/SitesEditor";
import { PageHead } from "@/components/ui/primitives";
import { monthLabel } from "@/lib/months";

/** Sites et marques : deux sous-onglets. Sites : points de vente, animations, réglages. Marques : fiche (durée type, sites associés), équipe,
 *  co-branding, budgets. Modifications à partir d'un mois. */
export default function Catalog() {
  const me = useMe();
  const { month, setMonth } = usePeriod();
  return (
    <>
      <PageHead eyebrow={`Configuration en vigueur · ${monthLabel(month)}`} title="Sites et marques"><MonthSwitcher month={month} onChange={setMonth} /></PageHead>
      {/* sous-onglets « Sites » et « Marques » ; les réglages des sites (présence continue, pauses payées, trajets) sont dans « Sites » */}
      <SitesEditor month={month} canEdit={me.permissions.includes("referential.write")} siteExtras={<SiteRules canEdit={me.permissions.includes("referential.write")} />} />
    </>
  );
}
