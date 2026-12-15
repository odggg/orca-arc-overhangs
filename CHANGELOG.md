# Changelog

## 1.0.2 - 2026-12-15

- Fix the missing filament diameter error on printers that send T1100.
- Use the printed wall width to find anchors around a central column.
- Skip selected layers or retry individual bridges below the size limits. Anchoring and coverage checks still apply.
- Save and load local profiles, restore defaults and recalculate the plugin preview from the last slice.

## 1.0.1 - 2026-12-01

- Set the number of anchor rings under Overview > Anchoring. The default is 2. Set it to 0 to turn rings off. Hover over the setting to see how the rings can reduce marks on the outer wall.
- Generate arcs faster on complex overhangs. On the battery dispenser benchmark, the same 346 paths took 14 seconds instead of 81.

## 1.0.0 - 2026-12-01

- Start eligible enclosed roofs with two rim anchors.
- Set part and auxiliary cooling independently on Overview. Configure the auxiliary channel or Klipper fan name in Fine tuning.
- Adjust speed, spacing, anchors, fans and layer order on Overview. Hover over a setting name or tap its question mark for an illustrated explanation.
- Review material preset changes before applying them. Fine tuning groups advanced settings by purpose.

## 0.4.11 - 2026-12-01

- Show Full Arc cooling and Inner wall overlap together in Cooling & anchoring on the Overview tab.

## 0.4.10 - 2026-12-01

- Default to 100% part and auxiliary cooling on Arc layers and the next two layers. Restore the original cooling afterwards.
- Keep Arc anchoring inside the inner walls, away from exposed outer walls and hole walls, even with large overlap settings.

- Stop reading slice files or requesting preview access when Arc Overhang is not selected in the process or is disabled.
- Clear pending preview retries after deselecting the plugin.

## 0.4.9 - 2026-11-30

- Keep Bambu part cooling consistent when G-code mixes `M106` and `M106 P1`.
- Show material starting points even when a slice generates no Arcs.
- Stop offering “Apply changes” after settings have already been saved; show when slicing is required.
- Preserve Orca's original bridge paths if GEOS reports a zero scale factor.
- Accept RRF tool queries such as `G10 P0`; include the command and line number for unsupported variants.
- Give more specific reasons when a bridge does not qualify for Arcs.

## 0.4.8 - 2026-11-26

- Stop replaying unchanged nozzle temperatures when moving Arc and overhang paths.
- Restore the correct nozzle temperature after `M109 R` commands.
- Accept RepRapFirmware `G10` and `M568` temperature commands without treating them as retractions.

## 0.4.7 - 2026-11-23

- Explain when the preview finds no bridge fill to replace.
- Recover the active filament diameter from sliced G-code when Orca's preset data omits that slot.

## 0.4.6 - 2026-11-23

- Try Arc start points on interior support ribs when the usual search cannot fill a bridge.
- Keep sliced bridge paths when the unsupported area is too narrow for an Arc path.

## 0.4.5 - 2026-11-23

- Speed up Arc generation and path ordering.
- Fix export with upper-layer slowdown when printer start G-code uses absolute extrusion for purging.

## 0.4.4 - 2026-11-23

- Fix an Arc/Wave export crash when clipped areas also contain isolated points or lines.

## 0.4.3 - 2026-11-23

- Choose a material for starting points independently of Orca's filament profile.
- Request preview file access and offer a retry if access is denied.
- Fix skipped Klipper bridges with `SET_VELOCITY_LIMIT` and preserve motion limits when moving toolpaths.
- Recognize compact G-code moves such as `G1E-.6F1800`.
- Keep Orca's original paths when a bridge geometry error would otherwise abort the export.

## 0.4.2 - 2026-11-13

- Import copied Wave settings from gallery pages.
- Explain which text to copy when a profile import contains no Wave settings.
- Publish universal WHL releases to Orca Cloud automatically from GitHub.

Thanks to @persano for the gallery import fixes and release automation contribution.

## 0.4.1 - 2026-11-13

- Layer controls, playback and path filters now sit in translucent, collapsible overlays.
- The preview opens the whole layer, including walls and infill.
- Tab and sidebar settings stay in sync on supported Orca builds. Applied changes mark the old slice as outdated.
- Added an in-preview reminder to click Slice plate after changing settings.
- Fixed preview dragging and improved the layout for small windows.

Settings sync requires Orca's process editor support. On older builds, use Plugin Configuration in the sidebar.

## 0.4.0 - 2026-11-13
- Add full-layer context and playback, path-type filters, previous-layer outlines, and an interactive 3D orthographic view.
- Report target areas, generated coverage, deposited footprints, time changes and per-layer kept-region reasons.
- Add original interactive parameter illustrations and profile-derived material starting points applied to drafts only.
- Add optional local slowdown above supports, with boundary splitting, feed restoration and extrusion conservation.
- Add opt-in anchor/branch ordering, support acceleration, initial flow/cooling, distance-based speed, minimum path time, free-end coasting, curved wipes and short supported connectors.
- Add an experimental removable-floor mode that retains model paths and rejects insufficient clearance, conflicting tools and intervening-layer collisions.
- Keep existing print defaults and earlier release artifacts unchanged. Native Orca GUI and physical print validation are still outstanding.

- Calculate the plugin preview automatically from the completed slice; remove manual export instructions.
- Select all generated Arc/Wave regions by layer, Z height and tool, with previous/next navigation.
- Add Play/Pause, Restart, scrubbing, playback speed, nozzle position and optional travel paths using final G-code motion order.
- Remove the eight-region, 240-path and 10,000-point preview cutoffs; transfer only the selected region geometry.
- Invalidate stale previews and reject late region responses without overwriting unsaved settings.
- Add lifecycle, full-region coverage, final-motion and rendered playback tests. In-app slice validation is still pending.

## 0.3.2 - 2026-11-12
- Automatically publish stable GitHub releases to the connected OrcaCloud plugin using GitHub OIDC; no stored OrcaCloud API key is required.
- Upload only the exact universal `py3-none-any` WHL attached to the release, with its version and changelog.
- Verify package size, SHA-256 checksum, embedded version, wheel tag and RECORD integrity before upload.
- Add manual release-asset validation without uploading and document the publishing setup.
- Add 14 publishing regression tests. No toolpath, print-order, settings or UI behavior changes from 0.3.1.

## 0.3.1 — 2026-11-12
- Add an original graphical workbench with Overview, Fine tuning and How it works.
- Show simplified, bounded support paths from the last export as a local 2D snapshot; keep the explanatory schematic separate.
- Preserve all 60 configuration controls and existing defaults while showing mode-specific settings.
- Add draft-state handling, stale-settings notices, read-only feedback, accessible focus and a responsive light/dark layout with a sticky save bar.
- Keep preview geometry out of pipeline result logs; a snapshot failure does not fail or change G-code generation.
- Verify the Arc/Wave output against 0.3.0 in both print orders, apart from version comments.
- Add rendered browser checks alongside native-bridge, engine and restricted-file-access tests.
- Build one universal any wheel for new versions.

## 0.3.0 — 2026-11-11
- Add a **Print order** dropdown. Default `layer_tail` retains the 0.2.4 sequence: normal walls/infill → Arcs/Waves → Overhang walls. Optional `slicer` retains Orca's normal wall/infill order, including "Print infill first".
- In `slicer` order only early Overhang walls move after the last generated support block of that layer/tool run. Layer and tool-selection boundaries stay fixed.
- Fix the extruder counter and feed restored after relocated blocks (previously taken before the block's final reset).
- Fix the next-layer Hilbert option doing nothing: Orca opens a feature with retract, travel and unretract, and the retraction/unretract guards rejected every such feature. Hilbert jumps now retract and unretract around travel.
- New optional **Wave** overhang mode (`overhang_mode`, default `arc`), a Python/Shapely port of the algorithm in OrcaSlicer-WaveOverhangs (current main, including its PRs #114-#121): wavefront propagation with min-new-area, max-iterations and minimum-length limits, narrow-neck slit splitting (`wave_min_width_mm`), anchor fallbacks for thin supports, corner taper (`wave_corner_*`), deterministic polyline reconnection, and the Smart, ZigZag and Monotonic patterns (`wave_pattern`). Arc mode is unchanged.
- Wave emission settings: `wave_speed_mm_s` (2), `wave_travel_speed_mm_s` (40), absolute `wave_flow_mm3_per_mm` (0.15), speed capped by the filament's max volumetric speed, optional fan override, nozzle temperature override and minimum wave time (dwell), each restored after the wave block. Defaults follow WaveOverhangs and are untested on a printer.
- Wave seeds and bridge heuristic: seeds are the grown anchoring outline clipped to the cover, with the library's boundary clip as fallback; `wave_instead_of_bridges` (default on) can be turned off to leave spans the library would bridge (anchored on both sides or mostly convex) as the slicer's original Bridge.
- Wave floor layers, applied as G-code edits on the layers above a wave: `wave_perimeter_speed_mm_s` (walls next to the wave), `wave_floor_layers`, `wave_floor_print_speed_mm_s`, `wave_floor_perimeter_speed_mm_s`, `wave_floor_speed_ramp` (linear return to normal speed), Hilbert floor (`wave_floor_use_hilbert`, `wave_floor_hilbert_layers`, `wave_floor_hilbert_density_percent`) and part/auxiliary fan overrides on those layers. Also `wave_end_retract_mm` (retraction between wave lines) and `wave_min_layer_time_s` (dwell at the end of a layer with waves).
- Not ported: wave-aware support generation and forcing solid shell layers (both need the slicer; the plugin only edits finished G-code, so floor settings change speed/pattern of the layers Orca already made solid, not how many exist).
- New `z_hop_mm` (default 0 = off, behavior unchanged): lift Z for the travel between Arcs/Waves so the nozzle does not drag across freshly printed lines. Idea from jforbestyr/bambu-arc-overhang.
- Settings page keeps unsaved edits when switching tabs or windows (draft kept until Save or Refresh).
- Wave settings use the WaveOverhangs names and units ("Wave line spacing" in mm, default 0.35), each with a plain-language hint and its `wave_overhang_*` name.
- The page and README say that "Extra perimeters on overhangs" must be off for both modes; the G90/M83 error now reports the G-code line.
- The gallery header also carries wall loops, top and bottom shell layers, infill density and pattern, so the site fills its "Print profile" fields.
- The `WAVE_OVERHANG_BUILD` line also carries printer, filament, layer height, nozzle, temperatures, flow ratio and support, read from Orca's config block at the end of the file, because the gallery only reads the first 128 KB.
- Wave mode writes `; WAVE_OVERHANG_BUILD` and `; WAVE_OVERHANG_CONFIG` comments at the top of the G-code, the lines the waveoverhangs.com upload page reads, so the exported file can be uploaded to the gallery with its settings (55 -> 56 tests).
- README and settings page recommend "Bridge counterbore holes" = None: with "Partially bridged" Orca prints supported strips that the plugin skips (a counterbore test sliced that way produced no waves).
- Fixed "Requires G90 and relative extrusion (M83)" when the Hilbert floor was on: the floor scan read the start G-code purge line (absolute E). Start G-code is now skipped.
- Hilbert floor: leftover infill pieces shorter than one line width are dropped instead of getting their own retract and travel.
- Print time: after editing, the plugin shifts the M73 remaining-time lines and the "model printing time / total estimated time" header by the time the new toolpaths add or remove (estimate from length and feed rate; arcs count as chords).
- "Import a WaveOverhangs profile" box: paste the `; wave_overhang_*` lines (or the `WAVE_OVERHANG_CONFIG` line) from a waveoverhangs.com gallery entry; the fields fill in and stay unsaved until Save.
- Bridges that contain Orca's acceleration changes (`M204`) were skipped as "State command inside bridge region", so some models (for example a counterbore) got no waves or arcs at all. `M204` lines are now kept and the bridge is replaced.
- New `wave_aux_fan_override` / `wave_aux_fan_percent`: auxiliary fan (M106 P2) while printing waves, restored afterwards. Imported from `wave_overhang_aux_fan_speed`.
- The profile import no longer reports `wave_overhang_min_angle`, `spacing_mode`, `seam_mode`, `debug_gcode` and `outer_perimeters` as missing. In WaveOverhangs the first three do nothing, `debug_gcode` only adds comments, and `outer_perimeters` is covered by the walls Orca already printed.
- "Minimum overhang area" and "Minimum overhang length" moved from the Arc section to "Both modes" with help text: they gate Wave mode too, and lowering them (for example to 1-5 mm2) turns small overhangs into waves.
- Orca's Z hop (a printer setting) writes `G17` and a helical `G3 ... Z` lift between bridge lines. Those bridges, and walls or infill containing the same lift, were rejected as "State command inside bridge region", so no arcs or waves appeared on printers with Z hop (reported on the H2D profile). `G17` is now accepted. Reproduced by slicing the reported project with Z hop 0.4 mm: 0 of 2 bridges replaced before, 1 of 2 after (the other has full support).
- Replace invalid renamed wheel aliases with seven standard wheels (universal plus six OS/architecture variants), correct internal tags and RECORD hashes. Include all variants in the release ZIP; no cross-platform host/download-gate claim is made.
- Review corrections: preserve Hilbert approach/departure Z moves, firmware retracts and progress markers; reduced Hilbert density now reduces deposited volume.
- Restore fan channels, per-tool temperatures, acceleration and E/feed state around relocated blocks; volumetric caps include the filament flow ratio.
- Check Wave anchoring and actual printed coverage, not only the generator's swept region.
- Synchronize generated source mirrors and UI previews during builds; repair the native-bridge test harness and add package checks.
- Validation: 56 original PR tests plus additional review regressions; see VALIDATION.md for final results and remaining limitations.

## 0.2.4 — 2026-10-30
- Update plugin metadata, displayed version, package filenames and documentation to 0.2.4 for Orca Cloud.
- No toolpath or configuration behavior changes in this version bump.

## 2026-10-30 local repair: wall overlap control

- Reduce the default wall overlap from 0.8 mm to 0.2 mm.
- Account for the printed widths of the Arc path and wall so a 0 mm setting creates no overlap with the wall.
- Add geometry coverage checks for zero, normal and high overlap settings.

## 2026-10-30 local repair: multi-material support

- Track physical T-tool selection through G-code and retain tool changes.
- Select per-tool nozzle, filament, wall-width and flow values for each Bridge feature.
- Leave a Bridge feature unchanged if it switches tools internally.
- Add regression coverage for material-specific extrusion and preserved tool switches.

## 2026-10-30 local repair: optional next-layer Hilbert infill

- Add a selector to keep Orca's fill pattern or opt into Hilbert infill on the layer immediately after replaced Arc bridges.
- Limit replacement to solid internal infill overlapping the Arc zone; preserve sliced extrusion outside the zone.
- Keep the slicer pattern as the default because Hilbert can increase print time.
- Add selector, geometry, and setting-validation regressions.

## 2026-10-30 local repair: Arc ordering

- Insert generated Arcs before the first same-tool wall feature on that layer so the Arc support is laid down before inner, outer, and overhang walls.
- Remove the original Bridge extrusion at its original location while preserving progress markers and restore the slicer position at the insertion point.
- Add a regression for Arc-before-wall ordering.

## 2026-10-30 local repair: firmware retract commands

- Accept parameterless G10/G11 firmware retract/unretract commands and track their state separately from E-based retraction.
- Preserve Bridge features that cross firmware-retract commands or begin/end while firmware retraction is active, instead of failing the complete export.
- Keep parameterized G10/G11 and unrelated unsupported state commands rejected.
- Add regressions for balanced firmware retracts, safe Bridge preservation and unsupported parameterized commands.

## 2026-10-30 correction: finish the layer with Arcs and overhang walls

- Keep normal walls and infill first, then print generated Arcs and finish with Overhang wall paths. This supersedes the earlier Arc-before-all-walls placement.
- Relocate complete motion blocks with their original start coordinates, extrusion coordinate and feed; restore the state expected by subsequent G-code.
- Preserve tool-selection boundaries and end/layer commands. Unsupported relocation states keep the original slice.
- Verify modern/legacy feature tags, unchanged overhang geometry and layer/end-code boundaries.

## 2026-10-29 local repair for 0.2.3

- Accept one distinct physical tool index even when it is non-zero; reject only multiple distinct physical tool indices.
- Keep Bambu virtual tool markers outside the physical-tool count.
- Add regression coverage for single-tool T1 and true multi-tool T1/T2 G-code.

## 2026-10-29 local repair: unsupported overhangs only

- Replace Bridge features only when the geometry contains enough genuinely unsupported area.
- Preserve bridges supported by the lower-layer footprint, even when an Overhang-wall label is nearby.
- Add a regression test for fully supported Bridge paths.

## 0.2.3 — 2026-10-24
- Repay tracked retraction during positive XY extrusion.
- Clear submicron wipe rounding residue after positive extrusion.
- Retain protection for genuinely unrecovered retraction at bridge boundaries.
- Add three regressions: 25 Python tests total.

## 0.2.1 — 2026-10-24
- Avoid lazy UTF-8 BOM codec imports that triggered repeated host permission prompts.
- Fix the sandboxed native configuration save button and asynchronous acknowledgement.
- Support G2/G3 input analysis, scarf contour recovery, M73 retention and geometric overhang detection.
- Show the last export report in the top tab.

## 0.2.0 — 2026-10-24
- Add a main-window Pages tab and shared configuration with preset override notices.

## 0.1.0 — 2026-10-24
- Initial experimental native OrcaSlicer 2.5 port with coverage checks and atomic export.
