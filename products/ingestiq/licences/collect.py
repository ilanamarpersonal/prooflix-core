"""Writes THIRD-PARTY-LICENSES.txt: what the image packs from others, with each licence's text.

The Dockerfile runs it on what the build really installed, so the file is always the image's own:

    python collect.py <npm-licences.json> <spark-ivy folder> <output>

Texts come from the packages; ``texts/`` has those of the packages that come without one. The build
stops when a package has no known licence, has one that isn't in ALLOWED (a GPL library, say, doesn't
fit software whose own source is closed), or has no text.
"""

from __future__ import annotations

import html
import importlib.metadata
import json
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

TEXTS = Path(__file__).parent / "texts"
TEXT_FILE = re.compile(r"(^|/)(licen[cs]e|copying|notice)[^/]*$", re.I)
NOTICE = re.compile(r"(^|/)notice[^/]*$", re.I)
APACHE = re.compile(r"apache", re.I)
ALLOWED = re.compile(r"\b(MIT|MIT-0|0?BSD|Apache|ISC|PSF|Python Software Foundation|MPL|Mozilla|LGPL|Lesser General|EPL|"
                     r"Eclipse|CDDL|ICU|Unicode|UPL|CC0)\b|Oracle Free Use Terms", re.I)
# packages whose text is in texts/ under another name; the others are looked up by their own name
SUPPLIED = {"jts-core": ["jts-core-EDL.txt", "jts-core-EPL.txt"], "antlr4-runtime": ["antlr4.txt"]}
OURS = {"prooflix"}
LINE = "=" * 100


@dataclass
class Package:
    name: str
    version: str
    licence: str
    texts: dict[str, str] = field(default_factory=dict)  # file name -> text

    @property
    def has_licence(self) -> bool:  # a NOTICE alone names the authors, not the terms
        return any(t.strip() and not NOTICE.search(name) for name, t in self.texts.items())


def _clean(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip("\n")


def supplied(name: str, licence: str) -> dict[str, str]:
    files = SUPPLIED.get(name, [f"{name}.txt"])
    found = {f: (TEXTS / f).read_text() for f in files if (TEXTS / f).is_file()}
    if not found and APACHE.search(licence):  # one standard text; the others name their authors
        found = {"Apache-2.0.txt": (TEXTS / "Apache-2.0.txt").read_text()}
    return found


def python_packages() -> list[Package]:
    out = []
    for d in importlib.metadata.distributions():
        m = d.metadata
        if m["Name"] in OURS:
            continue
        classifiers = [c.split(" :: ")[-1] for c in m.get_all("Classifier") or [] if c.startswith("License")]
        licence = m.get("License-Expression") or "; ".join(classifiers) or (m.get("License") or "").split("\n")[0]
        texts = {str(f): d.locate_file(f).read_text(errors="replace") for f in d.files or []
                 if (TEXT_FILE.search(str(f)) or re.search(r"(^|/)licenses/", str(f)))
                 and f.suffix not in (".py", ".pyc")}
        out.append(Package(m["Name"], m["Version"], licence.strip(), texts))
    return out


def jars(ivy: Path) -> list[Package]:
    out = []
    known = {}  # "org_module-version" -> (module, version, its Ivy file)
    for x in ivy.glob("cache/*/*/ivy-*.xml"):
        org, module, version = x.parts[-3], x.parts[-2], x.stem.removeprefix("ivy-")
        known[f"{org}_{module}-{version}"] = module, version, x
    for jar in sorted(ivy.glob("jars/*.jar")):
        if jar.stem not in known:
            out.append(Package(jar.stem, "", ""))
            continue
        module, version, x = known[jar.stem]
        names = re.findall(r'<license\s+name="([^"]*)"', x.read_text(errors="replace"))
        with zipfile.ZipFile(jar) as z:
            texts = {n: z.read(n).decode(errors="replace") for n in z.namelist()
                     if TEXT_FILE.search(n) and not n.endswith(".class")}
        out.append(Package(module, version, " / ".join(sorted({html.unescape(n) for n in names})), texts))
    return out


def problems(packages: list[Package]) -> list[str]:
    out = []
    for p in packages:
        if not ALLOWED.search(p.licence):
            out.append(f"{p.name} {p.version}: licence {p.licence or 'not stated'}: not one of those allowed")
        elif not p.has_licence:
            out.append(f"{p.name} {p.version} ({p.licence}): no licence text; add texts/{p.name}.txt")
    return out


def render(groups: dict[str, list[Package]]) -> str:
    out = ["THIRD-PARTY SOFTWARE IN THE PROOFLIX IMAGE", "",
           "Prooflix is built with the software below. Each part belongs to its authors and is used under its own",
           "licence, whose text follows the list. Made by the image's build from what it installed.", "",
           "Also in the image, with their licences beside them:",
           "  Java 17 (Eclipse Temurin, OpenJDK; GPL v2 with the Classpath Exception): /opt/java/openjdk/legal",
           "    Source: https://github.com/adoptium/jdk17u",
           "  Debian's packages (under the licences each names): /usr/share/doc/<package>/copyright",
           "    Source: https://snapshot.debian.org",
           "  Python (PSF License): /usr/local/lib/python3.12/LICENSE.txt",
           "MariaDB Connector/J (LGPL v2.1 or later) is a separate, unchanged jar that can be replaced by another",
           "version of it. Source: https://github.com/mariadb-corporation/mariadb-connector-j", ""]
    used: dict[str, list[str]] = {}  # text -> the packages it belongs to
    for title, packages in groups.items():
        out += [LINE, title, LINE]
        for p in sorted(packages, key=lambda p: p.name.lower()):
            out.append(f"  {f'{p.name} {p.version}':<60} {p.licence}")
            for t in dict.fromkeys(_clean(t) for t in p.texts.values()):
                if t:
                    used.setdefault(t, []).append(f"{p.name} {p.version}")
        out.append("")
    for text, names in used.items():
        out += [LINE, *_wrap(names), LINE, "", text, ""]
    return "\n".join(out) + "\n"


def _wrap(names: list[str]) -> list[str]:
    import textwrap

    return textwrap.wrap("Applies to: " + ", ".join(dict.fromkeys(names)), 100)


def main(npm: Path, ivy: Path, output: Path) -> None:
    groups = {
        "Python libraries": python_packages(),
        "Java packages for Spark": jars(ivy),
        "Libraries in the screens": [Package(p["name"], p["version"], p["licence"], p["texts"])
                                     for p in json.loads(npm.read_text())]
        + [Package("shadcn-ui", "", "MIT")],
        "Tools": [Package("uv", "0.13.8", "MIT OR Apache-2.0")],
    }
    everything = [p for packages in groups.values() for p in packages]
    for p in everything:
        if not p.has_licence:
            p.texts |= supplied(p.name, p.licence)
    if found := problems(everything):
        sys.exit("Third-party licences to look at:\n  " + "\n  ".join(found))
    output.write_text(render(groups))
    print(f"{output}: {len(everything)} packages")


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:4]))
