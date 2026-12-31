import { useState } from "react"
import { Link, useNavigate } from "react-router"

import { ErrorAlert } from "@prooflix/ui/app/error-alert"
import { PageHeader } from "@prooflix/ui/app/page-header"
import { AddStepMenu } from "@/components/step-forms"
import { YamlEditor } from "@/components/yaml-editor"
import { Input } from "@prooflix/ui/components/ui/input"
import { Label } from "@prooflix/ui/components/ui/label"
import { useAuthStatus, usePipelineStepCatalog, useSavePipeline } from "@/lib/api"
import type { FlowStepKind } from "@/lib/types"

// Needs nothing from the workspace: it saves and runs as it is, and touches no data.
const TEMPLATE = `name: My pipeline
description: Two steps, one after the other
parameters:
  who: world

tasks:
  - key: hello
    type: shell
    command: echo "hello \${params.who}"

  # To run another pipeline as a step:  type: pipeline  and  pipeline: <its id>
  - key: done
    type: shell
    depends_on: [hello]
    command: echo "finished"
`

// one made with Add step starts empty
const EMPTY = "name: My pipeline\ntasks: []\n"

const ID_RE = /^[a-z0-9][a-z0-9_-]*$/
const NAME_LINE = /^name:.*$/m
const PLAIN = /^\p{L}[\p{L}\p{N} _.-]*$/u
const YAML_WORDS = /^(true|false|yes|no|on|off|null|y|n)$/i

/** The YAML's name: line, as text. */
function nameIn(source: string): string {
  const value = NAME_LINE.exec(source)?.[0].slice("name:".length).trim() ?? ""
  if (value.startsWith('"')) {
    try {
      return String(JSON.parse(value))
    } catch {
      return value
    }
  }
  if (value.startsWith("'")) return value.replace(/^'|'$/g, "").replaceAll("''", "'")
  return value.replace(/\s+#.*$/, "")
}

function withName(source: string, name: string): string {
  const text = name.trim()
  const line = `name: ${PLAIN.test(text) && !YAML_WORDS.test(text) ? text : JSON.stringify(text)}`
  return NAME_LINE.test(source) ? source.replace(NAME_LINE, () => line) : `${line}\n${source}`
}

const idFrom = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "") || "my_pipeline"

export function NewPipelinePage() {
  const navigate = useNavigate()
  const [source, setSource] = useState(TEMPLATE)
  const [name, setName] = useState(() => nameIn(TEMPLATE))
  // the id follows the name until it is typed
  const [typedId, setTypedId] = useState<string | null>(null)
  const id = typedId ?? idFrom(name)
  const idValid = ID_RE.test(id)
  const [adding, setAdding] = useState(false)
  const auth = useAuthStatus().data
  const catalog = usePipelineStepCatalog(null)
  const create = useSavePipeline()
  // the YAML below as it was written, else an empty pipeline; then its page, with the form of its first step
  const addStep = (kind: FlowStepKind) => {
    setAdding(false)
    const written = withName(source, "x") !== withName(TEMPLATE, "x")
    create.mutate(
      { id, source: written ? source : withName(EMPTY, name || id), createOnly: true },
      { onSuccess: (d) => navigate(`/pipelines/${d.id}?add=${kind}`) },
    )
  }

  return (
    <>
      <PageHeader
        eyebrow={
          <Link to="/pipelines" className="hover:underline">
            Pipelines
          </Link>
        }
        title="New pipeline"
        description="Saved as pipelines/<id>.yaml in the active workspace. Other pipelines call it by this id."
      />
      <div className="mb-4 grid max-w-sm gap-1.5">
        <Label htmlFor="pipeline-name">Name</Label>
        <Input
          id="pipeline-name"
          autoFocus
          maxLength={100}
          value={name}
          onChange={(e) => {
            setName(e.target.value)
            setSource(withName(source, e.target.value))
          }}
        />
        <p className="text-muted-foreground text-xs">
          The title shown on screen, the same as <code>name:</code> below. You can change it later.
        </p>
      </div>
      <div className="mb-4 grid max-w-sm gap-1.5">
        <Label htmlFor="pipeline-id">Pipeline id</Label>
        <Input
          id="pipeline-id"
          value={id}
          onChange={(e) => {
            // an id is lowercase without spaces: typed ones are changed in place, the cursor stays where it is
            const el = e.target
            const at = el.selectionStart
            const next = el.value.toLowerCase().replace(/\s/g, "_")
            if (next !== el.value) {
              el.value = next
              el.setSelectionRange(at, at)
            }
            setTypedId(next)
          }}
          aria-invalid={!idValid}
          className="font-mono"
        />
        {idValid ? (
          <p className="text-muted-foreground text-xs">
            Made from the name; lowercase letters, digits, “_” or “-”. It can’t be changed later.
          </p>
        ) : (
          <p className="text-destructive text-xs">
            Use lowercase letters, digits, “_” or “-”, starting with a letter or digit.
          </p>
        )}
      </div>
      <div className="mb-6 grid max-w-sm gap-1.5">
        <span className="text-sm font-medium">Steps</span>
        <fieldset disabled={!idValid || create.isPending}>
          <AddStepMenu
            open={adding}
            onToggle={setAdding}
            onAdd={addStep}
            catalog={catalog.data}
            locked={
              auth?.enabled && !auth.user?.visible_tabs.includes("ingestion")
                ? { ingest: "needs the Ingestion tab: ask an admin" }
                : undefined
            }
          />
        </fieldset>
        <p className="text-muted-foreground text-xs">Creates the pipeline and opens the form of its first step.</p>
        {create.error && <ErrorAlert title="Could not create the pipeline" error={create.error} />}
      </div>
      <h2 className="mb-1.5 text-sm font-medium">Or write its YAML</h2>
      {/* An invalid id is sent as-is so the server reports it as a validation error. */}
      <YamlEditor
        pipelineId={id || "_"}
        savedSource={null}
        source={source}
        onSourceChange={(text) => {
          setSource(text)
          setName(nameIn(text))
        }}
        onSaved={(d) => navigate(`/pipelines/${d.id}`)}
      />
    </>
  )
}
