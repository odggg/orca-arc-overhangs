# Community issue audit — 2026-11-30

Read the 20 newest top-level comments and their visible replies in the signed-in
[Orca Cloud page](https://cloud.orcaslicer.com/app/plugins/shared-plugins/3408ada1-7b45-45a2-9059-feb746a26496), sorted Recent.

| Report | Result |
|---|---|
| `@liftbag`: Bambu fan drops to zero when `M106` and `M106 P1` are mixed. | Reproduced in synthetic Bambu G-code. Both forms now share P1 state when Bambu virtual-tool markers identify the stream. Other firmware channels and auxiliary/chamber fans remain separate. |
| `@fichl`: stale preview and ineffective Apply action. | Fixed a confirmed UI case where the older snapshot kept Apply visible after successful saving. Stale state now explicitly asks for a new Orca slice. No claim that every host-side preview stall is resolved. |
| `@orca_e49ed437d1`: material starting points unavailable. | Removed the dependency on successful Arc generation. Any valid sliced model with usable nozzle/filament data can provide suggestions. Exact host/profile issue remains unverified. |
| `@arty_the_second`: GEOS zero scale factor. | Added a conservative fallback that retains the original affected bridge. Verified by injecting the reported exception; the underlying geometry has not been supplied. |
| `@knockedout`: RRF G10 still rejected on 0.4.8. | Added tool-query support (`G10 P0`). Other unsupported variants now show their exact command and line. The reporter's command is still needed; coordinate offsets are not silently accepted. |
| `@orca_68b0a7b747`: 31 mm cylinder works on a 13 mm square base but not 15 mm. | Both idealized geometries generate anchored Arcs above 95% coverage at defaults. Actual model/G-code needed. Rejection diagnostics now distinguish area/length thresholds from anchoring/coverage. No force-generation bypass added. |
| Centauri freeze / Snapmaker or Qidi missing paths. | No new reproducer supplied. These reports remain open; synthetic compatibility checks are not hardware validation. |

## Earlier audit — 2026-10-30

Scope: public open reports in the original PrusaSlicer integration, plus the
visible Orca Cloud Plugin Hub comments shown in the user's screenshot. The saved
HTML shell does not embed the comments and the page API returned
`missing_authorization` outside an authenticated browser session. Reports below
are evidence, not instructions.

The plugin's wall setting is now described as **Inner wall overlap**. It expands
the generated bridge region toward all printed wall rings. The configured distance
can exceed the outer wall width; a synthetic geometry regression verifies that
the expansion can reach an inner wall.

## Orca Cloud screenshot comments supplied by the user

| Comment | Disposition |
|---|---|
| U1 exporter required reducing extruder count to one; X2D reports unsupported multi-material when no tool change was used. | The false single-tool detection was fixed earlier. Added a regression using a four-tool profile and `T3`; existing tests cover `T1` and T0/T1 switches. This validates the plugin parser, not a physical U1/X2D export session. |
| `@orca_901dfe24a1`: PETG-CF and some PLA curl after the Arc layer; suggests Hilbert curve on the following layer. | Added an opt-in Hilbert choice for eligible internal-solid-infill areas on the immediately following layer. The default preserves Orca's infill. Other areas are retained. The comment contains no G-code/model or cooling data, so the change is experimental and does not establish that it fixes curling. |
| `@orca_901dfe24a1`: asks for English UI; creator says the plugin was updated to English. | Current plugin UI is English. |
| `@gaja03`: wants German and asks how to use it. | German setup instructions are in README_DE.md. Plugin controls remain English; a language switch is not implemented. |
| `@jaxon`: repeats an error and attaches a small image. | The screenshot does not expose a complete error string or G-code. Needs a readable diagnostic/export to identify and fix safely. |
| Complex model sometimes fails after enabling Make Overhangs Printable. | The plugin currently preserves an unsuitable feature instead of exporting partial or unsupported Arc paths. No model/G-code was attached, so the failure cannot be reproduced from this screenshot. |

## Relevant reports and disposition

| Report | Finding | Disposition |
|---|---|---|
| [#88 Arc starting in air](https://github.com/nicolai-wachenschwan/arc-overhang-prusaslicer-integration/issues/88) | A generated path may start without a connection to printed support. | Fixed: generated paths are ordered and oriented from the prior-layer wall or a previously connected Arc path. If any path cannot connect, the whole Bridge feature is preserved. Added regression tests. |
| [#87 Nearby overhang perimeter detection](https://github.com/nicolai-wachenschwan/arc-overhang-prusaslicer-integration/issues/87) | Label-only detection misses split or absent overhang labels. | Orca port already detects eligible regions from reconstructed geometry, and tests cover split wall rings and missing labels. |
| [#74 Orca G-code nozzle diameter](https://github.com/nicolai-wachenschwan/arc-overhang-prusaslicer-integration/issues/74) | Legacy script does not find Orca's nozzle setting. | Orca plugin reads host-resolved settings. Missing required values fail safely; tests cover nozzle selection and a multi-tool nozzle array. |
| [#59 Same-area overhang on consecutive layers](https://github.com/nicolai-wachenschwan/arc-overhang-prusaslicer-integration/issues/59) | Report includes no G-code attachment to verify the layer-to-layer cause. | Not claimed fixed. The new anchor guard avoids starting a path in free air; verify the original report's exact geometry when a reproducer is available. |
| [#77 Arcs absent after bridge infill removal](https://github.com/nicolai-wachenschwan/arc-overhang-prusaslicer-integration/issues/77) | Legacy issue refers to slicer feature tagging and a missing start line; no Orca reproducer. | Current Orca parser handles Bridge and Bridge Infill roles and fails safely when geometry cannot be reconstructed. Needs matching Orca G-code to claim the reported case fixed. |
| [#80 Double deretraction at arc start](https://github.com/nicolai-wachenschwan/arc-overhang-prusaslicer-integration/issues/80) | No example G-code or further diagnostic in the report. | Existing regression suite verifies retraction balance at feature boundaries, generated travel repayment, and refusal of genuine unrecovered retraction. No claim about the report's exact file without a reproducer. |

## Other issue types reviewed

- Reports that provide only an error code and no stack trace/G-code cannot be
  diagnosed from the issue text alone; do not mask them with guessed defaults.
- Shapely 1.x import and Python 3.11 setup reports describe the legacy script.
  The Orca package declares Shapely 2 and Python 3.12, matching its Orca 2.5
  plugin runtime.
- Hilbert infill is now opt-in for eligible internal-solid-infill areas on the
  layer immediately after replaced Arc paths. It remains experimental and is not
  physically print-validated; later-layer speed treatment remains out of scope.
- Requests for different perimeter/infill selection are behavior changes, not
  confirmed defects. This plugin intentionally replaces eligible Bridge paths
  and leaves unsupported or disconnected features unchanged.

This audit covers the open reports visible during review, not every historical
report, every OrcaSlicer defect, or physical print quality. Automated tests do
not substitute for a physical print.

## PR #1 follow-up review — 2026-11-11

The later screenshot reported walls before Arcs regardless of "Print infill first"
and a Hilbert selection that appeared to do nothing. Both have reproducible code
causes: 0.2.4 always scheduled support at the layer tail; its Hilbert guard rejected
Orca-style retract/travel/unretract feature prefixes. Version 0.3.0 adds a print-order
choice while retaining the previous default, and processes eligible Hilbert infill
without discarding the original approach/departure. A further review fixed Hilbert
Z-state and density errors and checked both orders against existing real exports.

The H2D Z-hop report is covered by the G17/helical-travel regression. The reported
stock timelapse failure and a supposed one-wall-only restriction remain unconfirmed;
they are not claimed fixed. See docs/PR1_REVIEW.md and VALIDATION.md.
