# ADR-0002: Vanilla JS with no build step

**Status:** Accepted · **Date:** 2026-07-12

## Context

The frontend is a chat UI: message list, streaming text, a settings panel, a
memory browser, and an animated avatar. React or Svelte would be the default
choice, and either would bring npm, a bundler, a dev server, and a `node_modules`
tree.

Sentinel's core promise is that it runs locally and is fully inspectable. A
toolchain that turns readable source into a hashed bundle works against that,
and a second package ecosystem doubles the maintenance surface of a project
whose backend is already Python.

## Decision

Plain ES modules, plain CSS, served directly by `StaticFiles`. No npm, no
`package.json`, no transpilation. The only third-party frontend code is
highlight.js, vendored as a minified file under `frontend/vendor/` and marked
`linguist-vendored`.

## Consequences

**Good.** Editing a file and refreshing the window is the entire dev loop. What
ships is what was written. Contributors need Python and nothing else. The
frontend is ~700 lines across 8 files, which is genuinely readable end to end.

**Bad.** No component model, so DOM construction is manual and repetitive. No
type checking on the frontend at all. Markdown rendering had to be hand-rolled
(`markdown-lite.js`) rather than pulled from npm. State is module-level
variables, which will not survive much more growth.

## Reversal condition

If the frontend passes roughly 2,000 lines or starts needing shared reactive
state across panels, adopt a build-free reactive library loaded as an ES module
(Preact via `htm`, or Alpine) before reaching for a bundler. A full bundler
should be the last resort, not the first.
