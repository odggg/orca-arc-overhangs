# Arc Overhang 0.4.9

- Keep Bambu part cooling consistent when G-code mixes `M106` and `M106 P1`.
- Show material starting points even when a slice generates no Arcs.
- Stop offering “Apply changes” after settings have already been saved; show when slicing is required.
- Preserve Orca's original bridge paths if GEOS reports a zero scale factor.
- Accept RRF tool queries such as `G10 P0`; include the command and line number for unsupported variants.
- Give more specific reasons when a bridge does not qualify for Arcs.
