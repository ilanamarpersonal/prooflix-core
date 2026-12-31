import { useState } from "react"
import { Save } from "lucide-react"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { Button } from "@prooflix/ui/components/ui/button"
import { Card, CardContent } from "@prooflix/ui/components/ui/card"
import { Input } from "@prooflix/ui/components/ui/input"
import { Textarea } from "@prooflix/ui/components/ui/textarea"
import { useSetDetails } from "@/lib/api"
import type { PipelineDetail } from "@/lib/types"

/** A pipeline's name and description, edited on its page. Its id stays, so links and other pipelines keep working. */
export function PipelineDetailsForm({ pipeline, onDone }: { pipeline: PipelineDetail; onDone: () => void }) {
  const [name, setName] = useState(pipeline.name)
  const [description, setDescription] = useState(pipeline.description ?? "")
  const save = useSetDetails(pipeline.id)
  return (
    <Card aria-label="Name and description">
      <CardContent>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            save.mutate({ name, description: description || null }, { onSuccess: onDone })
          }}
          onKeyDown={(e) => e.key === "Escape" && onDone()}
        >
          <label className="grid gap-1 text-sm">
            <span className="font-medium">Name</span>
            <Input autoFocus maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
            <span className="text-muted-foreground text-xs">
              The id stays <span className="font-mono">{pipeline.id}</span>, so links and pipelines that run this one
              keep working.
            </span>
          </label>
          <label className="grid gap-1 text-sm">
            <span className="font-medium">Description</span>
            <Textarea
              rows={2}
              maxLength={1000}
              value={description}
              placeholder="shown under the name (optional)"
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          {save.error && <ErrorAlert title="Could not save the name" error={save.error} />}
          <div className="flex gap-2">
            <Button type="submit" disabled={!name.trim()} loading={save.isPending}>
              <Save /> Save
            </Button>
            <Button type="button" variant="outline" onClick={onDone}>
              Cancel
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  )
}
