import { createBrowserRouter, Navigate, useLocation } from "react-router"

import { ProductApp } from "@prooflix/ui/app/product-app"
import { useInsightiqCommands } from "@/lib/commands"
import { AppEditorPage, AppsPage, AppViewPage } from "@/pages/apps-page"
import { AuditPage } from "@/pages/audit-page"
import { ConnectPage } from "@/pages/connect-page"
import { EntityGuardPage, GuardPage, NewGuardPage } from "@/pages/entity-guard-page"
import { FunctionsPage } from "@/pages/functions-page"
import { LineagePage } from "@/pages/lineage-page"
import { ObjectRoute, ObjectsPage } from "@/pages/objects-page"
import { OntologyPage } from "@/pages/ontology-page"
import { OntologyWizardPage } from "@/pages/ontology-wizard-page"
import { ProposalsPage } from "@/pages/proposals-page"
import { SetsPage } from "@/pages/sets-page"

/** The Studio tab was called Apps: its old addresses (/apps, /apps/3/edit…) open the same page under /studio. */
function AppsRedirect() {
  const { pathname, search, hash } = useLocation()
  return <Navigate replace to={pathname.replace(/^\/apps/, "/studio") + search + hash} />
}

/** An old address that moved: opens the new one with the same query (``?id=3``). */
function KeepQuery({ to }: { to: string }) {
  const { search, hash } = useLocation()
  return <Navigate replace to={to + search + hash} />
}

export const router = createBrowserRouter(
  [
    {
      path: "/",
      element: (
        // Objects, Functions and Entity Guard open their start screen from the menu, not the one last open
        <ProductApp
          productId="insightiq"
          useCommands={useInsightiqCommands}
          alwaysHome={["objects", "functions", "entity-guard"]}
        />
      ),
      children: [
        { path: "ontology", element: <OntologyPage /> },
        { path: "ontology/new", element: <OntologyWizardPage key="new" /> },
        { path: "ontology/audit", caseSensitive: true, element: <AuditPage /> }, // a type named Audit stays /ontology/Audit
        { path: "functions", caseSensitive: true, element: <FunctionsPage /> },
        { path: "lineage", caseSensitive: true, element: <LineagePage /> },
        { path: "entity-guard", caseSensitive: true, element: <EntityGuardPage /> },
        {
          path: "entity-guard/activity",
          caseSensitive: true,
          element: <EntityGuardPage key="activity" view="activity" />,
        },
        { path: "entity-guard/new", caseSensitive: true, element: <NewGuardPage /> },
        { path: "entity-guard/:id", caseSensitive: true, element: <GuardPage key="checks" view="checks" /> },
        {
          path: "entity-guard/:id/settings",
          caseSensitive: true,
          element: <GuardPage key="settings" view="settings" />,
        },
        {
          path: "entity-guard/:id/activity",
          caseSensitive: true,
          element: <GuardPage key="activity" view="activity" />,
        },
        { path: "entity-guard/:id/checks", element: <Navigate replace to=".." relative="path" /> },
        // the addresses they had under the Object Model
        { path: "ontology/functions", element: <KeepQuery to="/functions" /> },
        { path: "ontology/entity-guard", element: <KeepQuery to="/entity-guard" /> },
        { path: "ontology/automations", element: <KeepQuery to="/entity-guard" /> },
        { path: "ontology/:name", element: <OntologyWizardPage /> },
        { path: "objects", element: <ObjectsPage /> },
        { path: "objects/sets", element: <SetsPage key="new" /> },
        { path: "objects/sets/:id", element: <SetsPage /> },
        { path: "objects/proposals", element: <ProposalsPage /> },
        { path: "objects/connect", element: <ConnectPage /> },
        { path: "objects/:type/:pk", element: <ObjectRoute /> },
        { path: "studio", element: <AppsPage /> },
        { path: "studio/new", element: <AppEditorPage key="new" /> },
        { path: "studio/:id", element: <AppViewPage /> },
        { path: "studio/:id/edit", element: <AppEditorPage /> },
        { path: "apps/*", element: <AppsRedirect /> },
      ],
    },
  ],
  // InsightIQ is served under /insightiq/ (the portal is at /)
  { basename: "/insightiq" },
)
