# Skills

A collection of AI agent skills by [@domesticmouse](https://github.com/domesticmouse), compatible with [skills.sh](https://skills.sh) (works with Antigravity, Claude Code, Cursor, Codex, and other compatible agents).

## Installation

Install all default skills or pick interactively (requires Node.js / `npx`):

```bash
npx skills add domesticmouse/skills
```

Install a single default skill:

```bash
npx skills add domesticmouse/skills --skill <skill-name>
```

Install an optional skill pack (excluded from default installs):

```bash
npx skills add domesticmouse/skills/packs/<pack-name>
```

You can also pick a single skill from a pack with `--skill <skill-name>`. For Antigravity users, [`packs/hardware`](packs/hardware/README.md) can also be installed as a toggleable plugin via `agy plugin install`.

## Default Skills

These skills are included when you run `npx skills add domesticmouse/skills`.

### [`agy-brain-explorer`](skills/agy-brain-explorer/SKILL.md)

Lists, searches, inspects, compares, exports, and safely deletes local Google Antigravity session histories under `~/.gemini`. Use it to find past sessions by project or keyword, review step timelines and tool calls, export Markdown conversation logs, or move old sessions to the Trash. *Requires Google Antigravity and [`uv`](https://docs.astral.sh/uv/).*

### [`bjm-voice`](skills/bjm-voice/SKILL.md)

Guides the agent to draft, edit, or review blog posts, tutorials, articles, and social updates in Brett Morgan's writing voice (Australian English spelling and conversational cadence). *Personal voice skill—most users will want to skip this when selecting skills interactively.*

### [`crop-image`](skills/crop-image/SKILL.md)

Inspects image dimensions and margins, trims transparent or solid-color borders with configurable padding, and crops images to exact pixel coordinates. Works out of the box on PNGs using Python's standard library (with Pillow fallback for JPEG/WebP).

### [`ios-simulator-screenshot`](skills/ios-simulator-screenshot/SKILL.md)

Plans, captures, and verifies clean iOS Simulator screenshots using `xcrun simctl`. Use it to discover which screens to capture in an iOS or Flutter app, generate copy-pasteable capture walkthroughs, and verify the resulting PNGs. *Requires macOS and Xcode.*

### [`rename-tab`](skills/rename-tab/SKILL.md)

Renames the active Google Antigravity conversation tab to a concise 3–7 word summary of the conversation or a title you specify. Invoke with `/rename-tab` or ask the agent to rename the current tab. *Requires Google Antigravity.*

### [`slidev-deck`](skills/slidev-deck/SKILL.md)

Scaffolds, authors, previews, and deploys dark-theme [Slidev](https://sli.dev/) presentation decks with modular act files, custom Vue layouts, embedded `asciinema` terminal recordings, presenter notes, and GitHub Pages deployment.

> **Companion pack:** Pair with [`packs/asciinema`](#packsasciinema--terminal-recording-and-interactive-cast-player) when recording, cleaning up, or chapter-marking `.cast` terminal sessions for Slidev.

### [`teach-code`](skills/teach-code/SKILL.md)

An interactive, stateful workflow for learning a programming language, framework, or engineering tool. Invoke with `/teach-code` to set learning goals, curate resources, and build self-contained HTML lessons with exercises, quizzes, and verified runnable companion projects. *(Derived from Matt Pocock's [`teach`](https://www.aihero.dev/skills-teach) skill.)*

### [`vectorcraft-cli`](skills/vectorcraft-cli/SKILL.md)

Automates [VectorCraft](https://github.com/storytold/vectorcraft) from the command line for headless batch edits, format conversion (`.vectorcraft`, `.svg`, `.pdf`, `.ai`, `.eps`, `.psd`, `.png`, etc.), document inspection, MCP server sessions, and performance benchmarking. *Requires `vectorcraft-cli`.*

## Optional Skill Packs

Skill packs are domain-specific bundles excluded from default installs. Install any pack by its subpath.

### [`packs/asciinema`](packs/asciinema) — Terminal Recording and Interactive Cast Player

Tools and workflows for recording, cleaning up, chapter-marking, and embedding interactive `asciinema` terminal sessions.

```bash
npx skills add domesticmouse/skills/packs/asciinema
```

- **[`asciinema`](packs/asciinema/asciinema/SKILL.md):** Record, replay, convert, sanitize, trim, and chapter-mark `.cast` terminal recordings (`v2` and `v3`), and author repeatable recording runbooks.
- **[`cast-player-html`](packs/asciinema/cast-player-html/SKILL.md):** Build standalone 16:9 HTML `asciinema-player` pages with inline `.cast` recordings, adaptive playback speeds, chapter controls, and presentation hotkeys.

### [`packs/craft-libs`](packs/craft-libs) — Native macOS Apps with `storytold/craft-libs`

Four skills for scaffolding, building, and automating native macOS Rust desktop apps on [`storytold/craft-libs`](https://github.com/storytold/craft-libs). *Requires macOS, Xcode Command Line Tools, and Rust >= 1.95.*

```bash
npx skills add domesticmouse/skills/packs/craft-libs
```

- **[`craft-libs-app`](packs/craft-libs/craft-libs-app/SKILL.md):** Configure `[patch.crates-io]` workspace pins, wire `ShellApp`/`AppShell` and `SplitArea`/`DockGroup` docking, prevent multi-pass widget ID clashes, integrate `craft-layers`, and live-reload files via `craft-platform` `FileWatch`.
- **[`craft-libs-automation`](packs/craft-libs/craft-libs-automation/SKILL.md):** Host `craft-automation`'s authenticated loopback `ControlChannel` in a `ShellApp` and drive it from a dual-mode live/headless companion CLI or `craft-mcp-server`.
- **[`craft-libs-canvas`](packs/craft-libs/craft-libs-canvas/SKILL.md):** Build interactive 2D canvases with `craft-ui-canvas` (`Canvas`, `CanvasView`, `space.paint_picture`) and overlay draggable `craft-review` `CommentPins`.
- **[`craft-libs-data-ui`](packs/craft-libs/craft-libs-data-ui/SKILL.md):** Build spreadsheets with `craft-table` (`CellGrid`, inline edits, `ErrorTag` quick-fixes), sortable columnar tables with `craft_ui::table::Table`, and searchable catalog browsers with `craft-browse` (`MediaBin`).

### [`packs/egui`](packs/egui) — Rust & `egui` Application Architecture

Five skills for architecting, running, and testing multi-crate Rust + `egui`/`eframe`/`wgpu` apps across desktop, headless CLI/MCP, and WebAssembly.

```bash
npx skills add domesticmouse/skills/packs/egui
```

- **[`egui-app-architecture`](packs/egui/egui-app-architecture/SKILL.md):** Enforce acyclic workspace crate layering, UI isolation, strict Clippy gates, and Cargo profiles for fast dev builds and small Wasm bundles.
- **[`egui-app-runner`](packs/egui/egui-app-runner/SKILL.md):** Run and debug native `eframe` apps, headless CLI commands, offscreen visual snapshots, local TCP control channels, MCP servers, and Trunk Wasm builds.
- **[`egui-command-engine`](packs/egui/egui-command-engine/SKILL.md):** Structure engine, shell, and transport commands with declarative menus, schema-driven `egui` dialogs, and strict input validation.
- **[`egui-cow-document-model`](packs/egui/egui-cow-document-model/SKILL.md):** Design serializable domain models with copy-on-write storage, zero-copy undo/redo snapshots, and content-addressed persistence.
- **[`egui-testing-infrastructure`](packs/egui/egui-testing-infrastructure/SKILL.md):** Set up multi-tier verification covering mutation testing, headless UI tests, GPU test locking, real-file corpus checks, command fuzzing, and performance budgets.

### [`packs/gpui`](packs/gpui) — Rust `gpui-kit` Desktop & WebAssembly Applications

Patterns and component workflows for building native desktop and WebAssembly apps with `gpui-kit` and GPUI.

```bash
npx skills add domesticmouse/skills/packs/gpui
```

- **[`gpui-kit`](packs/gpui/gpui-kit/SKILL.md):** Build desktop and WebAssembly (browser) apps with `gpui-kit 1.0.0` (`gpui =0.3.0`), covering facade bootstrap and theming, borrow/focus/undo patterns, workbench widgets (`DockArea`, `DataTable`, `Tree`, `Command`, `v_form`, `h_resizable`, `TabBar`), `EditorState` with in-process Rust LSP traits, custom 2D pan/zoom canvases, zero-Tokio local `AF_UNIX` IPC, and `gpui_platform_web` WASM/WebGPU builds.

### [`packs/hardware`](packs/hardware) — Hardware Development (`domesticmouse-hardware`)

Eleven KiCad 10 native hardware skills covering repo setup, PDF schematic ingestion, programmatic schematic authoring, `ngspice` analog verification, 2-layer PCB layout, silkscreen markup, visual QA, 3U Eurorack modules and brutalist front panel artwork, and fail-closed JLCPCB release packs. *Run `/setup-hardware-skills` first in any target hardware repo. See [`packs/hardware/README.md`](packs/hardware/README.md) for the Prerequisite Matrix, tutorials, and Antigravity plugin management options.*

```bash
# Install all 11 skills via skills.sh
npx skills add domesticmouse/skills/packs/hardware

# Or install as a toggleable Antigravity plugin
git clone https://github.com/domesticmouse/skills.git
agy plugin install ./skills/packs/hardware
```

> **Companion skills:** Pair with [`aklofas/kicad-happy`](https://github.com/aklofas/kicad-happy) (`npx skills add aklofas/kicad-happy`) for schematic, PCB, EMC, thermal, and Gerber analysis and fabrication verification.

- **[`setup-hardware-skills`](packs/hardware/skills/setup-hardware-skills/SKILL.md):** Bootstrap a target hardware repository, probe KiCad 10 / `ngspice` / companion tools, host the shared `kicad_hw` library, and seed repo hooks and routing docs.
- **[`extract-pdf-schematic`](packs/hardware/skills/extract-pdf-schematic/SKILL.md):** Extract a circuit schematic from a PDF manual page into a cropped, upright, lossless vector PDF with PNG preview. *(macOS)*
- **[`describe-schematic-pdf`](packs/hardware/skills/describe-schematic-pdf/SKILL.md):** Tile a vector schematic PDF and produce a rebuild-ready Markdown circuit specification—signal flow, panel I/O, functional blocks, BOM, and verified pin-to-pin netlist. *(macOS)*
- **[`kicad-schematic-author`](packs/hardware/skills/kicad-schematic-author/SKILL.md):** Author or modify KiCad 10 `.kicad_sch` files programmatically in Python, flatten symbol pin coordinates, attach LCSC/MPN/Feeder Class properties, and run schematic lint and ERC.
- **[`analog-stage-verify`](packs/hardware/skills/analog-stage-verify/SKILL.md):** Audit cross-stage analog boundaries and run full-chain `ngspice` transient benches with explicit Model Fidelity.
- **[`eurorack-module`](packs/hardware/skills/eurorack-module/SKILL.md):** Design 3U Doepfer A-100 Eurorack modules and FR4/aluminum front panels with Mechanical Anchor placement, `gen_panel.py`, `panel_svg_spec.md` export, and 3U clearance linting.
- **[`kicad-pcb-layout`](packs/hardware/skills/kicad-pcb-layout/SKILL.md):** Programmatically place, octilinear-route, GND-void-stitch, and DFM-lint 2-layer KiCad 10 PCBs via `pcbnew` with Schematic Parity and DRC checks.
- **[`kicad-silkscreen-markup`](packs/hardware/skills/kicad-silkscreen-markup/SKILL.md):** Apply collision-free Reference/Value silkscreen labels, polarity markers, fabrication notes, bidirectional `silk_layout.json` KiCad layout syncing, and 3D silkscreen previews.
- **[`eurorack-brutalist-panel`](packs/hardware/skills/eurorack-brutalist-panel/SKILL.md):** Design, clearance-audit (40 px/mm), and headless-import Matte Black, ENIG Gold, and White Silkscreen 3U Eurorack front panels using VectorCraft.
- **[`kicad-visual-qa`](packs/hardware/skills/kicad-visual-qa/SKILL.md):** Render and visually inspect KiCad schematics and PCBs via zoomed crops and 2D/3D views for Design Review and Fab Gate sign-off.
- **[`jlcpcb-release-pack`](packs/hardware/skills/jlcpcb-release-pack/SKILL.md):** Export, rotation-check, and package JLCPCB fabrication and assembly releases (`economic`, `standard`, or `bare-pcb`) through a fail-closed Fab Gate.

*Retired legacy hardware skills live in [`retired/`](retired/).*

## Repository Layout

Default skills live in [`skills/`](skills/), optional skill packs live in [`packs/`](packs/) (with Antigravity plugin packs such as `packs/hardware` nesting their skills under `skills/`), and archived skills excluded from installs live in [`retired/`](retired/). Each skill directory contains a `SKILL.md` with its full instructions and any bundled scripts or references.

## License

See [LICENSE](LICENSE) for details.

## Disclaimer

This is not an officially supported Google product.
