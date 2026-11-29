import { createBrowserRouter } from "react-router"

import { ProductApp } from "@prooflix/ui/app/product-app"

import { useMonitoringCommands } from "@/lib/commands"
import { KubernetesPage } from "@/pages/kubernetes-page"

// One tab, Kubernetes (see SCREENS in @prooflix/ui/app/screens), with its views under /kubernetes/<view>.
export const router = createBrowserRouter(
  [
    {
      path: "/",
      element: <ProductApp productId="monitoring" useCommands={useMonitoringCommands} />,
      children: [
        { path: "kubernetes", element: <KubernetesPage /> },
        { path: "kubernetes/:view", element: <KubernetesPage /> },
      ],
    },
  ],
  // Monitoring is served under /monitoring/ (the portal is at /)
  { basename: "/monitoring" },
)
