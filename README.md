# Skills

A collection of AI agent skills by [@domesticmouse](https://github.com/domesticmouse), compatible with [skills.sh](https://skills.sh).

## Installation

Install all default skills or pick interactively:

```bash
npx skills add domesticmouse/skills
```

Install a specific skill:

```bash
npx skills add domesticmouse/skills --skill <skill-name>
```

Install an optional skill pack (not installed by default):

```bash
npx skills add domesticmouse/skills/packs/<pack-name>
```

## Available Skills

### [`agy-brain-explorer`](skills/agy-brain-explorer/SKILL.md)

Discovers, lists, inspects, compares, audits, exports, and safely deletes Google Antigravity session trajectories, transcripts, disk paths, tool invocations, and execution steps across all brain storage directories under `~/.gemini`.

**Origin:** Built around a zero-setup [`uv`](https://docs.astral.sh/uv/) Python CLI script ([`agy-brain-explorer.py`](skills/agy-brain-explorer/scripts/agy-brain-explorer.py)) to make navigating local Antigravity `transcript.jsonl` and `transcript_full.jsonl` session logs fast and readable directly inside chat via GitHub Flavored Markdown tables and clickable `conversation://` and `file://` links.

**Intended Usage:** Ask the agent to list recent sessions, group or search sessions by project or prompt keyword, inspect step timelines and tool calls, export per-conversation Markdown logs (e.g., into a `prompts/` folder), compare two sessions side-by-side, or clean up old sessions (moving them to the macOS Trash by default).

### [`bjm-voice`](skills/bjm-voice/SKILL.md)

Guides the agent in writing, editing, or reviewing blog posts, tutorials, articles, and social media updates in Brett Morgan's authentic writing voice.

**Origin:** Distilled from analysis of Brett's existing articles, technical write-ups, and social posts to capture recurring linguistic signatures, Australian English spelling, and conversational cadence.

**Intended Usage:** Activated when drafting, editing, or reviewing blog posts, tutorials, articles, or social media updates that should sound like Brett.

### [`crop-image`](skills/crop-image/SKILL.md)

Crops, trims, and adjusts image framing by removing transparent whitespace margins, trimming solid color borders, or extracting specific pixel bounding boxes.

**Origin:** Built around a zero-dependency Python 3 utility ([`crop.py`](skills/crop-image/scripts/crop.py)) that decodes and re-encodes PNGs using only the Python standard library (with automatic fallback to Pillow for JPEG/WebP) to inspect subject bounding boxes and perform lossless crops.

**Intended Usage:** Activated when inspecting image dimensions and subject margins, autocropping transparent or solid-color borders with configurable padding, or cropping images to exact pixel coordinates.

### [`ios-simulator-screenshot`](skills/ios-simulator-screenshot/SKILL.md)

Plans, walks through, captures, and verifies iOS Simulator screenshots using `xcrun simctl io booted screenshot` with full absolute paths.

**Origin:** Created to standardize staging clean, zero-margin device-framebuffer screenshots (`artifacts/screenshots/<project_name>/`) by discovering an app's actual views/screens and generating copy-pasteable `simctl` walkthroughs that work from any active terminal directory.

**Intended Usage:** Activated when the user asks where to store mobile app screenshots, which screens to capture for an iOS or Flutter app run, wants a step-by-step `xcrun simctl` screenshot walkthrough, or asks to visually and dimensionally verify captured simulator PNGs alongside `/crop-image` and `/slidev-deck`.

### [`rename-tab`](skills/rename-tab/SKILL.md)

Renames the active Google Antigravity conversation tab to a concise summary of the conversation (or an explicit user-supplied title) via the local `ConversationService.UpdateConversation` API.

**Origin:** Built around a zero-dependency BAML helper ([`rename_tab.baml`](skills/rename-tab/scripts/rename_tab/baml_src/rename_tab.baml)) that reads `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, and `ANTIGRAVITY_CONVERSATION_ID`, JSON-encodes the `UpdateConversation` request, and verifies that the returned `annotations.title` matches the requested title.

**Intended Usage:** Invoke with `/rename-tab` (or ask the agent to rename or title the current tab or conversation) to set a concise 3–7 word summary title on the active Antigravity conversation.

### [`slidev-deck`](skills/slidev-deck/SKILL.md)

Scaffolds, authors, styles, previews, and deploys dark-theme [Slidev](https://sli.dev/) presentation decks (`slides/`) with modular act files, custom Vue layouts, and embedded `asciinema-player` terminal recordings.

**Origin:** Extracted from building technical presentation decks combining modular Slidev acts, high-contrast Tokyo Night / Dracula terminal themes, SSR-safe [`AsciinemaPlayer.vue`](skills/slidev-deck/resources/components/AsciinemaPlayer.vue) wrappers with adaptive segment speed compilation, opt-in development chapter stepper bars (`showChapterBar`), `BASE_URL` asset resolution, custom zoom-in and visual callout layouts, background dev-server management ([`slides-server.sh`](skills/slidev-deck/scripts/slides-server.sh)), and GitHub Pages CI deployment.

**Intended Usage:** Activated when creating a new Slidev deck, authoring or refactoring slides and conversational presenter notes, embedding `.cast` terminal recordings or visual callouts, running the local Slidev dev server, or configuring GitHub Pages deployment.

> **Recommended Companion Pack:** Pair with [`packs/asciinema`](#packsasciinema--terminal-recording--interactive-cast-player-pack) (`npx skills add domesticmouse/skills/packs/asciinema`) when recording, sanitizing, trimming, or chapter-marking `.cast` terminal sessions for Slidev.

### [`teach-code`](skills/teach-code/SKILL.md)

An interactive, stateful code-teaching workflow that builds self-contained HTML lessons (compiled from Markdown via `build.py`), printable reference sheets, learning records, and runnable per-lesson companion projects in `apps/` verified with automated tests and linters.

**Origin:** Derived from Matt Pocock's original [`teach` skill](https://www.aihero.dev/skills-teach) and refined across multiple hands-on technical courses to incorporate Tufte-inspired dark/print typography, Prism.js `keep-markup` fill-in-the-blank exercises, Mermaid.js diagrams, equal-length retrieval quizzes, block-by-block code walkthroughs, reference schema templates ([`LESSON-FORMAT.md`](skills/teach-code/references/LESSON-FORMAT.md), [`MISSION-FORMAT.md`](skills/teach-code/references/MISSION-FORMAT.md), [`RESOURCES-FORMAT.md`](skills/teach-code/references/RESOURCES-FORMAT.md), [`LEARNING-RECORD-FORMAT.md`](skills/teach-code/references/LEARNING-RECORD-FORMAT.md), [`GLOSSARY-FORMAT.md`](skills/teach-code/references/GLOSSARY-FORMAT.md)), a companion listing synchronizer ([`sync_listing.baml`](skills/teach-code/scripts/sync_listing/baml_src/sync_listing.baml)), and automated verification gates.

**Intended Usage:** Invoke with `/teach-code` (or ask the agent to teach a programming language, framework, or engineering tool) to establish a `MISSION.md`, curate `RESOURCES.md`, and progressively build interactive lessons backed by verified, runnable code.

### [`vectorcraft-cli`](skills/vectorcraft-cli/SKILL.md)

Automates [VectorCraft](https://github.com/storytold/vectorcraft) from the command line using `vectorcraft-cli` for headless batch execution (`run`), vector/raster/document format conversion (`convert`), document inspection (`info`), engine command discovery (`commands`), confined stdio MCP server sessions (`mcp`), and render/performance benchmarking (`bench`, `perf`).

**Origin:** Authored directly from the [`storytold/vectorcraft`](https://github.com/storytold/vectorcraft) CLI, engine step resolver, and MCP implementation, pairing concise workflow runbooks in [`SKILL.md`](skills/vectorcraft-cli/SKILL.md) with complete CLI flag tables, conflict rules, `$N`/`$last` step-reference syntax, supported formats, performance budgets, and MCP protocol details in [`reference.md`](skills/vectorcraft-cli/references/reference.md).

**Intended Usage:** Activated when running `vectorcraft-cli` headlessly, scripting multi-step vector artwork generation or batch edits, converting between formats (`.vectorcraft`, `.svg`, `.pdf`, `.ai`, `.eps`, `.psd`, `.png`, etc.), inspecting import warnings and document metadata, configuring the `vectorcraft-cli mcp` server with `--automation-read-root`/`--automation-write-root`, or running `bench`/`perf` checks.

## Skill Packs

Skill packs live under [`packs/`](packs/) so they are excluded from default `npx skills add domesticmouse/skills` installs, while remaining installable as a group via subpath.

### [`packs/asciinema`](packs/asciinema) — Terminal Recording & Interactive Cast Player Pack

Skills and zero-dependency Python tooling for recording, sanitizing, trimming, chapter-marking, and test-driving interactive `asciinema` terminal sessions:

```bash
npx skills add domesticmouse/skills/packs/asciinema
```

- **[`asciinema`](packs/asciinema/asciinema/SKILL.md):** Records, replays, converts (`agg`, `svg-term`), sanitizes ([`sanitize_cast.baml`](packs/asciinema/asciinema/scripts/sanitize_cast/baml_src/sanitize_cast.baml)), trims ([`trim_cast.baml`](packs/asciinema/asciinema/scripts/trim_cast/baml_src/trim_cast.baml)), simulates terminal screens via `pyte` (`--render`, `--verify-strip`), strips mid-stream sections (`--strip-range`), tightens paste/input delays, manages `"m"` chapter stop points ([`mark-cast.py`](packs/asciinema/asciinema/scripts/mark-cast.py)) in `.cast` files (`v2` & `v3`), and authors operator recording runbooks (`RUNSHEET.md` / `EXPERIMENT_RUNBOOK.md`), with reference guides ([`FORMAT.md`](packs/asciinema/asciinema/FORMAT.md), [`EMBEDDING.md`](packs/asciinema/asciinema/EMBEDDING.md), [`SELF-HOSTING.md`](packs/asciinema/asciinema/SELF-HOSTING.md), [`RUNBOOK-FORMAT.md`](packs/asciinema/asciinema/references/RUNBOOK-FORMAT.md)).
- **[`cast-player-html`](packs/asciinema/cast-player-html/SKILL.md):** Scaffolds, edits, and manages standalone 16:9 HTML `asciinema-player` harnesses (`*-cast-player.html` from [`cast-player-template.html`](packs/asciinema/cast-player-html/resources/cast-player-template.html)) with inline gzip+base64 `.cast` recordings (`EMBEDDED_CAST_GZ_B64`), adaptive per-segment playback speeds (`>= 2x`, `<= 30s` per segment), interactive chapter stepper pills, and stage hotkeys (`p`, `[`, `]`).

### [`packs/egui`](packs/egui) — Engine-First Rust & `egui` Application Pack

A cohesive set of 5 skills for architecting, building, driving, and verifying multi-crate Rust + `egui`/`eframe`/`wgpu` applications across native desktop, headless CLI/MCP, and WebAssembly targets:

```bash
npx skills add domesticmouse/skills/packs/egui
```

- **[`egui-app-architecture`](packs/egui/egui-app-architecture/SKILL.md):** Strict acyclic `L0`–`L7` workspace crate layering (`xtask/src/layers.rs`), UI containment at `L6+`, panic-free/unsafe-free Clippy gates, and Cargo profile tuning for responsive dev builds and size-optimized Wasm bundles.
- **[`egui-app-runner`](packs/egui/egui-app-runner/SKILL.md):** Running and debugging the native `eframe` desktop app, headless CLI, offscreen `egui` visual snapshots, authenticated loopback TCP control channel (`--control`), headless/bridged MCP servers, and Trunk Wasm builds.
- **[`egui-command-engine`](packs/egui/egui-command-engine/SKILL.md):** Three-tier command taxonomy (Engine `CommandSpec`s, Shell/Tool UI commands, and CLI/JSON-RPC/MCP/TCP transports), declarative menu wiring, schema-driven `egui` dialogs, and adversarial input validation.
- **[`egui-cow-document-model`](packs/egui/egui-cow-document-model/SKILL.md):** Pure serializable `L1` domain models, sparse `Arc` copy-on-write chunk/tile storage with fallible allocation, zero-copy snapshot undo/redo history with selection target restoration, and compile-time complete content-addressed persistence (`blake3` + Zstandard).
- **[`egui-testing-infrastructure`](packs/egui/egui-testing-infrastructure/SKILL.md):** 7-tier verification architecture covering `cargo-mutants` mutation testing, `egui_kittest` headless UI harnesses, GPU test serialization (`gpu_lock`), pinned real-file corpus oracles, `panic_hunt` command fuzzing, performance budgets (`xtask perf`), and self-auditing scorecards (`xtask scorecard`).

### [`packs/gpui`](packs/gpui) — Rust `gpui-kit` Desktop Application Pack

Verified patterns and component workflows for building native Rust desktop applications with `gpui-kit` and GPUI:

```bash
npx skills add domesticmouse/skills/packs/gpui
```

- **[`gpui-kit`](packs/gpui/gpui-kit/SKILL.md):** Window bootstrapping (`Root` and notification toasts), headless-testable view constructors, controlled `Input`/`Textarea`/`Editor` states, live `TextView::markdown` task-list toggling via `WeakEntity`, `h_resizable` split panes, segmented `TabBar`s, and typed keyboard action dispatch.

### [`packs/hardware`](packs/hardware) — Hardware Development Plugin (`domesticmouse-hardware`)

An Antigravity plugin (and `skills.sh`-compatible pack, see [`plugin.json`](packs/hardware/plugin.json) and [`packs/hardware/README.md`](packs/hardware/README.md)) for electronic circuit design, schematic extraction and layout, automated 2-layer KiCad 10 PCB layout, silkscreen/fabrication markup, PCBA workflows, and Eurorack front panels:

```bash
# Install as an Antigravity plugin (single toggleable bundle)
git clone https://github.com/domesticmouse/skills.git
agy plugin install ./skills/packs/hardware

# Or install the skills directly via skills.sh
npx skills add domesticmouse/skills/packs/hardware
```

> **Recommended Companion Skills:** Pair this pack with [`aklofas/kicad-happy`](https://github.com/aklofas/kicad-happy) (`npx skills add aklofas/kicad-happy`) for comprehensive KiCad schematic/PCB/Gerber analysis, footprint/symbol inspection, and fabrication verification.

- **[`describe-schematic-pdf`](packs/hardware/skills/describe-schematic-pdf/SKILL.md):** Extract a rebuild-ready Markdown circuit specification (metadata, Mermaid signal flow, panel I/O, functional blocks, complete BOM, and verified pin-to-pin netlist) from a vector schematic PDF using a macOS `PDFKit`/`CoreGraphics` high-resolution tile/crop/manual-search CLI ([`render_schematic_tiles.py`](packs/hardware/skills/describe-schematic-pdf/scripts/render_schematic_tiles.py)), a 6-section specification schema ([`markdown-spec-format.md`](packs/hardware/skills/describe-schematic-pdf/references/markdown-spec-format.md)), and a cross-platform BOM-to-netlist parity validator ([`verify_circuit_md.baml`](packs/hardware/skills/describe-schematic-pdf/scripts/verify_circuit_md/baml_src/verify_circuit_md.baml)).
- **[`eurorack-brutalist-panel`](packs/hardware/skills/eurorack-brutalist-panel/SKILL.md):** Design, generate, audit, and KiCad-integrate Matte Black + ENIG Gold (`F.Mask`) + White Silkscreen (`F.SilkS`) Dark Techno / Brutalist 3U Eurorack front panels from `panel_svg_spec.md` using reusable VectorCraft batch builders ([`vc_panel_lib.py`](packs/hardware/skills/eurorack-brutalist-panel/scripts/vc_panel_lib.py)) and the typographic/chamfer/clearance system ([`design-system.md`](packs/hardware/skills/eurorack-brutalist-panel/references/design-system.md)), paired with `vectorcraft-cli` for headless artwork export and sibling [`eurorack-panel`](packs/hardware/skills/eurorack-panel/SKILL.md) scripts (`audit_panel_svgs.py`, `import_panel_svgs.py`) for `40 px/mm` clearance verification, KiCad 10 `.kicad_pcb` SVG import, and JLCPCB bare-panel Gerbers.
- **[`eurorack-panel`](packs/hardware/skills/eurorack-panel/SKILL.md):** Design, inspect, and generate mated Doepfer A-100 3U Eurorack front panels in KiCad (`.kicad_pcb`) from a main circuit PCB ([`generate_eurorack_panel.py`](packs/hardware/skills/eurorack-panel/scripts/generate_eurorack_panel.py)), including footprint-to-bushing mechanical offset compensation across 3.5mm jacks, vertical pots, `10-48` (`5.2 mm`) vs `1/4-40` (`6.2 mm`) toggle switches, and 3mm/5mm LEDs ([`eurorack_mechanical_spec.md`](packs/hardware/skills/eurorack-panel/references/eurorack_mechanical_spec.md)), `--drill REF=MM` overrides, M3 mounting slots, both auto-labeled (`-l REF=TEXT`, input badges) and blank-front (`--blank-front`) faceplates with collision-free mirrored `B.SilkS` metadata (module name, `--version`, `--url`, `5×5 mm` JLCPCB QR placeholder), Markdown/JSON SVG dimension specification export (`--spec-md`), `40 px/mm` SVG normalization and clearance auditing ([`audit_panel_svgs.py`](packs/hardware/skills/eurorack-panel/scripts/audit_panel_svgs.py)), headless `F.SilkS`/`F.Mask` SVG import ([`import_panel_svgs.py`](packs/hardware/skills/eurorack-panel/scripts/import_panel_svgs.py)), grounded `F.Cu`/`B.Cu` copper shield planes, DRC checks, and Gerber/Excellon drill exports.
- **[`extract-pdf-schematic`](packs/hardware/skills/extract-pdf-schematic/SKILL.md):** Extract a circuit or schematic from a specific PDF manual page into a cropped, upright lossless vector PDF without footers or rasterization using a zero-dependency macOS `PDFKit`/`CoreGraphics` Python CLI ([`extract_schematic.py`](packs/hardware/skills/extract-pdf-schematic/scripts/extract_schematic.py)) with automatic sheet-rectangle and stroked-vector bounding-box detection (`inspect`, `extract`, `render`), `/Subtype /Image` vector verification, and 2× PNG preview rendering.
- **[`kicad-pcbnew-layout`](packs/hardware/skills/kicad-pcbnew-layout/SKILL.md):** Programmatically generate, place, route, and `GND`-copper-pour 2-layer KiCad 10 boards (`.kicad_pcb`) from `.net` netlists using KiCad's `pcbnew` Python API ([`pcbnew_layout_template.py`](packs/hardware/skills/kicad-pcbnew-layout/scripts/pcbnew_layout_template.py)), supporting width-aware clearance and per-net via sizing in `GridRouter` while avoiding segfaults, `VP-001` via-in-pad warnings, `holes_co_located`, and `track_dangling` DRC errors, with reference guides ([`kicad10_pcbnew_api.md`](packs/hardware/skills/kicad-pcbnew-layout/references/kicad10_pcbnew_api.md), [`routing_and_dfm_patterns.md`](packs/hardware/skills/kicad-pcbnew-layout/references/routing_and_dfm_patterns.md)).
- **[`kicad-schematic-layout`](packs/hardware/skills/kicad-schematic-layout/SKILL.md):** Generate clean, wired single-sheet A3 KiCad 10 `.kicad_sch` schematics from a SKiDL circuit or Eeschema `.net` netlist (optionally matching a reference schematic PDF) using a deterministic KiCad 10 S-expression builder ([`sch_builder.py`](packs/hardware/skills/kicad-schematic-layout/scripts/sch_builder.py)) with `(extends ...)` symbol flattening, grid/pin coordinate transforms, `section_box()` zone frames, upright rotated/mirrored symbol text & justification compensation, automatic T-junction detection, and `PWR_FLAG`-isolated (`pwr_flag()`) ERC + 100% netlist/DNP/BOM equivalence verification ([`inspect_schematic_inputs.py`](packs/hardware/skills/kicad-schematic-layout/scripts/inspect_schematic_inputs.py)), backed by KiCad 10 symbol/wiring mechanics ([`kicad10_sch_mechanics.md`](packs/hardware/skills/kicad-schematic-layout/references/kicad10_sch_mechanics.md)).
- **[`kicad-silkscreen-markup`](packs/hardware/skills/kicad-silkscreen-markup/SKILL.md):** Apply collision-free, locally tethered Reference and user-text Value silkscreen pairs (automatically switching resistors and capacitors `R*`/`C*` to concise value-only labels on dense boards), SMD/THT `.Fab` body keepouts, `B.SilkS`-mirrored callouts, dual-sided THT/test-point labels, component polarity indicators, `5x5 mm` JLCPCB QR placeholders, complete `B.Fab` fabrication notes, declarative `silk_layout.json` extraction/restamping and KiCad GUI content/position synchronization (`--diff-git`, `apply_silk_layout_file`, [`silk_layout.py`](packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_layout.py)), mm-ruler 3D silkscreen previews ([`render_silk_preview.py`](packs/hardware/skills/kicad-silkscreen-markup/scripts/render_silk_preview.py)), and the `--inspect` tether-drift/collision failure detector CLI ([`silk_annotator.py`](packs/hardware/skills/kicad-silkscreen-markup/scripts/silk_annotator.py)).
- **[`skidl`](packs/hardware/skills/skidl/SKILL.md):** Circuit design in Python with SKiDL for generating KiCad netlists (`.net`), PCBs, XML BOMs, hierarchical subcircuits, Electrical Rules Checking (`ERC`), KiCad 10 `.kicad_sch` schematic verification (BAML helper [`verify_schematic.baml`](packs/hardware/skills/skidl/scripts/verify_schematic/baml_src/verify_schematic.baml)), and live-verified JLCPCB/LCSC PCBA BOM CSVs (BAML helper [`jlcpcb_search.baml`](packs/hardware/skills/skidl/scripts/jlcpcb_search/baml_src/jlcpcb_search.baml)), with reference guides ([`kicad10_schematics.md`](packs/hardware/skills/skidl/references/kicad10_schematics.md), [`eurorack_parts.md`](packs/hardware/skills/skidl/references/eurorack_parts.md), [`jlcpcb_bom.md`](packs/hardware/skills/skidl/references/jlcpcb_bom.md), [`advanced_patterns.md`](packs/hardware/skills/skidl/references/advanced_patterns.md)).

## Repository Structure

Default skills live under `skills/`, optional skill groups live under `packs/<pack-name>/`, and retired skills are archived under `retired/`:

```text
├── skills/
│   └── <skill-name>/
│       ├── SKILL.md        # Required: YAML frontmatter (name, description) + instructions
│       ├── references/     # Optional: additional documentation loaded on demand
│       ├── scripts/        # Optional: helper scripts and utilities
│       └── resources/      # Optional: templates, components, and static assets
├── packs/
│   └── <pack-name>/
│       └── <skill-name>/
│           ├── SKILL.md
│           ├── references/
│           └── scripts/
└── retired/
    └── <skill-name>/       # Archived skills excluded from default and pack installs
```

## License

See [LICENSE](LICENSE) for details.

## Disclaimer

This is not an officially supported Google product.

