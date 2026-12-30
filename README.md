# IntentumDiff

[![CI](https://github.com/buchochelliq-labs/intentumdiff-python/actions/workflows/ci.yml/badge.svg)](https://github.com/buchochelliq-labs/intentumdiff-python/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)

**Semantic code review — see what a change means, not which lines moved.**

A textual diff shows that 40 lines changed. It cannot tell you whether that is a rename, a
function moved between files, a reformat, or a behavioural change hiding among them.
IntentumDiff parses both sides, matches the trees, and classifies every change by what it
does: **meaningful**, **refactoring**, **moved**, or **ignored style**.

## Install

```bash
pip install --pre intentumdiff-python
```

0.0.3b6 is a pre-release, so `--pre` is needed. Without it pip finds no installable version,
because the only stable release, 0.0.1, has been yanked.
Requires **Python 3.12+**. The wheel bundles the Rust engine and language parser
components; built-in parsing needs no separate component download.

**Windows ARM64:** PowerShell works with the bundled component. A PowerShell component whose
SHA-256 Rust has not vetted for Windows ARM64 is still reported as unavailable there, because
unvetted builds can abort the process when compiled ([#42](https://github.com/buchochelliq-labs/intentumdiff-python/issues/42)).
The package does not substitute a Python engine.

> The distribution is `intentumdiff-python`; the import package is `intentumdiff`.

## Quick start

```python
from intentumdiff import SemanticDiffer

old = """def greet(name):
    return 'hi ' + name
"""
new = """def greet(name):
    if not name:
        return None
    return 'hi ' + name
"""

diff = SemanticDiffer().diff_strings(old, new, "example.py")
for change in diff.changes:
    print(change.change_type, change.description)
```

```text
ChangeType.ADDITION Insert -> conditional('if not name: return None')
```

A line diff reports three added lines. IntentumDiff reports that a **guard clause** was
introduced — the thing a reviewer needs to know.

## Command line

```bash
intentumdiff git                     # everything you have changed
intentumdiff git src/app.py          # one file
intentumdiff file old.py new.py      # two files
intentumdiff impact                  # what else uses the functions you broke
intentumdiff tree old/ new/          # two folders, without git
intentumdiff mcp                     # for coding agents, over the Model Context Protocol
intentumdiff --help                  # or: python -m intentumdiff --help
```

### Review a change

A rename, a changed signature and three behavior edits, told apart:

![intentumdiff git shop/pricing.py: two refactorings and three modifications, each described](https://raw.githubusercontent.com/buchochelliq-labs/intentumdiff-python/HEAD/docs/media/cli-review.gif)

### See what it broke

`intentumdiff impact` lists the code that uses functions, methods and classes a change deleted,
renamed, moved or gave a different signature, including files the change did not touch. It covers
Python, JavaScript and TypeScript.

![intentumdiff impact: an import that will fail and three more places to check](https://raw.githubusercontent.com/buchochelliq-labs/intentumdiff-python/HEAD/docs/media/cli-impact.png)

### Protect settings

Mark a setting as protected in `intentumdiff.yaml`, and a change to it is reported first. See
[docs/GUARDRAILS.md](https://github.com/buchochelliq-labs/intentumdiff-python/blob/HEAD/docs/GUARDRAILS.md).

![A protected database host changed, reported as immutable](https://raw.githubusercontent.com/buchochelliq-labs/intentumdiff-python/HEAD/docs/media/cli-guardrail.png)

These are recordings of the released 0.0.3b6, not drawings.

## Complete, equivalent and incomplete reviews

Every diff says how complete it is, in `diff.completeness`. The verdict comes from the
engine; Python never guesses it.

| `completeness` | Meaning |
|---|---|
| `"complete"` | `diff.changes` is the review. |
| `"equivalent"` | The sources differ, but the engine proved they mean the same thing (for example JSON keys that were only reordered). `diff.metadata["equivalence_proof"]` names the rule when there is one. |
| `"incomplete"` | The sources differ, but the engine could not explain the change, or it could not read a part of the file. This is **not** "no changes". |

For an incomplete review, `diff.incomplete.message` is the engine's explanation and
`diff.incomplete.source_ranges` lists the line ranges it could not explain. The CLI prints
that message in place of "No changes detected", and repeats it on stderr.

One syntax error does not stop the review of a file. The rest is reviewed, `diff.incomplete.reason` is
`"unread_parts"` and `diff.metadata["review_status"]` is `"partially_reviewed"`. `diff.parse_errors` names the lines
that could not be read, and an edit there is listed as changed text. `diff.is_fallback` is true only when nothing
could be reviewed.

### Reporting a bug: `--report-bug`

When a review is incomplete, the CLI can help you report it. With `--report-bug` (on
`file`, `git`, `patch` and `string`), or when run in an interactive terminal, it prints the
issue title and body the engine wrote and asks `[y/N]` before opening anything:

```bash
intentumdiff file old.py new.py --report-bug
```

Only an explicit `y` opens the pre-filled GitHub issue in your browser. If the link can
only carry a shortened report, the CLI says so; the printed body is the full report to
paste. Without a terminal nothing is ever opened. The report holds only the engine's text:
no file names, paths or source code. All of this goes to stderr, so JSON and other machine
output are unchanged.

## Documentation

**https://buchochelliq-labs.github.io/intentumdiff-docs/**

- [Getting started](https://buchochelliq-labs.github.io/intentumdiff-docs/getting-started/)
- [Library and CLI reference](https://buchochelliq-labs.github.io/intentumdiff-docs/python/)
- [How it works](https://buchochelliq-labs.github.io/intentumdiff-docs/concepts/)
- [Troubleshooting](https://buchochelliq-labs.github.io/intentumdiff-docs/troubleshooting/)

There is also a [VS Code extension](https://github.com/buchochelliq-labs/intentumdiff-vscode),
which uses this package as its engine.

## Privacy

Everything runs locally and there is no telemetry. The optional LLM explainer is off by
default and bring-your-own-key; when enabled for a cloud endpoint it sends a privacy-safe fact
sheet — counts, categories and flags — never your source, identifiers or literals. See the
[privacy policy](https://buchochelliq-labs.github.io/intentumdiff-docs/privacy/).

## Licence

MIT. Contributing and build-from-source instructions are in
[CONTRIBUTING.md](CONTRIBUTING.md).
