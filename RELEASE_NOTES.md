# Arc Overhang 1.0.2

- Fix the missing filament diameter error on printers that send T1100.
- Use the printed wall width to find anchors around a central column.
- Skip selected layers or retry individual bridges below the size limits. Anchoring and coverage checks still apply.
- Save and load local profiles, restore defaults and recalculate the plugin preview from the last slice.
