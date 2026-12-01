"""Cooling windows and exposed-wall protection, checked against emitted moves."""
import runpy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'test-deps'), str(ROOT / 'dist')]
import arc_overhang as a
fixture = runpy.run_path(str(ROOT / 'tests.py'))['fixture']


def cooling_fixture(bambu=True):
    text = ('T1000\n' if bambu else '') + 'G90\nM83\nG1 X0 Y0 Z.2\nM106 S80\n'
    if bambu: text += 'M106 P2 S70\nM106 P3 S33\n'
    text += '; CHANGE_LAYER\n;TYPE:Bridge\n' + a.MARKER + 'BEGIN\n'
    text += 'G1 X1 Y0 E.1\nM107\nG1 X2 Y0 E.1\n' + a.MARKER + 'END\n'
    text += ';TYPE:Outer wall\nG1 X3 Y0 E.1\n'
    for z in ('.4', '.6', '.8'):
        text += f'; CHANGE_LAYER\nG1 Z{z}\n;TYPE:Internal solid infill\nM106 S50\nG1 X1 Y1 E.1\nM107\nG1 X2 Y1 E.1\n'
    return text + 'M107\nM106 P2 S0\nM104 S0\n' if bambu else text + 'M107\nM104 S0\n'


def physical_fans(text, default=1):
    """Independent physical-channel state, not the plugin's modal snapshots."""
    fans, samples, layer = {}, [], -1
    inside = False
    for line in text.splitlines():
        if line == '; CHANGE_LAYER': layer += 1
        if line == a.MARKER + 'BEGIN': inside = True
        if line == a.MARKER + 'END': inside = False
        cmd, words = a.command(line)
        if cmd in ('M106', 'M107'):
            fans[int(words.get('P', default))] = words.get('S', 255) if cmd == 'M106' else 0
        if cmd == 'G1' and 'X' in words and words.get('E', 0) > 0:
            samples.append((layer, inside, dict(fans)))
    return samples, fans


class ArcCoolingTests(unittest.TestCase):
    def test_full_cooling_overrides_off_commands_and_stops_after_two_layers(self):
        source = cooling_fixture()
        output = ''.join(a.full_arc_cooling(source.splitlines(True), a.configuration({})))
        samples, final = physical_fans(output)
        for layer, inside, fans in samples:
            if layer in (0, 1, 2):
                self.assertEqual((fans[1], fans[2]), (255, 255))
            else:
                self.assertNotEqual(fans[1], 255)
            self.assertEqual(fans[3], 33)
        self.assertEqual(final, physical_fans(source)[1])
        self.assertTrue(output.endswith('M107\nM106 P2 S0\nM104 S0\n'))

    def test_non_bambu_does_not_invent_auxiliary_fan(self):
        output = ''.join(a.full_arc_cooling(cooling_fixture(False).splitlines(True), a.configuration({})))
        self.assertNotIn('M106 P2', output)
        for layer, inside, fans in physical_fans(output, 0)[0]:
            if layer in (0, 1, 2): self.assertEqual(fans[0], 255)

    def test_other_m106_parameters_and_comments_are_preserved(self):
        source = cooling_fixture().replace('M107\nG1 X2', 'M106 P1 S0 B10 ; fan ramp\nG1 X2')
        output = ''.join(a.full_arc_cooling(source.splitlines(True), a.configuration({})))
        self.assertIn('M106 P1 S255 B10 ; fan ramp\n', output)

    def test_independent_percentages_on_non_bambu_channel(self):
        source = cooling_fixture(False).replace('M106 S80', 'M106 P4 S120\nM106 S80')
        cfg = a.configuration({'arc_part_percent': 60, 'arc_aux_percent': 20, 'arc_aux_channel': 'P4'})
        samples, final = physical_fans(''.join(a.full_arc_cooling(source.splitlines(True), cfg)), 0)
        self.assertTrue(all((s[0], s[4]) == (153, 51) for layer, _, s in samples if layer < 3))
        self.assertEqual(final, physical_fans(source, 0)[1])

    def test_named_klipper_fan_is_restored(self):
        source = cooling_fixture(False).replace('M106 S80', 'SET_FAN_SPEED FAN=side SPEED=0.2\nM106 S80')
        cfg = a.configuration({'arc_aux_percent': 75, 'arc_klipper_aux_name': 'side'})
        result = ''.join(a.full_arc_cooling(source.splitlines(True), cfg))
        self.assertIn('SET_FAN_SPEED FAN=side SPEED=0.75', result)
        self.assertEqual(result.count('SET_FAN_SPEED FAN=side SPEED=0.2'), 2)
        self.assertNotIn('M106 P2', result)

    def test_two_rings_lead_enclosed_roof_only(self):
        roof = a.Point(0, 0).buffer(10.4)
        hole = a.Point(0, 0).buffer(10)
        rim = roof.buffer(2).difference(hole)
        cfg = a.configuration({})
        printer = a.printer_settings(fixture().splitlines())
        paths, coverage = a.fill_polygon(roof, rim, cfg, printer, lambda:False)
        self.assertGreaterEqual(coverage, 90)
        self.assertEqual([p.geom_type for p in paths[:2]], ['LinearRing']*2)
        self.assertTrue(rim.buffer(.001).covers(paths[0]))
        self.assertTrue(paths[0].buffer(.21).covers(paths[1]))
        self.assertTrue(all(roof.covers(path) for path in paths))
        self.assertIsNone(a.fill_from_rim(roof,hole,cfg,printer,lambda:False))
        legacy, _ = a.fill_polygon(roof,rim,{**cfg,'arc_anchor_rings':False},printer,lambda:False)
        self.assertNotEqual(legacy[0].geom_type,'LinearRing')

    def test_ring_count_and_legacy_settings(self):
        roof = a.Point(0, 0).buffer(10.4)
        support = roof.buffer(2).difference(a.Point(0, 0).buffer(10))
        printer = a.printer_settings(fixture().splitlines())
        self.assertEqual(a.configuration({})['arc_anchor_rings'], 2)
        for value, count in ((False, 0), (True, 2), (0, 0), (1, 1), (3, 3), (6, 6)):
            with self.subTest(value=value):
                cfg = a.configuration({'arc_anchor_rings': value})
                self.assertEqual(cfg['arc_anchor_rings'], count)
                paths, coverage = a.fill_polygon(roof, support, cfg, printer, lambda: False)
                self.assertEqual(sum(p.geom_type == 'LinearRing' for p in paths), count)
                self.assertTrue(all(p.geom_type == 'LinearRing' for p in paths[:count]))
                self.assertGreaterEqual(coverage, 90)
        paths, coverage = a.fill_polygon(roof, support, a.configuration({'arc_anchor_rings': 1000}),
                                         printer, lambda: False)
        self.assertTrue(6 < len(paths) < 1000)
        self.assertTrue(all(p.geom_type == 'LinearRing' and roof.covers(p) for p in paths))
        self.assertGreaterEqual(coverage, 90)
        for value in (-1, 1.5, '2'):
            with self.assertRaises(ValueError):
                a.configuration({'arc_anchor_rings': value})

    def test_wave_opt_out_and_files_without_arcs_are_unchanged(self):
        lines = cooling_fixture().splitlines(True)
        for config in ({'arc_full_cooling': False}, {'overhang_mode': 'wave'}):
            self.assertEqual(a.full_arc_cooling(lines[:], a.configuration(config)), lines)
        plain = fixture().splitlines(True)
        self.assertEqual(a.full_arc_cooling(plain[:], a.configuration({})), plain)

    def test_other_tool_does_not_inherit_arc_cooling(self):
        source = cooling_fixture().replace('T1000\n', 'T0\n').replace('G1 Z.4\n', 'G1 Z.4\nT1\n')
        output = ''.join(a.full_arc_cooling(source.splitlines(True), a.configuration({})))
        for layer, inside, fans in physical_fans(output, 0)[0]:
            if layer > 0: self.assertNotEqual(fans[0], 255)

    def test_startup_absolute_extrusion_and_cancellation(self):
        source = 'G90\nM82\nG1 X0 Y0 Z.1\nG1 X1 E1\n' + cooling_fixture()
        a.full_arc_cooling(source.splitlines(True), a.configuration({}))
        with self.assertRaises(a.Cancelled):
            a.full_arc_cooling(source.splitlines(True), a.configuration({}), lambda: True)

    def test_old_settings_cannot_turn_generated_arc_fans_off(self):
        source = 'T1000\nM106 S0\nM106 P2 S77\nM106 P3 S33\n' + fixture()
        for order in a.CHOICES['print_order']:
            output, report = a.process_text(source, {'print_order': order, 'support_fan_override': True,
                'support_fan_percent': 0, 'initial_path_count': 3, 'initial_fan_percent': 0})
            self.assertEqual(report['replaced_features'], 1, report)
            arcs = [fans for _, inside, fans in physical_fans(output)[0] if inside]
            self.assertTrue(arcs)
            self.assertTrue(all(f[1] == f[2] == 255 and f[3] == 33 for f in arcs))

    def test_generated_arc_beads_stay_clear_at_small_spacing_and_large_overlap(self):
        source = fixture()
        for spacing in (.3, .95):
            output, report = a.process_text(source, {'wall_overlap_mm': 1.2,
                'arc_spacing_nozzle_ratio': spacing, 'minimum_coverage_percent': 80})
            self.assertEqual(report['replaced_features'], 1, report)
            model = a.layer_shape([f for f in a.parse(source.splitlines(True)) if f.layer == 1], .42)
            exposed = model.boundary.buffer(.21)
            generated, inside = [], False
            for i, line in enumerate(output.splitlines()):
                if line == a.MARKER + 'BEGIN': inside = True
                if inside: generated.append(i)
                if line == a.MARKER + 'END': inside = False
            indices = set(generated)
            paths = [a.segment(m) for f in a.parse(output.splitlines(True)) for m in f.moves
                     if m.index in indices and a.segment(m) is not None]
            self.assertTrue(paths)
            footprint = a.unary_union([path.buffer(.2) for path in paths])
            self.assertLess(footprint.intersection(exposed).area, .0001)

    def test_overlap_protects_exterior_and_hole_wall_beads(self):
        model = a.Polygon([(0, 0), (12, 0), (12, 12), (0, 12)],
                          holes=[[(5, 5), (7, 5), (7, 7), (5, 7)]])
        bridge = a.LineString([(2, 6), (3, 6)])
        exposed = model.boundary.buffer(.21)
        inner_wall = a.LineString([(4, 5), (4, 7)]).buffer(.21)
        regions = [a.bridge_region([bridge], model, .42, .6, overlap) for overlap in (0, .2, .8, 4)]
        for region in regions:
            self.assertLess(region.buffer(.3).intersection(exposed).area, 1e-8)
        self.assertLess(regions[0].intersection(inner_wall).area, 1e-8)
        self.assertGreater(regions[-1].intersection(inner_wall).area, .5)
        self.assertGreater(regions[-1].area, regions[0].area)


if __name__ == '__main__':
    unittest.main()
