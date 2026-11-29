import { useMemo } from "react"
import { useNavigate } from "react-router"
import { BellPlus, Boxes, Server } from "lucide-react"

import type { Command } from "@prooflix/ui/app/command-palette"
import type { UseCommands } from "@prooflix/ui/app/product-app"

/** Monitoring's search commands: its views and adding a limit. */
export const useMonitoringCommands: UseCommands = (sections) => {
  const navigate = useNavigate()
  const commands = useMemo<Command[]>(
    () =>
      sections.some((s) => s.id === "monitoring")
        ? [
            { id: "nodes", group: "Go to", label: "Nodes", icon: Server, run: () => navigate("/kubernetes/nodes") },
            { id: "pods", group: "Go to", label: "Pods", icon: Boxes, run: () => navigate("/kubernetes/pods") },
            {
              id: "add-limit",
              group: "Actions",
              label: "Add a CPU or memory limit",
              icon: BellPlus,
              run: () => navigate("/kubernetes/limits?new=1"),
            },
          ]
        : [],
    [sections, navigate],
  )
  return { commands, groups: [], loading: false }
}
