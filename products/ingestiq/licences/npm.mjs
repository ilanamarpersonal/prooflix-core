// The licences of the npm packages in the built screens, for collect.py. Run at the repository root after
// `npm ci`: node products/ingestiq/licences/npm.mjs > npm-licences.json
import fs from "node:fs"

// build tools whose own code ends up in the screens (Tailwind's base styles)
const ALSO = ["tailwindcss"]

const found = []
for (const [path, info] of Object.entries(JSON.parse(fs.readFileSync("package-lock.json", "utf8")).packages)) {
  const name = path.split("node_modules/").pop()
  if (!path.includes("node_modules/") || info.link || (info.dev && !ALSO.includes(name))) continue
  if (!fs.existsSync(path)) {
    if (info.optional || info.peer) continue // not installed here, so not in the screens
    throw new Error(`${path} is not installed`)
  }
  const texts = fs
    .readdirSync(path, { withFileTypes: true })
    .filter((f) => /^(licen[cs]e|copying|notice)/i.test(f.name))
    .flatMap((f) => (f.isDirectory() ? fs.readdirSync(`${path}/${f.name}`).map((x) => `${f.name}/${x}`) : [f.name]))
  found.push({
    name,
    version: info.version,
    licence: info.license ?? "",
    texts: Object.fromEntries(texts.map((f) => [f, fs.readFileSync(`${path}/${f}`, "utf8")])),
  })
}
process.stdout.write(JSON.stringify(found))
