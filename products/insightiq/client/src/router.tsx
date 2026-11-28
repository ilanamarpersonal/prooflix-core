import { createBrowserRouter } from "react-router"

import { ProductApp } from "@prooflix/ui/app/product-app"
import { useInsightiqCommands } from "@/lib/commands"
import { AuditPage } from "@/pages/audit-page"
import { ConnectPage } from "@/pages/connect-page"
import { FunctionsPage } from "@/pages/functions-page"
import { ObjectRoute, ObjectsPage } from "@/pages/objects-page"
import { OntologyPage } from "@/pages/ontology-page"
import { OntologyWizardPage } from "@/pages/ontology-wizard-page"
import { ProposalsPage } from "@/pages/proposals-page"
import { SetsPage } from "@/pages/sets-page"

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
        { path: "ontology/:name", element: <OntologyWizardPage /> },
        { path: "objects", element: <ObjectsPage /> },
        { path: "objects/sets", element: <SetsPage key="new" /> },
        { path: "objects/sets/:id", element: <SetsPage /> },
        { path: "objects/proposals", element: <ProposalsPage /> },
        { path: "objects/connect", element: <ConnectPage /> },
        { path: "objects/:type/:pk", element: <ObjectRoute /> },
      ],
    },
  ],
  // InsightIQ is served under /insightiq/ (the portal is at /)
  { basename: "/insightiq" },
)
