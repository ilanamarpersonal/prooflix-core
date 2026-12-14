import { createBrowserRouter, Navigate, useLocation } from "react-router"

import { ProductApp } from "@prooflix/ui/app/product-app"
import { useInsightiqCommands } from "@/lib/commands"
import { AppEditorPage, AppsPage, AppViewPage } from "@/pages/apps-page"
import { AuditPage } from "@/pages/audit-page"
import { ConnectPage } from "@/pages/connect-page"
import { AutomationsPage } from "@/pages/automations-page"
import { FunctionsPage } from "@/pages/functions-page"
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

export const router = createBrowserRouter(
  [
    {
      path: "/",
      element: <ProductApp productId="insightiq" useCommands={useInsightiqCommands} />,
      children: [
        { path: "ontology", element: <OntologyPage /> },
        { path: "ontology/new", element: <OntologyWizardPage key="new" /> },
        { path: "ontology/audit", caseSensitive: true, element: <AuditPage /> }, // a type named Audit stays /ontology/Audit
        { path: "ontology/functions", caseSensitive: true, element: <FunctionsPage /> },
        { path: "ontology/automations", caseSensitive: true, element: <AutomationsPage /> },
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
