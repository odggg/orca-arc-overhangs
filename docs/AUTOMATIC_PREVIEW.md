# Automatic slice preview — 0.4.0

The Arc Overhang tab no longer asks the user to export a file. Its sequence is:
enable the pipeline, slice the plate, inspect the generated support in the tab.

Orca emits GCodeExportFinished after closing and renaming its internal slice file,
even for an ordinary slice with no user-requested export. The handler reads that
successful event's path and runs the same process_text engine in memory. It never
writes the internal file or opens a Save dialog. Resolved settings are copied during
pipeline callbacks; no live slicing-graph references are retained.

## File access

Orca remembers approved read targets automatically; the plugin cannot add a
checkbox to Orca's permission dialog. Since 0.4.2 the declaration below covers
the entire model-cache tree on hosts supporting directory-tree grants (including
Orca 2.5.0). Approving just one temporary G-code path in an older plugin does not
approve the next project's different path. Reinstalling or updating a plugin can
require a new approval. No plugin code edits Orca's saved permissions.

During plugin registration, builds with `orca.request_permissions` ask for
read-only access to `<system temp>/orcaslicer_model/*`, where Orca 2.5 stores its
model backups and internal slice files. The request does not include write,
network or process permissions. Orca presents and stores the user's decision;
denying a declared permission aborts loading, as specified by the host API.

For custom/restored slice paths, revoked permissions or older hosts, a denied
read shows **Allow access / retry preview** in the tab. Clicking it retries the
host-provided path in the page callback so Orca can show its normal file-read
prompt. No file path is accepted from the page. Polling never retries a denied
read. A changed model, plate, preset, configuration or slice invalidates the
pending request. If prompts were suppressed, review read access in Orca's
Plugins dialog, then retry. The preview leaves the source file unchanged.

Lifecycle events are broadcast to loaded capabilities, including unselected
pipelines. Before reading a slice, Arc Overhang now checks both the exact process
pipeline selection and its own Enabled setting. Deselection discards pending
permission retries and clears stale preview data. If the host cannot provide
the selection, automatic preview reads are skipped. Explicit selected-pipeline
execution remains available, but a disabled capability returns before opening
the G-code even during postprocessing. Registration's one-time permission
declaration is separate from these slice callbacks.

Source: [Orca 2.5 permission registration](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.0/src/slic3r/plugin/PythonPluginBridge.cpp),
[saved permissions and directory-tree matching](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.0/src/slic3r/plugin/PluginAuditManager.cpp),
[model-cache layout](https://github.com/OrcaSlicer/OrcaSlicer/blob/v2.5.0/src/libslic3r/Model.cpp).

The declaration, denied-read/retry path and stale-request rejection are covered
by host-contract tests; the page button is covered by rendered browser tests.
A fresh-install native permission-dialog check for this change is still pending.

## Preview updates

The tab polls a lightweight revision/state endpoint every 1.5 seconds while visible.
Geometry is sent only when the revision changes; polling preserves settings drafts.
Slice starts, relevant model/plate/preset edits, successful settings saves and failed
or cancelled slices invalidate old geometry. Generation checks prevent an older
calculation from overwriting a later invalidation. The preset configuration dialog
hides the preview panel because only the main plugin tab has the report bridge.

Source evidence:
- https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/GCode.cpp
- https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/slic3r/GUI/BackgroundSlicingProcess.cpp
- https://github.com/OrcaSlicer/OrcaSlicer/wiki/lifecycle_events

Validation: ten lifecycle integration tests cover automatic generation, unchanged
source bytes, disabled/error/binary input, invalidation, revision polling, resolved
settings and a stale in-flight result. The browser test exercises live preview
refresh without discarding an unsaved setting and checks that no visible UI text
requests an export. Existing 70 engine tests and native configuration-bridge tests
pass. The installed Orca binary contains the required lifecycle symbols.

Still outstanding: an actual GUI slice with the plugin installed on
the supported Orca build, including any file-access permission behavior and timing.
The computer-control helper failed to start during development, so this host test
is not claimed. The layer player now includes every generated Arc/Wave block; the previous
eight-region, 240-path and 10,000-point cutoffs are removed.
Third-party postprocessors that change the G-code later can differ from this
read-only preview. The lifecycle callback currently adds its calculation time to
slicing; cancellation invalidation is checked when observable by the plugin.

## Layer selection and print playback

The main tab offers a layer dropdown/slider, a region dropdown with tool and path
count, and previous/next overhang buttons spanning all layers. The catalogue
contains metadata for every generated block. Only the selected block's geometry
is transferred to the page; replies are bound to the current slice revision.
Late replies after a selection or slice change are discarded.

Play/Pause, Restart, a scrubber, 1x/5x/20x/100x speed, a nozzle marker and optional
travel lines show the selected block. The current extrusion is orange and completed
paths are green. Changing regions, invalidating a slice or hiding the tab stops
playback. The complete region is shown initially; Play starts from the beginning.

Motion data is extracted after final G-code scheduling, with exact emitted XYZ,
feed rates, retraction/unretraction moves, Z hops, approach/return travels and
explicit G4 dwell times. Time is an estimate from distance/feed, not a firmware
simulation with acceleration or temperature-wait prediction. The default view is 2D, with an optional 3D orthographic projection.
Full-layer playback includes walls and infill in the final sequence; filters control
visibility. See [Workbench extensions](WORKBENCH.md).
Layer outlines remain simplified for context; support paths are not downsampled.

Four additional tests compare final motion coordinates and timing in both print
orders and Arc/Wave modes, cover Z hop and dwell, verify cancellation, and retain
18 regions across nine layers with 301 paths each (over 10,000 points). Browser
checks cover twelve selectable regions, lazy loading, playback/scrubbing, pause,
completion, layer slider, stale replies, travel visibility and invalidation.
