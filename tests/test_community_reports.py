"""Regressions for Orca Cloud reports."""
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'test-deps'), str(ROOT / 'dist')]
import arc_overhang as a
fixture = runpy.run_path(str(ROOT / 'tests.py'))['fixture']


class DecemberReports(unittest.TestCase):
    def test_virtual_t1100_preserves_real_tool(self):
        for tool in (0, 1):
            source = f"T{tool}\nT1100\n" + fixture()
            output, report = a.process_text(source, resolved={"filament_diameter": [1.75, 1.75]})
            self.assertIn("T1100", output)
            self.assertEqual(report["replaced_features"], 1)
            self.assertEqual(report["region_results"][0]["tool"], tool)

    def test_central_column_seeds_only_within_the_printed_wall(self):
        from shapely.geometry import box
        pillar = a.Point(0, 0).buffer(7)
        printer = a.printer_settings(fixture().splitlines())
        for gap in (.14, .45):
            roof = box(-20, -20, 20, 20).difference(pillar.buffer(gap))
            result = a.fill_polygon(roof, pillar, a.configuration(), printer, lambda: False)
            if gap > .21:
                self.assertIsNone(result)
                continue
            paths, coverage = result
            self.assertGreaterEqual(coverage, 90)
            self.assertTrue(all(roof.buffer(.001).covers(path) for path in paths))
            self.assertLessEqual(a.Point(paths[0].coords[0]).distance(pillar), .21 + .19 + .019)

    def test_layer_exclusion_and_region_specific_retry(self):
        for bad in ("0", "3-1", "2.5", "3,", "-2"):
            with self.assertRaises(ValueError):
                a.configuration({"excluded_layers": bad})
        for mode in ("arc", "wave"):
            for support in ("integrated", "removable"):
                output, report = a.process_text(fixture(), {"excluded_layers":"2-4, 17",
                    "overhang_mode":mode, "support_mode":support})
                self.assertEqual(output, fixture())
                self.assertIn("Layer excluded", report["region_results"][0]["reason"])
        cfg = {"minimum_area_mm2": 10000}
        _, report = a.process_text(fixture(), cfg)
        cfg["region_exceptions"] = report["region_results"][0]["retry_key"]
        self.assertEqual(a.process_text(fixture(), cfg)[1]["replaced_features"], 1)
        self.assertEqual(a.process_text(fixture().replace("Z0.4", "Z0.6"), cfg)[1]["replaced_features"], 0)
        cfg["minimum_coverage_percent"] = 100
        self.assertEqual(a.process_text(fixture(), cfg)[0], fixture())


def bambu_fans_at_extrusions(text):
    """Physical fan oracle independent of the plugin's modal state parser."""
    fans, result = {}, []
    for line in text.splitlines():
        cmd, words = a.command(line)
        if cmd in ('M106', 'M107'):
            fans[int(words.get('P', 1))] = words.get('S', 255) if cmd == 'M106' else 0
        if cmd == 'G1' and 'X' in words and words.get('E', 0) > 0:
            result.append(dict(fans))
    return result


class CommunityReports(unittest.TestCase):
    def test_bambu_aliases_preserve_cooling_during_and_after_arcs(self):
        for off, on in (('M106 S0', 'M106 P1 S255'), ('M107 P1', 'M106 S255')):
            source = 'T1000\n' + off + '\nM106 P2 S77\nM106 P3 S33\n' + on + '\n' + fixture()
            for mode in ('arc', 'wave'):
                for order in a.CHOICES['print_order']:
                    for refined in (False, True):
                        with self.subTest(off=off, mode=mode, order=order, refined=refined):
                            output, report = a.process_text(source, {'overhang_mode': mode, 'print_order': order,
                                                                    'initial_path_count': int(refined),
                                                                    'initial_fan_percent': 100})
                            self.assertEqual(report['replaced_features'], 1)
                            fans = bambu_fans_at_extrusions(output)
                            self.assertTrue(fans)
                            self.assertTrue(all(s[1] == 255 and s[3] == 33 for s in fans))
                            self.assertTrue(all(s[2] in (77, 120, 255) for s in fans))

    def test_other_firmwares_keep_fan_channels_separate(self):
        source = 'M106 S90\nM106 P1 S150\n' + fixture()
        state = a.parse(source.splitlines(True))[0].moves[0].before
        self.assertEqual(dict(state.modal), {'fan:0': 'M106 P0 S90\n', 'fan:1': 'M106 P1 S150\n'})

    def test_material_starting_points_without_generated_arcs(self):
        source = fixture().replace('FEATURE: Bridge', 'FEATURE: Sparse infill')
        for text, settings in ((source, {}), (fixture(), {'minimum_area_mm2': 10000})):
            with self.subTest(settings=settings):
                output, report = a.process_text(text, settings, {'filament_type': ['ASA']})
                self.assertEqual(output, text)
                self.assertEqual(report['replaced_features'], 0)
                self.assertEqual(report['preview']['layers'], [])
                suggestion = report['preview']['suggestions'][0]
                self.assertEqual(suggestion['material'], 'ASA')
                self.assertEqual(suggestion['materials']['PLA']['support_fan_percent'], 100)

    def test_scale_factor_failure_keeps_original_bridge(self):
        source = fixture()
        with patch.object(a, 'fill_polygon', side_effect=a.GEOSException('IllegalArgumentException: Scale factor must be non-zero')):
            output, report = a.process_text(source)
        self.assertEqual(output, source)
        self.assertEqual(report['replaced_features'], 0)
        self.assertIn(a.TOPOLOGY_REASON, report['skip_reasons'])

    def test_rrf_tool_query_does_not_retract_or_change_temperatures(self):
        source = 'G10 P0 S240 R170\nG10 P0\n' + fixture()
        output, report = a.process_text(source)
        self.assertEqual(report['replaced_features'], 1)
        self.assertEqual(output.count('G10 P0\n'), 1)
        state = a.parse(output.splitlines(True))[0].moves[0].before
        self.assertFalse(state.firmware_retracted)
        self.assertEqual(dict(state.modal)['temperature:0'], 'G10 P0 S240\n')
        with self.assertRaisesRegex(a.UnsupportedGCode, 'line 2: G10 P0 X2'):
            a.parse(['G90\n', 'G10 P0 X2\n'])

    def test_round_overhang_on_both_reported_square_bases(self):
        from shapely.geometry import box
        roof = a.Point(0, 0).buffer(15.5, quad_segs=64)
        printer = a.printer_settings(fixture().splitlines())
        for width in (13, 15):
            with self.subTest(base_width=width):
                support = box(-width / 2, -width / 2, width / 2, width / 2)
                result = a.fill_polygon(roof, support, a.configuration({}), printer, lambda: False)
                self.assertIsNotNone(result)
                paths, coverage = result
                self.assertGreaterEqual(coverage, 90)
                self.assertIsNotNone(a.anchor_arc_paths(paths, support, .38, .42))
                self.assertTrue(all(roof.buffer(.01).covers(path) for path in paths))


if __name__ == '__main__':
    unittest.main()
