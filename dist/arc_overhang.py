# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=1.26,<3", "shapely>=2.0,<3"]
#
# [tool.orcaslicer.plugin]
# name = "Arc Overhang"
# description = "Concentric arc overhangs for OrcaSlicer 2.5. GPL-3.0; based on Kelsch, Nicolai Wachenschwan and Steven McCulloch."
# author = "Kelsch / Nicolai Wachenschwan / Steven McCulloch; Orca 2.5 adaptation"
# version = "1.0.2"
# ///
"""Arc Overhang for OrcaSlicer 2.5. Modified 2026-10-24.
GPL-3.0, no warranty. See LICENSE in the source distribution.
Geometry derived from Kelsch/arc-overhang-orcaslicer-integration,
commit 0693ef29a0eb3e96fdc336841cd714e071f3ed9a.
Original idea: Steven McCulloch; slicer integration: Nicolai Wachenschwan;
Orca integration: Kelsch. New parser, configuration and plugin adapter.
"""
from __future__ import annotations
import hashlib
import json
import math
import os
import random
import re
import tempfile
import warnings
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
import numpy as np
import shapely
from shapely import Point, Polygon, LineString, MultiLineString, MultiPolygon, GeometryCollection
from shapely.errors import GEOSException, TopologicalError
from shapely.ops import nearest_points, linemerge, unary_union, polygonize

class Arc:

    def __init__(self, center: Point, r: float, kwargs: dict={}) -> None:
        self.center = center
        self.r = r
        self.pointsPerCircle = kwargs.get('PointsPerCircle', 80)
        self.parameters = kwargs

    def setPoly(self, poly: Polygon) -> None:
        self.poly = poly

    def extractArcBoundary(self) -> LineString | list:
        circ = getattr(self, '_circle', None)
        if circ is None:
            circ = create_circle(self.center, self.r, self.pointsPerCircle)
        trueArc = self.poly.boundary.intersection(circ.boundary.buffer(0.01))
        if trueArc.geom_type == 'MultiLineString':
            merged = linemerge(trueArc)
        elif trueArc.geom_type == 'LineString':
            self.arcline = trueArc
            return trueArc
        else:
            merged = linemerge(MultiLineString([l for l in trueArc.geoms if l.geom_type == 'LineString']))
        if merged.geom_type == 'LineString':
            self.arcline = merged
            return merged
        elif merged.geom_type == 'MultiLineString':
            arcList = []
            for ls in merged.geoms:
                arc = Arc(self.center, self.r, self.parameters)
                arc.arcline = ls
                arcList.append(arc)
            return arcList
        else:
            pass
            raise ValueError('ArcBoundary merging Error')

    def generateConcentricArc(self, startpt: Point, remainingSpace: Polygon | MultiPolygon) -> Polygon:
        circ = create_circle(startpt, self.r, self.pointsPerCircle)
        self._circle = circ if startpt is self.center else None
        arc = polygonal_area(circ.intersection(remainingSpace))
        self.poly = arc
        return arc

def midpoint(p1: Point, p2: Point):
    return Point((p1.x + p2.x) / 2, (p1.y + p2.y) / 2)

def getStartPtOnLS(ls: LineString, kwargs: dict={}, choseRandom: bool=False) -> Point:
    if ls.geom_type == 'MultiLineString' or ls.geom_type == 'GeometryCollection':
        lengths = []
        for lss in ls.geoms:
            if lss.geom_type == 'LineString':
                lengths.append(lss.length)
            else:
                pass
                lengths.append(0)
        lsidx = np.argmax(lengths)
        if not isinstance(lsidx, (int, np.integer)):
            try:
                lsidx = lsidx[0]
            except:
                pass
                lsidx = 0
        ls = ls.geoms[lsidx]
    if len(ls.coords) < 2:
        warnings.warn('Start LineString with <2 Points invalid')
        pass
        raise ValueError('Start LineString with <2 Points invalid')
    if len(ls.coords) == 2:
        return midpoint(Point(ls.coords[0]), Point(ls.coords[1]))
    scores = []
    curLength = 0
    pts = [Point(p) for p in ls.coords]
    if choseRandom:
        return kwargs['_rng'].choice(pts)
    coords = [np.array(p) for p in ls.coords]
    for idp, p in enumerate(pts):
        if idp == 0 or idp == len(pts) - 1:
            scores.append(0)
            continue
        curLength += p.distance(pts[idp - 1])
        relLength = curLength / ls.length
        lengthscore = 1 - np.abs(relLength - 0.5)
        v1 = coords[idp] - coords[idp - 1]
        v2 = coords[idp + 1] - coords[idp]
        if np.linalg.norm(v1) > 0 and np.linalg.norm(v2) > 0:
            v1 = v1 / np.linalg.norm(v1)
            v2 = v2 / np.linalg.norm(v2)
            anglescore = np.abs(np.sin(np.arccos(np.clip(np.dot(v1, v2), -1.0, 1.0))))
            anglescore *= kwargs.get('CornerImportanceMultiplier', 1)
            scores.append(lengthscore + anglescore)
        else:
            scores.append(lengthscore)
    maxIndex = scores.index(max(scores))
    return pts[maxIndex]

def move_toward_point(start_point: Point, target_point: Point, distance: float) -> Point:
    """Moves a point a set distance toward another point"""
    dx = target_point.x - start_point.x
    dy = target_point.y - start_point.y
    magnitude = (dx ** 2 + dy ** 2) ** 0.5
    if magnitude == 0:
        return start_point
    dx /= magnitude
    dy /= magnitude
    return Point(start_point.x + dx * distance, start_point.y + dy * distance)

def redistribute_vertices(geom: LineString | MultiLineString, distance: float) -> LineString | MultiLineString:
    if geom.geom_type == 'LineString':
        num_vert = int(round(geom.length / distance))
        if num_vert == 0:
            num_vert = 1
        return LineString([geom.interpolate(float(n) / num_vert, normalized=True) for n in range(num_vert + 1)])
    elif geom.geom_type == 'MultiLineString':
        parts = [redistribute_vertices(part, distance) for part in geom.geoms]
        return type(geom)([p for p in parts if not p.is_empty])
    else:
        warnings.warn('unhandled geometry %s', (geom.geom_type,))
        return geom

def generateMultipleConcentricArcs(startpt: Point, rMin: float, rMax: float, boundaryLineString: LineString, remainingSpace: Polygon | MultiPolygon, kwargs={}) -> list:
    arcs = []
    r = rMin
    while r <= rMax:
        if kwargs.get('_cancelled', lambda: False)():
            raise Cancelled('Cancelled.')
        arcObj = Arc(startpt, r, kwargs=kwargs)
        arc = arcObj.generateConcentricArc(startpt, remainingSpace)
        if arc.intersects(boundaryLineString) and (not kwargs.get('UseLeastAmountOfCenterPoints', False)):
            break
        if arc.is_empty or arc.area < 1e-10:
            break
        arcs.append(arcObj)
        r += kwargs.get('ArcWidth')
    return arcs

def getArcBoundarys(concentricArcs: list) -> list:
    """Handle arcs composited from multiple parts"""
    boundarys = []
    for arc in concentricArcs:
        arcLine = arc.extractArcBoundary()
        if type(arcLine) == type([]):
            for arc in arcLine:
                boundarys.append(arc.arcline)
        else:
            boundarys.append(arcLine)
    return boundarys

"""Local workbench geometry, display data and opt-in print strategies."""

def adaptive_order(paths, support, width, cancelled=lambda: False):
    """Choose only paths attached to already deposited material; prefer connected branches."""
    remaining = list(paths)
    result = []
    printed = support.buffer(width * .05)
    last = None
    while remaining:
        if cancelled(): raise Cancelled('Cancelled.')
        eligible = [(i, path) for i, path in enumerate(remaining)
                    if Point(path.coords[0]).distance(printed) <= width * .55]
        if not eligible:
            # Preserve the engine's dependency order if no candidate can be proven attached.
            result.extend(remaining)
            break
        anchor_area = printed.buffer(width * .5)

        def score(item):
            _, path = item
            anchor = path.intersection(anchor_area).length
            connected = path.distance(last) <= width if last is not None else False
            return (not connected, -anchor, path.length, item[0])
        index, path = min(eligible, key=score)
        remaining.pop(index)
        result.append(path)
        printed = printed.union(path.buffer(width * .5))
        last = path
    return result


def emit_refined_arcs(arcs, before, after, cfg, printer, restore, pre, post, support=None):
    wave = cfg['overhang_mode'] == 'wave'
    diameter = printer['nozzle_diameter']
    volume = cfg['wave_flow_mm3_per_mm'] if wave else math.pi * (diameter / 2) ** 2 * cfg['flow_multiplier']
    e_ratio = volume / (math.pi * (printer['filament_diameter'] / 2) ** 2) * printer['filament_flow_ratio']
    speed = cfg['wave_speed_mm_s'] if wave else cfg['arc_speed_mm_s']
    travel = (cfg['wave_travel_speed_mm_s'] if wave else cfg['travel_speed_mm_s']) * 60
    retract = cfg['wave_end_retract_mm'] if wave and cfg['wave_end_retract_mm'] else cfg['retract_length_mm']
    retract_feed = cfg['retract_speed_mm_s'] * 60
    z, hop = before.z, cfg['z_hop_mm']
    modal = dict(before.modal)
    # Resolve against wrappers as well as the incoming state.
    for line in pre:
        cmd, words = command(line)
        if cmd == 'M106':
            channel = int(words.get('P', before.default_fan))
            modal[f'fan:{channel}'] = f"M106 P{channel} S{words.get('S', 255):g}\n"
        update_motion_modal(modal, cmd, words)
    out = [MARKER + 'BEGIN\n', ';TYPE:Bridge\n', *pre]
    acceleration = modal.get('acceleration')
    if cfg['support_acceleration_mm_s2'] and acceleration:
        prefix = 'SET_VELOCITY_LIMIT ACCEL=' if acceleration.startswith('SET_VELOCITY_LIMIT') else 'M204 S'
        out.append(f"{prefix}{cfg['support_acceleration_mm_s2']:g}\n")
    fan_key = next((key for key in ('fan:0', 'fan:1') if key in modal), None)
    old_fan = modal.get(fan_key)
    def fan(percent):
        if fan_key:
            out.append(f"M106 P{fan_key.split(':')[1]} S{round(percent*2.55)}\n")
    last_path = None
    printed = GeometryCollection()
    def retract_travel(coords, allow_connected=False):
        nonlocal last_path
        connected = (allow_connected and last_path is not None and cfg['connected_travel_mm'] > 0
                     and math.dist(last_path.coords[-1], coords) <= cfg['connected_travel_mm']
                     and printed.buffer(diameter * .25).covers(LineString([last_path.coords[-1], coords])))
        if not connected:
            if retract:
                out.append(f'G1 E{-retract:.7f} F{retract_feed:.2f}\n')
            if last_path is not None and cfg['wipe_mm']:
                end = last_path.length
                # Follow the existing curve backwards, never a shortcut across it.
                points = list(last_path.coords)
                distance = 0.0
                for a, b in zip(reversed(points[1:]), reversed(points[:-1])):
                    length = math.dist(a, b)
                    remain = min(length, cfg['wipe_mm'] - distance)
                    if remain <= 0: break
                    ratio = remain / max(length, 1e-12)
                    x, y = (a[j] + (b[j] - a[j]) * ratio for j in (0, 1))
                    out.append(f'G1 X{x:.5f} Y{y:.5f} F{travel:.2f}\n')
                    distance += remain
            if hop: out.append(f'G1 Z{z+hop:.5f} F{travel:.2f}\n')
        out.append(f'G1 X{coords[0]:.5f} Y{coords[1]:.5f} F{travel:.2f}\n')
        if not connected:
            if hop: out.append(f'G1 Z{z:.5f} F{travel:.2f}\n')
            if retract: out.append(f'G1 E{retract:.7f} F{retract_feed:.2f}\n')
    distances=[arc.distance(arcs[0]) for arc in arcs] if arcs else []
    furthest=max(distances,default=0)
    for i, arc in enumerate(arcs):
        initial = i < cfg['initial_path_count']
        flow = cfg['initial_flow_percent'] / 100 if initial else 1.0
        if initial: fan(cfg['initial_fan_percent'])
        elif cfg['support_fan_override']: fan(cfg['support_fan_percent'])
        elif old_fan: out.append(old_fan)
        nominal = speed if wave else max(cfg['minimum_arc_speed_mm_s'], min(speed, arc.length / cfg['minimum_arc_time_s']))
        nominal *= 1 - (1 - cfg['far_speed_percent'] / 100) * distances[i] / max(furthest,1e-9)
        if printer.get('max_volumetric_speed'):
            nominal = min(nominal, printer['max_volumetric_speed'] / (volume * flow * printer['filament_flow_ratio']))
        path_e = e_ratio * flow
        if not wave and arc.geom_type == "LinearRing":
            out.append("; Rim anchor ring\n")
            nominal = min(nominal, 5.0)
            path_e = anchor_filament_per_mm(printer)
        coords = list(arc.coords)
        retract_travel(coords[0], True)
        out.append(f'; Arc {i+1}\nG1 F{nominal*60:.2f}\n')
        # Only coast at an endpoint not close to any other path's deposited footprint.
        end_free = support is not None and Point(coords[-1]).distance(support) > diameter*.5 and all(j == i or Point(coords[-1]).distance(other) > diameter * .6 for j, other in enumerate(arcs))
        coast = min(cfg['edge_coast_mm'], arc.length * .1) if end_free else 0
        cutoff, walked = arc.length - coast, 0.0
        ink=[]
        for a, b in zip(coords, coords[1:]):
            length = math.dist(a, b)
            if length <= 1e-9: continue
            printed_length = max(0.0, min(length, cutoff - walked))
            if 1e-9 < printed_length < length - 1e-9:
                q = tuple(a[j] + (b[j]-a[j])*printed_length/length for j in (0,1))
                ink.append(LineString([a,q]))
                out.append(f'G1 X{q[0]:.5f} Y{q[1]:.5f} E{printed_length*path_e:.7f}\n')
                out.append(f'G1 X{b[0]:.5f} Y{b[1]:.5f}\n')
            else:
                if printed_length > 0: ink.append(LineString([a,b]))
                extrusion = f' E{printed_length*path_e:.7f}' if printed_length > 0 else ''
                out.append(f'G1 X{b[0]:.5f} Y{b[1]:.5f}{extrusion}\n')
            walked += length
        cooling=max(0,cfg['path_cooling_s']-arc.length/max(nominal,1e-9))
        if cooling: out.append(f'G4 P{math.ceil(cooling*1000)}\n')
        last_path = arc
        printed = printed.union(unary_union(ink).buffer(diameter*.5))
    retract_travel((restore.x, restore.y))
    if old_fan: out.append(old_fan)
    if cfg['support_acceleration_mm_s2'] and acceleration: out.append(acceleration)
    out.extend(post)
    out.extend([f'G92 E{restore.e:.7f}\nG1 F{restore.feed:.2f}\n', MARKER+'END\n'])
    return out


def preview_role(role):
    if 'overhang' in role: return 'overhang'
    if 'outer' in role or 'external perimeter' in role: return 'outer'
    if 'inner' in role or role == 'perimeter': return 'inner'
    if 'bridge' in role: return 'bridge'
    if 'sparse' in role: return 'infill'
    if 'solid' in role: return 'solid'
    if 'top' in role or 'bottom' in role: return 'surface'
    if 'gap' in role: return 'gap'
    if 'brim' in role or 'skirt' in role: return 'brim'
    return 'other'


def layer_contexts(lines, cancelled=lambda: False, wanted=None, features=None):
    """Exact final layer playback, sharing one copy across all regions on a layer."""
    if features is None:
        features = parse(lines, cancelled)
    generated, inside = set(), False
    for i, line in enumerate(lines):
        if line.strip() == MARKER+'BEGIN': inside = True
        if inside: generated.add(i)
        if line.strip() == MARKER+'END': inside = False
    contexts = {}
    for feature in features:
        if feature.layer < 0 or wanted is not None and feature.layer+1 not in wanted: continue
        key = str(feature.layer+1)
        entry = contexts.setdefault(key, dict(paths=[], motions=[], roles=[], tools=[], duration=0.0))
        active, last_role = None, None
        moves_by_index = {move.index: move for move in feature.moves}
        for index in range(feature.start,feature.end):
            if index not in moves_by_index:
                cmd, words = command(lines[index])
                if cmd == 'G4' and entry['motions']:
                    position=entry['motions'][-1][3:6]
                    seconds=max(0,words.get('S',words.get('P',0)/1000))
                    entry['motions'].append([*position,*position,seconds,2,-1,-1]);entry['duration']+=seconds
                continue
            move=moves_by_index[index]
            if cancelled(): raise Cancelled('Cancelled.')
            origin = [move.before.x, move.before.y, move.before.z]
            target = [move.after.x, move.after.y, move.after.z]
            if any(v is None or not math.isfinite(v) for v in origin+target): continue
            role = 'support' if move.index in generated else preview_role(feature.role)
            points = list(arc_polyline(move).coords) if move.command in ('G2','G3') else [origin[:2], target[:2]]
            if points is None: points = [origin[:2], target[:2]]
            xyz = [[float(p[0]), float(p[1]), origin[2]+(target[2]-origin[2])*i/max(1,len(points)-1)] for i,p in enumerate(points)]
            distance = sum(math.dist(a,b) for a,b in zip(xyz,xyz[1:]))
            if distance <= 1e-9 and abs(move.delta_e) <= 1e-9: continue
            kind = 1 if distance > 1e-9 and move.delta_e > 0 else 0 if distance > 1e-9 else 2
            if kind == 1 and (active is None or last_role != role or entry['paths'][active][-1] != xyz[0]):
                active = len(entry['paths']);entry['paths'].append([xyz[0]])
                entry['roles'].append(role);entry['tools'].append(move.after.tool)
            if kind != 1: active = None
            last_role = role
            for a,b in zip(xyz,xyz[1:]):
                seconds = (math.dist(a,b) if distance > 1e-9 else abs(move.delta_e))/max(move.after.feed/60,1e-9)
                if kind == 1: entry['paths'][active].append(b)
                entry['motions'].append([*a,*b,seconds,kind,active if active is not None else -1,len(entry['paths'][active])-1 if active is not None else -1])
                entry['duration'] += seconds
    # Context animation is movement time; stationary firmware/temperature waits aren't predicted.
    return contexts


def profile_suggestions(lines, resolved, tool):
    printer = printer_settings(lines, resolved, tool)
    raw = {}
    for line in lines:
        match = re.match(r'^;\s*(\w+)\s*=\s*(.*?)\s*$', line)
        if match: raw[match[1]] = match[2]
    raw.update({k:v for k,v in (resolved or {}).items() if v is not None})
    material = raw.get('filament_type', 'Unknown')
    if isinstance(material, str): material = re.split('[;,]',material)
    if isinstance(material,(list,tuple)): material = material[tool] if tool < len(material) else 'Unknown'
    material = str(material).strip('[]" ')
    family = next((f for f in ('PLA','PETG','ABS','ASA','TPU','PA','PC') if material.upper().startswith(f)), 'Unknown')
    try: fan_limit = scalar(raw.get('fan_max_speed', 100), 'fan_max_speed', tool)
    except UnsupportedGCode: fan_limit = 100
    if not isinstance(fan_limit, float): fan_limit = 100
    fan_limit = max(0,min(100,fan_limit))
    starting_points = {'PLA':(2,100),'PETG':(1.5,80),'ABS':(1,30),'ASA':(1,30),'TPU':(.8,70),'PA':(1,30),'PC':(1,20)}
    def values_for(selected, automatic=False):
        speed, fan = starting_points.get(selected,(1,50))
        speed *= min(1.5,max(.5,printer['nozzle_diameter']/.4))
        cap = printer['max_volumetric_speed']
        if cap: speed = min(speed, cap/(math.pi*(printer['nozzle_diameter']/2)**2*1.35*printer['filament_flow_ratio']))
        return {'arc_speed_mm_s':round(speed,3), 'minimum_arc_speed_mm_s':round(min(.5,speed),3),
                'wave_speed_mm_s':round(speed,3), 'support_fan_override':True,
                'support_fan_percent':min(fan,fan_limit) if automatic else fan,
                'peel_gap_mm':round(min(.15,printer['layer_height']*.5),3)}
    return dict(tool=tool, material=material, family=family, nozzle=printer['nozzle_diameter'],
                layer_height=printer['layer_height'], fan_limit=fan_limit, values=values_for(family,True),
                materials={name:values_for(name) for name in starting_points},
                note='Starting points for a test print, not calibrated material profiles. Review before applying.')


def empty_slice_preview(report, lines, cfg, resolved, cancelled, features):
    """Material suggestions do not depend on successful Arc generation."""
    report['preview'] = {'schema': 2, 'layers': [], 'limited': False, 'settings': dict(cfg)}
    try:
        enrich_preview(report, lines, cfg, resolved, cancelled, features)
    except Cancelled:
        raise
    except Exception:
        report['preview_error'] = 'Material starting points are unavailable for this slice.'


def enrich_preview(report, lines, cfg, resolved, cancelled, features=None):
    preview = report['preview']
    wanted={r['layer'] for r in preview['layers']}
    if features is None:
        features = parse(lines, cancelled)
    all_context = layer_contexts(lines, cancelled, wanted|{layer-1 for layer in wanted}, features) if wanted else {}
    preview['contexts'] = {}
    tools = sorted({move.after.tool for feature in features if feature.layer >= 0
                    for move in feature.moves if segment(move) is not None})
    suggestions = {}
    for tool in tools:
        if cancelled(): raise Cancelled('Cancelled.')
        try:
            suggestions[tool] = profile_suggestions(lines, resolved, tool)
        except UnsupportedGCode as error:
            preview['suggestion_error'] = str(error)
    for region in preview['layers']:
        layer = region['layer']; key = str(layer)
        context = all_context.get(key, dict(paths=[],motions=[],roles=[],tools=[],duration=0))
        previous = all_context.get(str(layer-1), {})
        preview['contexts'][key] = {**context, 'previous':previous.get('paths',[]), 'path_count':len(context['paths'])}
        width = printer_settings(lines,resolved,region['tool'])['nozzle_diameter']
        deposited = unary_union([LineString(p).buffer(width*.5) for p in region['paths'] if len(p)>1])
        region['deposited_area_mm2'] = round(deposited.area,2)
        region['coverage_percent'] = report.get('minimum_coverage_percent')
    preview['suggestions'] = list(suggestions.values())


def slowdown_above_support(lines, cfg, cancelled, resolved=None):
    """Split extrusion at region boundaries; fitted arcs use 0.01 mm chord tolerance."""
    features = parse(lines,cancelled)
    inside = False; generated = set()
    for i,line in enumerate(lines):
        if line.strip()==MARKER+'BEGIN': inside=True
        if inside: generated.add(i)
        if line.strip()==MARKER+'END': inside=False
    zones = {}
    nozzles = {}
    for f in features:
        for m in f.moves:
            if m.index not in generated:
                continue
            line = segment(m)
            if line is not None:
                tool = m.after.tool
                if tool not in nozzles:
                    nozzles[tool] = printer_settings(lines, resolved, tool)['nozzle_diameter']
                zones.setdefault((f.layer, tool), []).append(line.buffer(nozzles[tool] / 2))

    by_target = {}
    for (layer, tool), strokes in zones.items():
        zone = unary_union(strokes)
        for offset in range(1, cfg['upper_slowdown_layers'] + 1):
            by_target.setdefault((layer + offset, tool), []).append(zone)

    # The footprint and its boundary are shared by all moves on this layer/tool.
    target_geometry = {}
    edits = []
    for f in features:
        if f.layer < 0:  # Start G-code can use absolute extrusion to purge.
            continue
        for m in f.moves:
            if cancelled():
                raise Cancelled('Cancelled.')
            key = (f.layer, m.after.tool)
            if key not in by_target or m.index in generated or m.before.z != m.after.z:
                continue
            line = segment(m)
            if line is None:
                continue
            if key not in target_geometry:
                zone = polygonal_area(unary_union(by_target[key]))
                target_geometry[key] = (zone, zone.boundary)
            zone, boundary = target_geometry[key]
            intersections = line.intersection(boundary)
            cuts=[0.0,line.length]
            if m.command in ('G2','G3'):
                cumulative=0
                for a,b in zip(line.coords,list(line.coords)[1:]):
                    cumulative+=math.dist(a,b);cuts.append(cumulative)
            if not intersections.is_empty:
                geometries=list(intersections.geoms) if hasattr(intersections,'geoms') else [intersections]
                for part in geometries:
                    if part.geom_type=='Point': cuts.append(line.project(part))
                    elif part.geom_type=='LineString': cuts.extend(line.project(Point(p)) for p in part.coords)
            cuts=sorted(set(round(c,10) for c in cuts))
            if not any(zone.covers(line.interpolate((a+b)/2)) for a,b in zip(cuts,cuts[1:])): continue
            out=[]; emitted=0
            for i,(a,b) in enumerate(zip(cuts,cuts[1:])):
                if b-a<1e-9: continue
                point=line.interpolate(b)
                slow=zone.covers(line.interpolate((a+b)/2))
                feed=m.after.feed*(cfg['upper_speed_percent']/100 if slow else 1)
                extrusion=m.delta_e-emitted if i==len(cuts)-2 else m.delta_e*(b-a)/line.length
                emitted+=extrusion
                out.append(f'G1 X{point.x:.5f} Y{point.y:.5f} E{extrusion:.9f} F{feed:.3f}\n')
            out.append(f'G1 F{m.after.feed:.3f}\n')
            edits.append((m.index,out))
    for i,out in reversed(edits): lines[i:i+1]=out
    return ''.join(lines).splitlines(keepends=True),len(edits)


def try_upper_slowdown(lines, cfg, cancelled, resolved, report):
    try:
        return slowdown_above_support(lines, cfg, cancelled, resolved)
    except TOPOLOGY_ERRORS as error:
        if not is_topology_error(error):
            raise
        # Slowdown calculates all edits before applying any of them.
        report['skip_reasons']['Upper-layer slowdown geometry could not be calculated'] = 1
        return lines, 0


def full_arc_cooling(lines, cfg, cancelled=lambda: False):
    """Apply cooling after relocation, preserving fan state outside Arc windows."""
    if not cfg['arc_full_cooling'] or cfg['overhang_mode'] != 'arc':
        return lines
    generated = set()
    inside = False
    for i, line in enumerate(lines):
        if line.strip() == MARKER + 'BEGIN': inside = True
        if inside: generated.add(i)
        if line.strip() == MARKER + 'END': inside = False
    if not generated:
        return lines
    features = parse(lines, cancelled)
    moves = [(f.layer, m) for f in features for m in f.moves]
    targets = {(layer + offset, m.after.tool)
               for layer, m in moves if m.index in generated and m.delta_e > 0
               for offset in (0, 1, 2)}
    # Do not invent an auxiliary channel on printers whose G-code never uses it.
    has_aux = any(command(line)[0] in ('M106', 'M107') and command(line)[1].get('P') == 2
                  for line in lines)
    windows, run = [], []
    def flush():
        if run:
            windows.append((run[0], run[-1]))
            run.clear()
    for layer, move in moves:
        if cancelled(): raise Cancelled('Cancelled.')
        if layer < 0:
            continue
        if run and move.after.tool != run[-1].after.tool:
            flush()
        # Cooling does not need geometry or relative-E conversion. Start/end
        # purges may use absolute extrusion outside the generated region.
        if (move.delta_e <= 0 or None in (move.before.x, move.before.y, move.after.x, move.after.y)
                or (move.command not in ('G2', 'G3') and
                    (move.before.x, move.before.y) == (move.after.x, move.after.y))):
            continue
        if move.index in generated or (layer, move.after.tool) in targets:
            run.append(move)
        else:
            flush()
    flush()
    name = cfg['arc_klipper_aux_name']
    named_commands = {}
    if name:
        for i, line in enumerate(lines):
            tokens = line.partition(';')[0].split()
            if tokens and tokens[0].upper() == 'SET_FAN_SPEED':
                args = {key.upper(): value for token in tokens[1:] if '=' in token
                        for key, value in [token.split('=', 1)]}
                if args.get('FAN') == name:
                    named_commands[i] = line
    for first, last in reversed(windows):
        channel = first.before.default_fan
        speeds = {channel: round(255 * cfg["arc_part_percent"] / 100)}
        mapping = cfg["arc_aux_channel"]
        aux = 2 if mapping == "auto" and (channel == 1 or has_aux) else None
        if mapping.startswith("P"):
            aux = int(mapping[1:])
        if not name and aux is not None and aux != channel:
            speeds[aux] = round(255 * cfg["arc_aux_percent"] / 100)
        # Default-fan aliases are resolved by the same firmware discriminator
        # as the parser. Never change chamber fans or tool/temperature commands.
        body = []
        named_speed = f'SET_FAN_SPEED FAN={name} SPEED={cfg["arc_aux_percent"]/100:g}\n'
        for index in range(first.index, last.index + 1):
            line = lines[index]
            if index in named_commands:
                body.append(named_speed)
                continue
            cmd, words = command(line)
            fan = int(words.get('P', channel))
            if cmd in ('M106', 'M107') and fan in speeds:
                # Preserve other fan parameters and comments (e.g. firmware
                # inversion/ramp settings); only override the requested speed.
                if cmd == 'M106':
                    code, sep, comment = line.partition(';')
                    code, changed = re.subn(r'[Ss]\s*' + NUMBER, f'S{speeds[fan]}', code.rstrip())
                    if not changed: code += f' S{speeds[fan]}'
                    body.append(code + (' ;' + comment.rstrip('\r\n') if sep else '') + '\n')
                else:
                    body.append(f'M106 P{fan} S{speeds[fan]}\n')
            else:
                body.append(line)
        restore = dict(last.after.modal)
        start = ['; Arc cooling: 100%\n' if all(v == 255 for v in speeds.values()) else '; Arc cooling\n'] + [f'M106 P{fan} S{speed}\n' for fan, speed in speeds.items()]
        end = [restore.get(f'fan:{fan}', f'M106 P{fan} S0\n') for fan in speeds]
        if name:
            start.append(named_speed)
            previous = next((line for i, line in reversed(named_commands.items()) if i <= last.index), None)
            end.append(previous or f'SET_FAN_SPEED FAN={name} SPEED=0\n')
        lines[first.index:last.index + 1] = start + body + end
    return lines


def process_removable(text, cfg, resolved, cancelled):
    """Conservative detachable floor: insert above layer n-2, before layer n-1 exists.

    The original bridge is retained. Reject unavailable space, changing tools at
    the insertion, variable/nonplanar layers and uncertain command state.
    """
    lines=text.splitlines(keepends=True);features=parse(lines,cancelled)
    by_layer={}
    for f in features: by_layer.setdefault(f.layer,[]).append(f)
    report=dict(replaced_features=0,generated_arcs=0,skipped_features=0,minimum_coverage_percent=None,
                bridge_features=0,hilbert_features=0,retimed_features=0,print_order=cfg['print_order'],
                skip_reasons={},removable_floors=0,region_results=[])
    edits=[];records=[]; occupied={}
    excluded = layer_ranges(cfg["excluded_layers"])
    for f in features:
        if f.role not in ('bridge','bridge infill','internal bridge'): continue
        report['bridge_features']+=1
        if any(lo <= f.layer + 1 <= hi for lo, hi in excluded):
            record_kept_region(report, f.layer, "Layer excluded in Fine tuning")
            continue
        try:
            if cancelled(): raise Cancelled('Cancelled.')
            moves=[m for m in f.moves if segment(m) is not None]
            if not moves: continue
            tool=moves[0].after.tool;p=printer_settings(lines,resolved,tool);h=p['layer_height'];width=p['outer_wall_line_width']
            target_z=moves[0].after.z;floor_z=target_z-h-cfg['peel_gap_mm']
            if f.layer<2 or not 0<cfg['peel_gap_mm']<h: raise ValueError('Removable floor needs two lower layers and a gap smaller than layer height')
            if not cfg['z_min_mm']<=target_z<=cfg['z_max_mm']: continue
            if any(m.after.tool!=tool or m.after.z!=target_z or m.before.z!=target_z for m in moves): raise ValueError('Removable target changes tool or height')
            previous_moves=[m for g in by_layer.get(f.layer-1,[]) for m in g.moves if segment(m) is not None]
            if not previous_moves or any(abs(m.after.z-(target_z-h))>1e-4 for m in previous_moves): raise ValueError('Removable floor requires uniform layer heights')
            base_features=by_layer.get(f.layer-2,[])
            base_moves=[m for g in base_features for m in g.moves]
            if not base_moves: raise ValueError('No earlier insertion point')
            anchor=base_moves[-1];state=anchor.after
            if state.tool!=tool or is_retracted(state) or not state.relative_e or not state.absolute_xyz or None in (state.x,state.y,state.z): raise ValueError('Insertion point has incompatible tool or motion state')
            if any(m.after.z is None or m.after.z>floor_z for g in base_features for m in g.moves if segment(m) is not None): raise ValueError('Earlier layer rises into removable floor')
            if abs(state.z-(target_z-2*h))>1e-4 or floor_z<=state.z: raise ValueError('No vertical clearance for removable floor')
            support=layer_shape(base_features,width);current=layer_shape(by_layer[f.layer],width)
            spacing=p['nozzle_diameter']*cfg['arc_spacing_nozzle_ratio']
            wave=cfg['overhang_mode']=='wave'
            region=bridge_region([segment(m) for m in moves],current,width,spacing if wave else max(p['nozzle_diameter'],spacing),cfg['wall_overlap_mm'],protect_outer=not wave)
            arcs=[];cover=[]
            for poly in polygons(region):
                if poly.difference(support).area<cfg['minimum_area_mm2']: raise ValueError('Removable region is too small or already supported')
                generator=fill_polygon_wave if cfg['overhang_mode']=='wave' else fill_polygon
                fill=generator(poly,support,cfg,p,cancelled)
                if fill is None: raise ValueError('Removable floor has insufficient anchoring or coverage')
                arcs.extend(fill[0]);cover.append(fill[1])
            if not arcs: raise ValueError('No removable paths')
            footprint=unary_union([arc.buffer(p['nozzle_diameter']/2) for arc in arcs])
            next_material=unary_union([segment(m).buffer(width/2) for m in previous_moves])
            if footprint.intersection(next_material).area>1e-6: raise ValueError('Removable floor overlaps model material on the intervening layer')
            if footprint.intersection(occupied.get(f.layer-2,GeometryCollection())).area>1e-6: raise ValueError('Removable floors overlap')
            local=dict(cfg);local['flow_multiplier']*= (h-cfg['peel_gap_mm'])/h;local['wave_flow_mm3_per_mm']*= (h-cfg['peel_gap_mm'])/h
            lifted=replace(state,z=floor_z)
            travel=cfg['travel_speed_mm_s']*60
            # Vertical-only entry/exit over the known insertion point; XY travel at floor Z.
            pre=[f'G1 Z{floor_z:.5f} F{travel:.2f}\n']
            body=emit_arcs(arcs,lifted,lifted,local,p,support=support)
            post=[f'G1 Z{state.z:.5f} F{travel:.2f}\n',f'G1 F{state.feed:.2f}\n',f';TYPE:{base_features[-1].role}\n']
            footprint_with_existing = occupied.get(f.layer-2, GeometryCollection()).union(footprint)
            edits.append((anchor.index+1,pre+body+post))
            occupied[f.layer-2] = footprint_with_existing
            records.append((f.layer-2,floor_z,tool,cfg['overhang_mode'],(),current))
            report['region_results'].append(dict(layer=f.layer+1,tool=tool,status='removable floor',area_mm2=round(region.area,2),coverage_percent=round(min(cover),1)))
            report['replaced_features']+=1;report['removable_floors']+=1;report['generated_arcs']+=len(arcs)
            report['minimum_coverage_percent']=min(cover+[report['minimum_coverage_percent'] or 100])
        except TOPOLOGY_ERRORS as error:
            if not is_topology_error(error):
                raise
            record_kept_region(report, f.layer, "Removable floor geometry could not be calculated")
        except ValueError as error:
            record_kept_region(report, f.layer, str(error))
    if not edits: return text,report
    for index,body in sorted(edits,key=lambda item:item[0],reverse=True): lines[index:index]=body
    lines=''.join(lines).splitlines(keepends=True)
    if cfg['upper_slowdown_layers']: lines,report['retimed_features']=try_upper_slowdown(lines,cfg,cancelled,resolved,report)
    lines=full_arc_cooling(lines,cfg,cancelled)
    report['time_change_s']=update_time_estimates(text.splitlines(keepends=True),lines)
    try:
        report['preview']=export_preview(records,cfg,lines,cancelled)
        enrich_preview(report,lines,cfg,resolved,cancelled)
    except Cancelled:
        raise
    except Exception:
        report['preview_error']='Support was generated, but its UI snapshot is unavailable.'
    return MARKER+VERSION+'\n'+gallery_header(cfg,text)+''.join(lines),report


UI_TEMPLATE = '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Arc Overhang</title><style>:root{color-scheme:light dark;font:14px/1.5 "Segoe UI",system-ui,sans-serif;--bg:light-dark(#f6f5f0,#161c1b);--panel:light-dark(#fffefa,#1f2725);--ink:light-dark(#1c3230,#e1e9e5);--muted:light-dark(#63726b,#a4b4aa);--line:light-dark(#dce2d9,#39443d);--soft:light-dark(#f0f3ec,#29332b);--accent:light-dark(#19645a,#8ed4bb);--accent-ink:light-dark(#fffefa,#14281e);--warm:light-dark(#9d5c2b,#e8b780);--shadow:0 3px 16px #102e2110}\nhtml[data-orca-theme=dark],html[data-theme=dark]{color-scheme:dark}html[data-orca-theme=light],html[data-theme=light]{color-scheme:light}\n*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink)}button,input,select,textarea{font:inherit;color:inherit}button{cursor:pointer}button:disabled{cursor:wait;opacity:.55}a{color:var(--accent)}:focus-visible{outline:3px solid var(--accent);outline-offset:3px}[hidden]{display:none!important}.sr-only{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}\n.app-shell{max-width:1320px;margin:auto;padding:28px 34px 0}.app-header{display:flex;align-items:center;justify-content:space-between;gap:18px;padding-bottom:24px}.identity{display:flex;align-items:center;gap:12px}.brand{width:42px;height:42px;color:var(--accent)}h1{font-size:23px;letter-spacing:-.7px;line-height:1.3;margin:0;font-weight:650}.version{font:11px/1.5 ui-monospace,monospace;letter-spacing:0;color:var(--muted);vertical-align:middle;margin-left:8px}.eyebrow{font-size:12px;margin:2px 0 0;color:var(--muted)}.local-badge{display:inline-flex;align-items:center;gap:7px;color:var(--muted);font-size:11px;white-space:nowrap}.local-badge>span{width:6px;height:6px;background:var(--accent);border-radius:50%}.view-nav{display:flex;gap:26px;border-bottom:1px solid var(--line)}.view-nav button{border:0;border-bottom:2px solid transparent;background:none;padding:12px 0;margin-bottom:-1px;color:var(--muted);font-weight:600}.view-nav button[aria-current=page]{color:var(--accent);border-color:var(--accent)}.context-note{font-size:11px;color:var(--muted);margin:10px 0 0}.section-heading{display:flex;justify-content:space-between;align-items:center;gap:16px;margin:30px 0 22px}.kicker{font-size:10px;letter-spacing:1.7px;font-weight:700;color:var(--muted);margin:0 0 6px}h2{font-size:30px;line-height:1.2;letter-spacing:-1px;font-weight:600;margin:0 0 8px}.section-heading p:not(.kicker){color:var(--muted);margin:0}h3{font-size:16px;letter-spacing:-.25px;margin:0;font-weight:650}h4{font-size:18px;letter-spacing:-.4px;margin:8px 0}p{margin:0 0 12px}.enable-switch{display:flex;gap:12px;align-items:center;font-size:12px;white-space:nowrap}input[type=checkbox]{accent-color:var(--accent);width:18px;height:18px;cursor:pointer}input[role=switch]{appearance:none;background:var(--line);border-radius:30px;width:40px;height:23px;position:relative;border:1px solid transparent}input[role=switch]::before{content:"";position:absolute;width:17px;height:17px;background:var(--panel);border-radius:50%;left:2px;top:2px;transition:transform .16s}input[role=switch]:checked{background:var(--accent)}input[role=switch]:checked::before{transform:translateX(17px)}\n.overview-grid{display:grid;grid-template-columns:minmax(0,1fr) 328px;gap:22px;align-items:start}.panel{background:var(--panel);border:1px solid var(--line);border-radius:15px;box-shadow:var(--shadow);overflow:hidden}.panel-heading{display:flex;justify-content:space-between;align-items:center;gap:15px;padding:20px 22px}.panel-heading .kicker{font-size:9px}.layer-picker{max-width:50%;font-size:11px}.layer-picker select{font-size:11px;padding:7px;max-width:100%}.plot{position:relative;min-height:360px;background:radial-gradient(ellipse at 50% 70%,var(--soft),transparent 68%)}#export-drawing{display:block;width:100%;height:360px}#export-paths polyline{fill:none;stroke:var(--accent);stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke}#export-outlines polyline{fill:none;stroke:var(--muted);stroke-width:1;stroke-dasharray:4 4;opacity:.7;vector-effect:non-scaling-stroke}.empty-state{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:25px;max-width:450px;margin:auto}.empty-state svg{width:180px;height:110px;color:var(--accent);opacity:.6}.empty-state p{color:var(--muted);font-size:12px;max-width:300px}.text-button{background:none;border:0;padding:5px 0;color:var(--accent);font-size:12px;font-weight:650}.text-button span{padding-left:6px}.plot-caption{display:flex;gap:15px;align-items:center;flex-wrap:wrap;padding:10px 22px 18px;font-size:10px;color:var(--muted)}.plot-caption>span{display:inline-flex;gap:5px;align-items:center}.plot-caption>span:last-child{margin-left:auto}.legend-line{display:inline-block;width:14px;height:2px;background:var(--accent)}.legend-line.outline{height:0;background:none;border-top:1px dashed var(--muted)}.export-stats{display:grid;grid-template-columns:repeat(3,1fr);border-top:1px solid var(--line);padding:18px 0}.export-stats>div{text-align:center;border-right:1px solid var(--line)}.export-stats>div:last-child{border:0}.export-stats span{display:block;font-size:24px;line-height:1.1;letter-spacing:-.5px;font-weight:600}.export-stats small{display:block;font-size:10px;color:var(--muted);margin-top:5px}.report-summary{font-size:11px;color:var(--muted);padding:0 22px 14px;margin:0}.report-details{margin:0 22px 18px;font-size:12px}.report-details summary{cursor:pointer;color:var(--accent)}.report-details li{margin-top:7px}\n.setup-panel{padding:20px}.step-heading{display:flex;align-items:flex-start;gap:11px;margin-bottom:15px}.step-heading>span{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;flex-shrink:0;font:11px ui-monospace,monospace;border:1px solid var(--line);border-radius:50%;color:var(--accent)}.step-heading p{font-size:11px;color:var(--muted);margin:3px 0 0}.mode-select{font-weight:600;width:100%}.mode-note{font-size:11px;color:var(--muted);margin:10px 0 16px}.quick-fields{border-top:1px solid var(--line)}.field{display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:12px;align-items:center;padding:15px 0;border-bottom:1px solid var(--line)}.field>label{font-weight:600;font-size:12px}.field-help{font-size:11px;color:var(--muted);margin:6px 0 0}.field .field-help{grid-column:1/-1}.number-control{display:flex;align-items:center;gap:7px;white-space:nowrap}.number-control>span{font-size:10px;color:var(--muted);min-width:25px}.number-control input{width:82px;padding:8px 8px;font-variant-numeric:tabular-nums}select,input[type=number],textarea{background:var(--panel);border:1px solid var(--line);border-radius:7px;padding:9px 10px}select{max-width:100%}input[aria-invalid=true]{border-color:var(--warm);outline-color:var(--warm)}.decision-grid{display:grid;grid-template-columns:1fr 1fr;gap:22px;margin-top:22px}.decision{padding:20px 22px}.decision>select{width:100%;font-size:12px}.sequence{display:flex;align-items:center;gap:6px;padding:0;list-style:none;margin:14px 0 0;font-size:10px;color:var(--muted)}.sequence li{display:flex;align-items:center;gap:6px}.sequence li:not(:last-child)::after{content:"→";color:var(--warm)}.inline-note{font-size:11px;color:var(--warm);background:var(--soft);padding:10px 14px;margin:0 20px;border-radius:6px}.decision .inline-note{margin:10px 0 0}\n.settings-group{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin:14px 0;overflow:hidden}.settings-group>summary{cursor:pointer;padding:18px 22px;font-size:15px;font-weight:600;list-style-position:inside}.settings-group>summary small{display:block;padding-left:18px;font-size:11px;color:var(--muted);font-weight:400;margin-top:3px}.field-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:32px;padding:0 22px 15px}.field-grid .field:nth-last-child(-n+2){border-bottom:0}.import-area,.guide-text{padding:0 22px 22px;font-size:12px;color:var(--muted)}textarea{width:100%;display:block;margin:8px 0 12px;font:12px/1.5 ui-monospace,monospace}.guide-panel #guide-drawing{width:100%;max-height:330px;display:block;color:var(--ink)}#guide-drawing text{fill:var(--muted);font:12px "Segoe UI",sans-serif}#guide-paths path{fill:none;stroke:var(--accent);stroke-width:2;stroke-linecap:round}.guide-copy{border-top:1px solid var(--line);padding:20px 24px;display:grid;grid-template-columns:1fr auto;column-gap:30px}.guide-copy h4,.guide-copy p{grid-column:1}.guide-copy p{font-size:12px;color:var(--muted);max-width:630px}.mini-measure{grid-column:2;grid-row:1/3;display:flex;flex-direction:column;justify-content:center;border-left:1px solid var(--line);padding-left:25px}.mini-measure span{font-size:11px;color:var(--muted)}.mini-measure strong{font-size:19px;font-weight:500}.guide-steps{display:grid;grid-template-columns:repeat(3,1fr);gap:22px;margin:28px 0}.guide-steps article>span{display:inline-block;font:14px ui-monospace,monospace;color:var(--warm);border-bottom:1px solid var(--warm);margin-bottom:12px;padding-right:16px}.guide-steps h3{font-size:15px;margin-bottom:8px}.guide-steps p{font-size:12px;color:var(--muted)}\n.save-bar{position:sticky;bottom:12px;z-index:2;display:flex;justify-content:space-between;align-items:center;gap:16px;margin:30px 0 0;padding:13px 16px;background:var(--panel);border:1px solid var(--line);border-radius:12px;box-shadow:0 4px 25px #102e2120}.save-state{display:flex;align-items:center;gap:9px;max-width:65%;font-size:12px;color:var(--muted)}.state-dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--accent);flex-shrink:0}.save-actions{display:flex;gap:9px;flex-shrink:0}.primary,.secondary{padding:10px 17px;border-radius:7px;font-size:12px;font-weight:600;border:1px solid var(--line);background:var(--panel)}.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-ink)}.primary span{padding-left:13px}.secondary:hover{background:var(--soft)}.app-footer{display:flex;justify-content:space-between;gap:15px;padding:17px 2px 22px;font-size:10px;color:var(--muted)}\n@media(max-width:1000px){.app-shell{padding:20px 22px 0}.overview-grid{grid-template-columns:minmax(0,1fr) 295px;gap:16px}.decision-grid{gap:16px}.panel-heading{padding:17px}.setup-panel{padding:17px}h2{font-size:26px}.plot-caption>span:last-child{margin-left:0}}@media(max-width:760px){.app-shell{padding:18px 16px 0}.overview-grid,.decision-grid{grid-template-columns:1fr}.app-header{gap:10px}.app-header>.local-badge{display:none}.section-heading{align-items:flex-start;flex-direction:column;margin-top:24px}.enable-switch{align-self:flex-end}.field-grid{grid-template-columns:1fr}.field-grid .field{border-bottom:1px solid var(--line)}.field-grid .field:last-child{border:0}.quick-fields{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px}.quick-fields .field{display:flex;flex-direction:column;align-items:flex-start;gap:8px}.quick-fields .number-control input{width:74px}.quick-fields .field-help{margin:0}.guide-steps{grid-template-columns:1fr;gap:10px}.guide-copy{display:block}.mini-measure{border:0;border-top:1px solid var(--line);padding:14px 0 0}.save-bar{bottom:8px;flex-wrap:wrap}.save-state{max-width:100%;font-size:11px}.save-actions{margin-left:auto}.app-footer{flex-direction:column;gap:4px}.plot,#export-drawing{min-height:280px;height:280px}h2{font-size:25px}}@media(max-width:440px){.quick-fields{grid-template-columns:1fr}.quick-fields .field{display:grid;grid-template-columns:1fr auto}.quick-fields .field-help{grid-column:1/-1}.number-control input{width:84px}.view-nav{gap:23px}.view-nav button{font-size:12px}.layer-picker{max-width:55%}.panel-heading h3{font-size:14px}.guide-panel .panel-heading>.local-badge{font-size:9px}.guide-copy h4{font-size:17px}.sequence{flex-wrap:wrap}.app-shell{padding:14px 12px 0}}@media(prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important;scroll-behavior:auto!important}}\n\n.plot-caption .text-button{font-size:10px;padding:0}.plot-caption .text-button:disabled{cursor:default}\n\n.preview-pickers{display:flex;gap:10px;max-width:65%;min-width:0}.preview-pickers label{display:grid;gap:4px;font-size:10px;color:var(--muted);min-width:0}.preview-pickers select{max-width:100%;font-size:11px;padding:7px}.preview-controls{border-top:1px solid var(--line);padding:14px 22px}.preview-layer-nav,.preview-playback,.preview-playback-info{display:flex;align-items:center;gap:10px;min-width:0}.preview-layer-nav{margin-bottom:12px;font-size:11px;color:var(--muted)}.preview-controls input[type=range]{flex:1;min-width:45px;width:100%;accent-color:var(--accent)}.preview-controls button{padding:7px 10px;border:1px solid var(--line);border-radius:7px;background:var(--panel);color:var(--accent);font-size:11px}.preview-controls button:disabled{opacity:.4;cursor:default}.preview-playback label{display:flex;align-items:center;gap:5px;font-size:10px}.preview-playback select{font-size:11px;padding:5px;width:65px}.preview-playback-info{justify-content:space-between;flex-wrap:wrap;margin-top:12px;color:var(--muted);font-size:10px}.preview-playback-info label{display:flex;gap:5px;align-items:center}.preview-playback-info input{accent-color:var(--accent)}#preview-motion-note{font-size:10px;color:var(--muted);margin:8px 0 0}#preview-travels polyline{fill:none;stroke:var(--muted);stroke-dasharray:3 4;stroke-width:1;vector-effect:non-scaling-stroke}#preview-nozzle{fill:#d78037;stroke:var(--panel);stroke-width:1.5;vector-effect:non-scaling-stroke}#export-paths polyline.active{stroke:#d78037}\n@media(max-width:760px){.export-panel .panel-heading{flex-wrap:wrap}.preview-pickers{width:100%;max-width:100%}.preview-pickers label{flex:1}.preview-controls{padding:12px 16px}.preview-playback{gap:6px;flex-wrap:wrap}.preview-playback input[type=range]{min-width:80px}.preview-playback label{margin-left:auto}}\n.workbench-toolbar{display:flex;flex-wrap:wrap;gap:12px;align-items:center;padding:12px 20px;border-top:1px solid var(--line)}.workbench-toolbar label{font-size:11px;display:flex;gap:6px;align-items:center}.workbench-toolbar select{font-size:11px;padding:6px}.workbench-toolbar button{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:7px;font-size:11px}.path-filters{display:flex;gap:7px 12px;flex-wrap:wrap;padding:8px 20px}.path-filters label{font-size:10px;display:flex;align-items:center;gap:4px;cursor:pointer}.path-filters i{width:10px;height:3px;display:inline-block}.path-filters input{accent-color:var(--accent)}.workbench-hint{font-size:11px;color:var(--muted);padding:0 20px;margin:8px 0}#preview-context polyline,#preview-previous polyline{fill:none;stroke-width:1;vector-effect:non-scaling-stroke;opacity:.65}#preview-previous polyline{stroke-dasharray:3 3;opacity:.3}#export-drawing{touch-action:none;cursor:grab}#export-drawing:active{cursor:grabbing}.parameter-guide{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin:20px 0}.parameter-guide article{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px}.parameter-guide svg{width:100%;height:120px}.parameter-guide p{font-size:12px;color:var(--muted)}.setup-stack #suggestion-tool{width:100%;margin:10px 0}.setup-stack #apply-suggestion{margin-top:12px}@media(max-width:760px){.parameter-guide{grid-template-columns:1fr}.workbench-toolbar{padding:12px}.path-filters{padding:8px 12px}}\n.region-table-wrap{overflow:auto}.region-table-wrap table{width:100%;border-collapse:collapse;font-size:11px}.region-table-wrap th,.region-table-wrap td{padding:8px;text-align:left;border-bottom:1px solid var(--line)}\n\n#export-paths polyline.active{stroke:#d78037!important}\n\n/* Viewport controls remain separate from the SVG camera interaction surface. */\n.plot{height:650px;min-height:650px;isolation:isolate}\n#export-drawing{height:100%;min-height:0;padding:65px 12px 230px}\n.preview-overlay{position:absolute;z-index:1;border:1px solid var(--line);border-radius:12px;background:light-dark(#fffefaeb,#1f2725eb);background:color-mix(in srgb,var(--panel) 75%,transparent);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);box-shadow:0 4px 20px #102e2114;font-size:11px}\n.preview-overlay>summary{padding:10px 12px;cursor:pointer;font-weight:650;color:var(--ink);user-select:none}\n.preview-overlay[open]>summary{border-bottom:1px solid var(--line)}\n.visibility-overlay{left:12px;top:12px;width:168px}\n.visibility-overlay:not([open]){width:auto}\n.path-filters{display:grid;gap:2px;padding:7px;max-height:310px;overflow:auto}\n.path-filters label{display:grid;grid-template-columns:18px 12px 1fr;gap:6px;padding:4px;border-radius:5px;font-size:11px}\n.path-filters label:hover{background:var(--soft)}\n.path-filters input{width:16px;height:16px;margin:0}\n.path-filters i{height:4px;border-radius:2px}\n.path-filters label:has(input:not(:checked)){opacity:.5}\n.view-overlay{right:12px;top:12px;max-width:210px}\n.view-overlay .workbench-toolbar{display:grid;border:0;padding:10px;gap:8px}\n.view-overlay .workbench-toolbar label{justify-content:space-between;gap:8px}\n.view-overlay .workbench-toolbar select{max-width:135px}\n.view-overlay .workbench-hint{font-size:10px;padding:0 10px 10px;margin:0}\n.timeline-overlay{left:12px;right:12px;bottom:12px}\n.preview-controls{border:0;padding:10px 12px 4px}\n.preview-layer-nav{margin-bottom:8px}\n.preview-playback-info{margin-top:7px;font-size:10px}\n.preview-playback-info output{font-variant-numeric:tabular-nums}\n#preview-motion-note{font-size:9px;margin-top:5px}\n.plot-caption{padding:4px 12px 10px;gap:8px}\n.plot-caption>span:first-child,.plot-caption>span:nth-child(2){display:none}\n.reslice-overlay{left:50%;top:80px;transform:translateX(-50%);width:270px;max-width:calc(100% - 24px);padding:12px;z-index:2;border-color:var(--warm)}\n.reslice-overlay strong{font-size:12px}.reslice-overlay p{font-size:11px;margin:5px 0 8px}.reslice-overlay button{padding:7px 10px}\n.plot .empty-state{padding:160px 20px 180px;pointer-events:none}.empty-state button{pointer-events:auto}.empty-state svg{flex-shrink:0;width:120px;height:75px}.empty-state h4{font-size:17px}\n@media(max-width:1000px){.overview-grid{grid-template-columns:1fr}.setup-stack{display:grid;grid-template-columns:1fr 1fr;gap:16px}}\n@media(max-width:760px){.plot{height:660px;min-height:660px}.setup-stack{grid-template-columns:1fr}#export-drawing{height:100%;padding-bottom:250px}.timeline-overlay,.visibility-overlay{left:8px}.timeline-overlay,.view-overlay{right:8px}.visibility-overlay{width:155px}.view-overlay{max-width:180px}.preview-playback{gap:5px}.preview-playback input[type=range]{min-width:65px}.preview-playback-info output{width:100%}.plot-caption{font-size:9px}.reslice-overlay{top:58px}.preview-overlay>summary{padding:8px 10px}}\n\n.plot:has(#preview-timeline:not([open])) #export-drawing{padding-bottom:65px}\n.app-shell:has(.export-panel:not([hidden])) .save-bar{position:static}\n\n.anchor-settings{margin-top:18px}.anchor-settings h3{font-size:14px}.anchor-settings .field:last-child{border-bottom:0}\n.essentials{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));position:relative}\n.essentials>section{padding:18px 20px;min-width:0}\n.essentials>section+section{border-inline-start:1px solid var(--line)}\n.essentials .anchor-settings{margin:0}.essentials .anchor-settings h3{font-size:16px}\n.essentials:has([data-mode="arc"][hidden]){grid-template-columns:repeat(3,minmax(0,1fr))}\n.essentials h3{color:var(--accent);margin-bottom:8px}\n.essentials .field{padding:9px 0;grid-template-columns:minmax(0,1fr) auto;gap:6px}\n.essentials .field:last-child{border-bottom:0}\n.essentials .field.choice{display:grid;grid-template-columns:1fr}\n.essentials .choice select{font-size:12px;width:100%}\n.essentials .field .field-help{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}\n.essentials .number-control{gap:4px}\n.essentials .number-control input{width:63px;font-size:13px;padding:6px}\n.essentials .number-control>span{min-width:0}\n.essentials .sequence{flex-wrap:wrap;margin:2px 0;font-size:10px}\n.essentials #open-tuning{grid-column:1/-1;border-top:1px solid var(--line);padding:8px 20px;text-align:right}\n.field-name{display:inline-flex;gap:5px;align-items:baseline;justify-self:start;min-width:0}\n.field-name label{font-size:12px;font-weight:600;cursor:help}\n.field-info{border:1px solid var(--line);color:var(--muted);background:var(--panel);border-radius:100%;padding:0;width:17px;height:17px;line-height:14px;font-size:11px;flex-shrink:0}\n.field-info:hover,.field-info:focus-visible{color:var(--accent);border-color:var(--accent)}\n#setting-tip{position:fixed;z-index:20;width:min(295px,calc(100vw - 16px));max-height:calc(100vh - 16px);overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:12px;box-shadow:0 6px 26px #152b2840;padding:14px;}\n#setting-tip header{display:flex;align-items:baseline;justify-content:space-between;gap:8px;font-size:13px}\n#setting-tip output{font-size:11px;color:var(--accent);font-weight:600;text-align:right}\n#setting-tip svg{display:block;width:100%;height:88px;margin:9px 0;border-radius:6px;background:var(--soft)}\n#setting-tip p{font-size:12px;margin:0}\n#setting-tip small{color:var(--muted);font-size:10px}\n@media(prefers-reduced-motion:no-preference){#setting-tip svg path:last-of-type{animation:trace-in .28s ease-out}@keyframes trace-in{from{opacity:.3}to{opacity:1}}}\n#material-start>summary{padding:10px 20px;font-size:13px}\n.material-body{padding:0 20px 16px;display:grid;grid-template-columns:auto minmax(0,340px);align-items:center;gap:8px 16px;font-size:12px}\n.material-body>p,.material-body dl{grid-column:1/-1}\n.material-body button{justify-self:start}\n#suggestion-changes{display:grid;grid-template-columns:auto auto;justify-content:start;gap:3px 25px;margin:0}\n#suggestion-changes dd{margin:0;font-variant-numeric:tabular-nums;color:var(--accent)}\n.slice-banner{padding:10px 18px;background:var(--soft);border-block:1px solid var(--line);font-size:12px}\n.slice-banner p{display:inline;margin:0 10px}\n#view-overview .overview-grid{display:block}\n.export-stats:has(#hilbert-summary[hidden]){grid-template-columns:1fr 1fr}\n@media(max-width:960px){.essentials,.essentials:has([data-mode="arc"][hidden]){grid-template-columns:repeat(2,minmax(0,1fr))}.essentials>section{padding:12px;border-top:1px solid var(--line)}}\n@media(max-width:480px){.essentials,.essentials:has([data-mode="arc"][hidden]){grid-template-columns:1fr}.essentials>section+section{border-inline-start:0}.material-body{grid-template-columns:1fr}}\n\n.arc-profiles{display:flex;align-items:end;gap:12px;flex-wrap:wrap;padding:16px 20px}\n.arc-profiles label{display:grid;gap:5px;font-size:12px;flex:1 1 175px;min-width:0}\n.arc-profiles select,.arc-profiles input,#excluded_layers{background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:8px;min-width:0;max-width:100%}\n.arc-profiles p{flex-basis:100%}\n#excluded_layers{width:128px}\n#preview-warning{flex-wrap:wrap}\n#preview-rebuild{white-space:normal}\n</style></head>\n<body><div class="app-shell">\n<header class="app-header"><div class="identity"><svg class="brand" viewBox="0 0 40 40" aria-hidden="true"><path d="M7 31V9h9v22M19 31a12 12 0 0 1 12-12M19 24a5 5 0 0 1 5-5" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linejoin="round"/></svg><div><h1>Arc Overhang <span class="version">__VERSION__</span></h1></div></div><span class="local-badge"><span></span> Local · open source</span></header>\n<nav class="view-nav" aria-label="Plugin workspace"><button type="button" data-view="overview" aria-current="page">Overview</button><button type="button" data-view="tuning">Fine tuning</button><button type="button" data-view="guide">How it works</button></nav>\n<p class="context-note">__CONTEXT__</p>\n<main id="settings">\n<section id="view-overview" class="app-view" aria-label="Overview">\n<div class="section-heading"><div><h2>Print settings</h2></div><label class="enable-switch"><span>Enable processing</span><input id="enabled" type="checkbox" role="switch"></label></div>\n<p id="processing-note" class="inline-note" hidden>Processing is disabled. You can adjust settings, then enable and save them before slicing.</p>\n<section class="panel essentials" aria-label="Essential settings">\n<section><h3>Toolpaths</h3><div class="field choice" data-field="overhang_mode"><label for="overhang_mode">Pattern</label><select id="overhang_mode" class="mode-select"><option value="arc">Concentric Arcs</option><option value="wave">Wave fronts · experimental</option></select></div><div data-mode="arc">__ARC_QUICK__</div><div data-mode="wave" hidden>__WAVE_QUICK__</div><p id="effective-spacing" class="field-help"></p></section>\n<section class="anchor-settings"><h3>Anchoring</h3><div data-mode="arc">__RIM__</div>__ANCHOR_QUICK__</section>\n<section data-mode="arc"><h3>Cooling</h3>__COOLING_QUICK__<p id="arc-cooling-status" class="field-help"></p></section>\n<section><h3>Layer sequence</h3><div class="field choice" data-field="print_order"><label for="print_order">Print order</label><select id="print_order"><option value="layer_tail">Walls and infill first</option><option value="slicer">Keep slicer order</option></select></div><ol id="sequence" class="sequence"><li></li><li></li><li></li></ol><div class="field choice" data-field="next_layer_pattern"><label for="next_layer_pattern">Layer above</label><select id="next_layer_pattern"><option value="slicer">Keep slicer pattern · default</option><option value="hilbert">Hilbert curve · slower, experimental</option></select></div><p id="floor-note" class="inline-note" hidden>Wave floor Hilbert also applies to the configured floor layers.</p></section>\n<button type="button" id="open-tuning" class="text-button">Fine tuning ↗</button></section>\n<details class="settings-group" id="profiles"><summary>Settings profiles</summary>\n<div class="arc-profiles">\n<label>Saved on this device<select id="profile-list"></select></label>\n<button type="button" class="secondary" id="profile-load">Load profile</button>\n<label>Profile name<input type="text" maxlength="60" id="profile-name" placeholder="e.g. PLA · 0.4 mm"></label>\n<button type="button" class="secondary" id="profile-save">Save as new</button>\n<button type="button" class="text-button" id="profile-reset">Restore defaults</button>\n<p class="field-help" id="profile-info" role="status">Layer exclusions and region exceptions belong to the current process.</p>\n</div></details>\n<details id="material-start" class="settings-group"><summary>Material starting points</summary><div class="material-body"><label for="suggestion-tool">Nozzle / tool profile</label><select id="suggestion-tool"><option>No slice profile yet</option></select><label for="suggestion-material">Material</label><select id="suggestion-material"><option value="auto">Auto · from filament profile</option><option value="PLA">PLA</option><option value="PETG">PETG</option><option value="ABS">ABS</option><option value="ASA">ASA</option><option value="TPU">TPU</option><option value="PA">PA</option><option value="PC">PC</option></select><p id="suggestion-note" class="field-help"></p><dl id="suggestion-changes"></dl><button type="button" id="apply-suggestion" class="secondary" disabled>Apply to draft</button></div></details>\n<div class="overview-grid">\n<section __PREVIEW_ATTRIBUTES__ class="panel export-panel" aria-labelledby="preview-heading"><div class="panel-heading"><div><p class="kicker">SLICE PREVIEW</p><h3 id="preview-heading">Your sliced layer</h3></div><div class="preview-pickers"><label>Layer<select id="preview-layer" disabled><option>Slice a model first</option></select></label><label>Overhang<select id="preview-region" disabled><option>No regions</option></select></label></div></div>\n<div id="preview-warning" class="slice-banner" hidden role="status"><strong>Slice needs updating</strong><p id="preview-warning-message"></p><button id="preview-reslice" type="button" class="primary">Apply changes</button><button type="button" class="secondary" id="preview-rebuild" hidden>Recalculate preview</button></div>\n<div class="plot"><svg id="export-drawing" viewBox="0 0 480 340" role="img" aria-label="Layer toolpaths for the sliced model"><g id="preview-previous"></g><g id="preview-context"></g><g id="export-outlines"></g><g id="preview-travels"></g><g id="export-paths"></g><g id="preview-head"><circle id="preview-nozzle" hidden></circle></g></svg><div id="preview-empty" class="empty-state"><svg viewBox="0 0 180 110" aria-hidden="true"><path d="M20 90V25H65V90M65 88a58 58 0 0 1 58-58M65 78a48 48 0 0 1 48-48M65 68a38 38 0 0 1 38-38M65 58a28 28 0 0 1 28-28" fill="none" stroke="currentColor" stroke-width="2.5"/><path d="M65 90H157V25H65" fill="none" stroke="currentColor" stroke-dasharray="4 5"/></svg><h4 id="preview-empty-title">Slice your model to see its Arcs.</h4><p id="preview-empty-message">Enable Arc Overhang in your process settings, then click Slice plate. The preview appears automatically when calculation finishes.</p><button type="button" class="text-button" id="open-guide">See how it works <span aria-hidden="true">↗</span></button></div>\n<details id="preview-visibility" class="preview-overlay visibility-overlay"><summary>Visible paths</summary><div id="preview-filters" class="path-filters" aria-label="Visible path types"></div></details>\n<details id="preview-view-options" class="preview-overlay view-overlay"><summary>View options</summary><div class="workbench-toolbar"><label>Display<select id="preview-scope"><option value="layer">Full layer</option><option value="region">Selected support</option></select></label><label>View<select id="preview-view"><option value="2d">2D plan</option><option value="3d">3D orthographic</option></select></label><button type="button" id="preview-home">Reset view</button><label><input id="preview-context-toggle" type="checkbox" checked> Layer context</label><label><input id="preview-previous-toggle" type="checkbox"> Previous layer</label></div>\n<p id="preview-camera-help" class="workbench-hint">Scroll to zoom · drag to pan. In 3D: drag to orbit, Shift-drag to pan. Keyboard: arrows, +/−, Home.</p></details>\n<div id="preview-permission" class="preview-overlay reslice-overlay" hidden role="status"><strong>Preview needs file access</strong><p>Allow Arc Overhang to read Orca’s temporary slice file. The preview does not change the file.</p><button id="preview-allow" type="button" class="primary">Allow access / retry preview</button></div>\n\n<details id="preview-timeline" class="preview-overlay timeline-overlay" open><summary>Layer &amp; print progress</summary><div class="preview-controls" aria-label="Layer and print playback">\n<div class="preview-layer-nav"><button type="button" id="preview-prev" disabled aria-label="Previous overhang">←</button><label for="preview-layer-range">Layer</label><input id="preview-layer-range" type="range" min="0" max="0" value="0" step="1" disabled aria-label="Layer with Arc or Wave overhangs"><button type="button" id="preview-next" disabled aria-label="Next overhang">→</button></div>\n<div class="preview-playback"><button type="button" id="preview-play" disabled aria-label="Play print animation">Play</button><button type="button" id="preview-reset" disabled>Restart</button><label class="sr-only" for="preview-progress">Print progress in the selected view</label><input type="range" id="preview-progress" min="0" max="1000" value="1000" step="1" disabled><label>Speed<select id="preview-speed"><option value="1">1×</option><option value="5">5×</option><option value="20" selected>20×</option><option value="100">100×</option></select></label></div>\n<div class="preview-playback-info"><label><input id="preview-show-travel" type="checkbox"> Show travel moves</label><output id="preview-progress-label" aria-live="off">No toolpaths loaded</output></div><p id="preview-motion-note">Full selected layer · movement time estimate, without acceleration or heater waits.</p>\n</div><div class="plot-caption"><span><i class="legend-line"></i> Generated support</span><span><i class="legend-line outline"></i> Layer outline</span><button id="preview-fit" class="text-button" type="button" aria-pressed="false" disabled>Show whole layer</button><span id="preview-caption">Support paths for your sliced model.</span></div>\n</details>\n</div>\n<p id="preview-area" class="workbench-hint"></p><div class="export-stats" aria-label="Slice preview summary"><div><span id="stat-regions">—</span><small>regions replaced</small></div><div><span id="stat-paths">—</span><small>support paths</small></div><div id="hilbert-summary" hidden><span id="stat-hilbert">—</span><small>Hilbert regions</small></div></div>\n<p id="preview-time" class="workbench-hint"></p><details id="region-diagnostics" class="report-details" hidden><summary>Region results by layer</summary><p class="field-help">Retry skips the area and length limits for that bridge only. Anchoring and coverage checks still apply.</p><button id="clear-exceptions" type="button" class="text-button" hidden>Clear region exceptions</button><div class="region-table-wrap"><table><thead><tr><th>Layer</th><th>Result</th><th>Area / reason</th></tr></thead><tbody id="region-results"></tbody></table></div></details><p id="last-report" class="report-summary" role="status">Slice a model to generate the preview.</p><details id="report-details" class="report-details" hidden><summary>Why regions were kept</summary><ul id="skip-list"></ul></details></section>\n</div>\n</section>\n<section id="view-tuning" class="app-view" aria-label="Fine tuning" hidden><div class="section-heading"><div><h2>Fine tuning</h2></div></div>\n<details class="settings-group"><summary>Path geometry and follow-up layers</summary><div data-mode="arc" class="field-grid">__ARC__</div><div data-mode="wave" class="field-grid" hidden>__WAVE__</div><div class="field-grid">__SHARED__</div><div data-mode="wave" class="field-grid" hidden>__FLOOR__</div></details>\n<details class="settings-group"><summary>Cooling and printer mapping</summary><div class="field-grid">__COOLING__</div></details>\n<details class="settings-group"><summary>Travel and retraction</summary><div class="field-grid">__MOTION__</div></details>\n<details class="settings-group"><summary>Detection and limits</summary><div class="field-grid">__LIMITS__</div></details>\n<details class="settings-group" data-mode="wave" hidden><summary><span>Import a Wave profile</span><small>Paste values; review before saving</small></summary><div class="import-area"><p>Paste a <b>waveoverhangs.com</b> entry\'s <b>Wave settings</b> section (labels with values, e.g. <code>Line spacing : 0.35 mm</code>), <code>wave_overhang_*</code> settings, a profile JSON, or its <code>WAVE_OVERHANG_CONFIG</code> comment. Only recognised Wave options are imported. Printer and filament profiles stay in Orca. A config block of a print sliced by this plugin has no wave settings: its values are in the debug header.</p><label for="import_text">Profile values</label><textarea id="import_text" rows="5" placeholder="; wave_overhang_line_spacing = 0.35" spellcheck="false"></textarea><button id="import" class="secondary" type="button">Import pasted values</button></div></details>\n</section>\n<section id="view-guide" class="app-view" aria-label="How it works" hidden><div class="section-heading"><div><p class="kicker">UNDERSTAND THE PATH</p><h2>From supported edge to open space.</h2><p>A visual explanation of the selected method. This drawing is a concept, not your model.</p></div></div><section class="panel guide-panel"><div class="panel-heading"><h3 id="guide-heading">Concentric Arcs</h3><span class="local-badge">Concept illustration</span></div><svg id="guide-drawing" viewBox="0 0 640 270" role="img" aria-label="Concept drawing of generated support"><defs><pattern id="support-hatch" width="10" height="10" patternUnits="userSpaceOnUse"><path d="M0 10L10 0" stroke="currentColor" opacity=".15"/></pattern><clipPath id="guide-clip"><rect x="188" y="26" width="400" height="204" rx="8"/></clipPath></defs><rect x="42" y="26" width="146" height="204" rx="8" fill="url(#support-hatch)" stroke="currentColor" opacity=".6"/><rect x="188" y="26" width="400" height="204" rx="8" fill="none" stroke="currentColor" stroke-dasharray="5 7" opacity=".25"/><g id="guide-paths" clip-path="url(#guide-clip)"></g><text x="42" y="255">Supported area</text><text x="384" y="255">Overhang area</text></svg><div class="guide-copy"><h4 id="guide-title">Connected paths, built outwards.</h4><p id="guide-note"></p><div class="mini-measure"><span>Current spacing</span><strong id="spacing-readout">0.95 × nozzle</strong></div></div></section>\n<div id="parameter-guide" class="parameter-guide"></div><div class="guide-steps"><article><span>1</span><h3>Enable the pipeline</h3><p>Select Arc Overhang in Orca\'s process pipeline settings. Enabling this switch alone does not select the pipeline for your preset.</p></article><article><span>2</span><h3>Slice your model</h3><p>Only suitable unsupported Bridge regions are replaced. If Orca uses extra overhang walls instead of bridges, that area stays unchanged.</p></article><article><span>3</span><h3>Inspect the Arcs</h3><p>Open the Arc Overhang tab to inspect the generated support. Choose a region to see its layer and tool.</p></article></div>\n<details class="settings-group"><summary><span>When no support appears</span><small>What to check</small></summary><div class="guide-text"><p>Check that the pipeline is selected and that the sliced model includes unsupported Bridge or Internal Bridge paths. A supported bridge above infill is intentionally retained.</p><p>The default minimum area is 50 mm². Small, unanchored or insufficiently covered regions remain as sliced. Read the preview\'s skipped reasons on Overview.</p><p>For counterbore models, partially bridged strips may already be supported. Check Orca\'s counterbore setting if you expected a different result.</p></div></details>\n</section>\n</main>\n<div class="save-bar"><div class="save-state"><span class="state-dot" aria-hidden="true"></span><span id="status" role="status" aria-live="polite">Loading settings…</span></div><div class="save-actions"><button id="refresh" type="button" class="secondary">Reload saved</button><button id="save" type="button" class="primary">Save settings <span aria-hidden="true">↗</span></button></div></div>\n<footer class="app-footer"><span>GPL-3.0 · runs locally · __VERSION__</span><span>Arc concept: McCulloch · Wachenschwan · Kelsch. Contributions: persano.</span></footer>\n</div><aside id="setting-tip" role="tooltip" hidden><header><strong></strong><output></output></header><svg viewBox="0 0 240 80" aria-hidden="true"></svg><p></p><small>Schematic</small></aside><script>__BRIDGE__\nconst defaults = __DEFAULTS__;\nfunction normalizeSettings(saved) {\n  const values = {...defaults, ...saved};\n  if (typeof values.arc_anchor_rings === \'boolean\') values.arc_anchor_rings = values.arc_anchor_rings ? 2 : 0;\n  return values;\n}\nconst IMPORT = __IMPORT__;\nconst ALIASES = __ALIASES__;\nconst fields = Object.keys(defaults);\nconst $ = id => document.getElementById(id);\nconst all = selector => Array.from(document.querySelectorAll?.(selector) || []);\nconst status = $(\'status\');\nlet canRebuild = false, rebuilding = false;\nlet previewRevision = null, previewPollBusy = false;\nlet savedConfig=null, savedContext=null, previewState="waiting", configConflict=false, applyTimer=null, settingsEpoch=0;\nlet draft = null, ready = false, savingUI = false, lastReport = null, showWholeLayer = false;\nfunction text(id, value) { const el=$(id); if(el) el.textContent=value; }\nfunction collect() {\n  const values={};\n  for(const key of fields) {\n    const el=$(key); if(!el) continue;\n    values[key]=typeof defaults[key]===\'boolean\'?el.checked:(typeof defaults[key]===\'string\'?el.value:Number(el.value));\n  }\n  return values;\n}\nfunction selectView(name) {\n  for(const view of all(\'.app-view\')) view.hidden=view.id!==\'view-\'+name;\n  for(const button of all(\'[data-view]\')) {\n    if(button.dataset.view===name) button.setAttribute(\'aria-current\',\'page\');\n    else button.removeAttribute(\'aria-current\');\n  }\n  if(name===\'guide\') renderGuide();\n}\nfunction renderState() {\n  const disabled=$(\'processing-note\'); if(disabled) disabled.hidden=!!$(\'enabled\')?.checked;\n  const wave=$(\'overhang_mode\')?.value===\'wave\';\n  for(const section of all(\'[data-mode]\')) section.hidden=section.dataset.mode!==(wave?\'wave\':\'arc\');\n  text(\'mode-note\',wave?\'Offset fronts grow from the supported edge. Wave mode is experimental.\':\'Concentric paths connect to the previous layer and extend into the overhang.\');\n  text(\'arc-cooling-status\',$(\'arc_full_cooling\')?.checked?\'Fan speeds for Arc layers and the next two layers.\':\'Using profile cooling. Edit either percentage to apply Arc cooling.\');\n  const removable=$(\'support_mode\')?.value===\'removable\';\n  for(const key of [\'print_order\',\'next_layer_pattern\'])if($(key))$(key).disabled=readonly()||removable;\n  const slicer=$(\'print_order\')?.value===\'slicer\';\n  const labels=removable?[\'Lower layer\',\'Removable floor\',\'Original model paths\']:slicer?[\'Slicer sequence\',\'Bridge → support\',\'Early overhang walls follow\']:[\'Walls + infill\',wave?\'Waves\':\'Arcs\',\'Overhang walls\'];\n  all(\'#sequence li\').forEach((el,index)=>{el.textContent=labels[index];});\n  text(\'sequence-note\',removable?\'Experimental floor inserted earlier when space permits. The original model paths and infill pattern are retained.\':slicer?\'Normal walls and infill stay in their sliced positions. Early Overhang walls follow the support.\':\'The previous order is kept within each layer and tool section.\');\n  const note=$(\'floor-note\'); if(note) note.hidden=!(wave && $(\'wave_floor_use_hilbert\')?.checked);\n  renderGuide(); renderPreviewWarning(); renderParameterGuide(); showSuggestion();\n}\nfunction renderGuide() {\n  const group=$(\'guide-paths\'); if(!group) return;\n  const wave=$(\'overhang_mode\')?.value===\'wave\';\n  const raw=Number($(wave?\'wave_line_spacing_mm\':\'arc_spacing_nozzle_ratio\')?.value);\n  const spacing=Number.isFinite(raw)?Math.max(.05,Math.min(1.5,raw)):0.4;\n  const count=Math.max(8,Math.min(30,Math.round(13/spacing)));\n  while(group.firstChild) group.removeChild(group.firstChild);\n  for(let i=0;i<count;i++) {\n    const path=document.createElementNS(\'http://www.w3.org/2000/svg\',\'path\');\n    const step=400/count, x=193+i*step;\n    path.setAttribute(\'d\',wave?`M${x} 32 C${x+25} 83 ${x+25} 173 ${x} 224`:`M190 ${224-i*2} Q${190+i*4} ${32-i*1.2} ${Math.min(588,205+i*step)} 32`);\n    group.appendChild(path);\n  }\n  text(\'guide-heading\',wave?\'Wave fronts\':\'Concentric Arcs\');\n  text(\'guide-title\',wave?\'A front that grows from support.\':\'Connected paths, built outwards.\');\n  text(\'guide-note\',wave?\'Each front grows from supported material. Flow, spacing and cooling affect adhesion; this drawing explains the pattern and does not predict print quality.\':\'The first path starts on existing support. Later paths connect to material already laid down. The actual geometry is calculated from the Bridge regions of your sliced model.\');\n  text(\'spacing-readout\',wave?`${raw===0?\'Nozzle ratio\':Number.isFinite(raw)?raw:\'—\'}${raw===0?\'\':\' mm\'}`:`${Number.isFinite(raw)?raw:\'—\'} × nozzle`);\n}\nfunction renderPreviewWarning() {\n  const el=$(\'preview-warning\'); if(!el) return;\n  const snapshot=lastReport?.preview, values=collect();\n  const sliced=snapshot?.settings && normalizeSettings(snapshot.settings);\n  const different=sliced && fields.some(key=>snapshot.settings[key]!==undefined && sliced[key]!==values[key]);\n  const pending=!!draft && (!savedConfig || fields.some(key=>savedConfig[key]!==values[key]));\n  el.hidden=!(pending || different || [\'stale\',\'cached\'].includes(previewState) || configConflict);\n  const unsupported=settingsBridge.canSync===false;\n  text(\'preview-warning-message\',configConflict?\'Settings changed in Orca while you were editing. Reload settings before applying your changes.\':unsupported?\'This Orca build cannot apply settings from this tab. Edit Plugin Configuration in the sidebar, then click Slice plate.\':pending?\'Apply these changes to the process, then click Slice plate in Orca.\':"Settings applied. Click Slice plate in Orca to rebuild its Preview and this view.");\n  if(previewState===\'cached\' && !pending && !configConflict)\n    text(\'preview-warning-message\',\'Preview recalculated from the last slice. Click Slice plate in Orca before printing.\');\n  if($(\'preview-rebuild\')) $(\'preview-rebuild\').hidden=!canRebuild || previewState!==\'stale\' || pending || configConflict;\n  const button=$(\'preview-reslice\');if(button){button.hidden=!pending;button.disabled=savingUI||readonly()||unsupported||configConflict;button.textContent=savingUI?\'Applying…\':\'Apply changes\';}\n}\nfunction syncHostSettings(response) {\n  if(!response.config || savingUI)return;\n  const values=normalizeSettings(response.config);\n  const changed=savedConfig && (fields.some(key=>values[key]!==savedConfig[key]) || JSON.stringify(response.config_context)!==JSON.stringify(savedContext));\n  if(changed && draft){configConflict=true;status.textContent=\'Settings changed in Orca. Reload settings before applying edits.\';renderPreviewWarning();return;}\n  if(!draft){\n    settingsBridge.acceptConfig?.(response);savedConfig=values;savedContext=response.config_context;\n    if(changed){for(const key of fields){const el=$(key);if(!el)continue;if(typeof defaults[key]===\'boolean\')el.checked=values[key];else el.value=values[key];}configConflict=false;renderState();status.textContent=\'Synced with the active process.\';}\n  }\n}\nfunction scheduleApply(){\n  if(applyTimer!==null)clearTimeout(applyTimer);\n  if(settingsBridge.canSync===true && !configConflict)applyTimer=setTimeout(()=>{applyTimer=null;saveSettings(true);},700);\n}\nlet activeRegion=null, previewScene=null, playbackTime=0, playbackFrame=null, lastFrameTime=null;\nlet regionRequest=0, selectedRegionId=null, previewLayerKeys=[];\nconst regionKey=region=>`${region.layer}:${region.z}`;\nfunction previewRegions() { return lastReport?.preview?.layers||[]; }\nfunction stopPlayback() {\n  if(playbackFrame!==null && typeof cancelAnimationFrame===\'function\') cancelAnimationFrame(playbackFrame);\n  playbackFrame=null;lastFrameTime=null;\n  text(\'preview-play\',\'Play\');$(\'preview-play\')?.setAttribute(\'aria-label\',\'Play print animation\');\n}\nfunction playbackEnabled(enabled) {\n  for(const id of [\'preview-play\',\'preview-reset\',\'preview-progress\']) if($(id)) $(id).disabled=!enabled;\n}\nfunction clearDrawing() {\n  for(const id of [\'export-paths\',\'export-outlines\',\'preview-travels\',\'preview-context\',\'preview-previous\']) $(id)?.replaceChildren();\n  $(\'preview-nozzle\')?.setAttribute(\'hidden\',\'\');\n}\nfunction fillRegionChoices(layerKey, preferred=null) {\n  const select=$(\'preview-region\');if(!select) return;\n  const regions=previewRegions().filter(region=>regionKey(region)===layerKey);\n  select.replaceChildren();\n  for(const region of regions) {\n    const option=document.createElement(\'option\');option.value=String(region.id);\n    option.textContent=`${region.mode===\'wave\'?\'Wave\':\'Arc\'} · Overhang ${region.id+1} · T${region.tool} · ${region.path_count??region.paths?.length??0} paths`;\n    select.appendChild(option);\n  }\n  select.disabled=!regions.length;\n  select.value=String(regions.some(region=>region.id===preferred)?preferred:regions[0]?.id??\'\');\n  const slider=$(\'preview-layer-range\');if(slider) slider.value=String(Math.max(0,previewLayerKeys.indexOf(layerKey)));\n  loadPreviewRegion(Number(select.value));\n}\nfunction populatePreviewChoices() {\n  const select=$(\'preview-layer\');if(!select) return;\n  const regions=previewRegions();\n  previewLayerKeys=[...new Set(regions.map(regionKey))].sort((a,b)=>Number(a.split(\':\')[1])-Number(b.split(\':\')[1])||Number(a.split(\':\')[0])-Number(b.split(\':\')[0]));\n  const previous=regions.find(region=>region.id===selectedRegionId);\n  select.replaceChildren();\n  for(const key of previewLayerKeys) {\n    const region=regions.find(item=>regionKey(item)===key), option=document.createElement(\'option\');\n    option.value=key;option.textContent=`Layer ${region.layer} · Z ${region.z} mm`;select.appendChild(option);\n  }\n  select.disabled=!regions.length;\n  if(!regions.length) {\n    const option=document.createElement(\'option\');option.textContent=\'No overhang layers\';select.appendChild(option);\n  } else select.value=previous?regionKey(previous):previewLayerKeys[0];\n  const slider=$(\'preview-layer-range\');if(slider){slider.max=String(Math.max(0,previewLayerKeys.length-1));slider.disabled=previewLayerKeys.length<2;}\n  fillRegionChoices(select.value,previous?.id);\n}\nasync function loadPreviewRegion(id) {\n  stopPlayback();const token=++regionRequest,revision=previewRevision;\n  activeRegion=null;previewScene=null;clearDrawing();playbackEnabled(false);\n  const regions=previewRegions(),entry=regions.find(region=>region.id===id);\n  selectedRegionId=entry?.id??null;\n  const position=regions.indexOf(entry);\n  if($(\'preview-prev\')) $(\'preview-prev\').disabled=position<=0;\n  if($(\'preview-next\')) $(\'preview-next\').disabled=position<0||position>=regions.length-1;\n  if($(\'preview-empty\')) $(\'preview-empty\').hidden=!!entry;\n  if($(\'preview-fit\')) $(\'preview-fit\').disabled=!entry;\n  if(!entry) {text(\'preview-progress-label\',\'No toolpaths loaded\');return;}\n  text(\'preview-caption\',\'Loading overhang…\');\n  try {\n    const region=entry.paths?entry:(await settingsBridge.getRegion(id,revision)).region;\n    if(token!==regionRequest || revision!==previewRevision) return;\n    activeRegion=region;playbackTime=Number(displayRegion()?.duration)||0;\n    renderSnapshot();\n  } catch(error) {\n    if(token===regionRequest) text(\'preview-caption\',error.message||\'Could not load this overhang.\');\n  }\n}\nfunction moveRegion(direction) {\n  const regions=previewRegions(),index=regions.findIndex(region=>region.id===selectedRegionId);\n  const next=regions[index+direction];if(!next)return;\n  $(\'preview-layer\').value=regionKey(next);fillRegionChoices(regionKey(next),next.id);\n}\nfunction makePolyline(group,line) {\n  const poly=document.createElementNS(\'http://www.w3.org/2000/svg\',\'polyline\');\n  poly.setAttribute(\'points\',line.map(point=>projectPoint(point).join(\',\')).join(\' \'));group.appendChild(poly);return poly;\n}\nfunction renderSnapshot() {\n  const region=displayRegion(),canvas=$(\'export-drawing\');if(!canvas)return;\n  clearDrawing();\n  if(!region){canvas.setAttribute(\'viewBox\',\'0 0 480 340\');return;}\n  const showTravel=!!$(\'preview-show-travel\')?.checked;\n  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;\n  function include(point){point=projectPoint(point);if(!point||!Number.isFinite(point[0])||!Number.isFinite(point[1]))return;minX=Math.min(minX,point[0]);maxX=Math.max(maxX,point[0]);minY=Math.min(minY,point[1]);maxY=Math.max(maxY,point[1]);}\n  for(const line of region.paths) for(const point of line) include(point);\n  if(showWholeLayer) for(const line of region.outlines||[]) for(const point of line)include(point);\n  if(showTravel) for(const motion of region.motions||[]) {include(motion);include(motion.slice(3));}\n  if(!Number.isFinite(minX))return;\n  if(showWholeLayer || $(\'preview-view\')?.value===\'3d\') for(const path of visibleContextPaths()) for(const point of path.points) include(point);\n  const span=Math.max(maxX-minX,maxY-minY,1),pad=span*.12;\n  canvas.setAttribute(\'viewBox\',`${minX-pad} ${minY-pad} ${maxX-minX+pad*2} ${maxY-minY+pad*2}`);\n  for(const id of [\'export-outlines\',\'export-paths\',\'preview-travels\',\'preview-head\',\'preview-context\',\'preview-previous\']) $(id)?.setAttribute(\'transform\',`translate(0 ${minY+maxY}) scale(1 -1)`);\n  for(const line of region.outlines||[]) makePolyline($(\'export-outlines\'),line);\n  for(const path of visibleContextPaths()) { const node=makePolyline($(path.previous?\'preview-previous\':\'preview-context\'),path.points);node.style.stroke=path.color; }\n  const nodes=region.paths.map((line,i)=>{const node=makePolyline($(\'export-paths\'),line);node.dataset.role=region.roles?.[i]||\'support\';if(region.roles)node.style.stroke=pathColors[node.dataset.role];return node;});\n  const ends=[],pathEnds=region.paths.map(()=>0),travels=[];let duration=0;\n  for(const [index,motion] of (region.motions||[]).entries()) {\n    duration+=Math.max(0,motion[6]);ends.push(duration);\n    if(motion[7]===1) pathEnds[motion[8]]=duration;\n    if(showTravel&&motion[7]===0) travels.push({index,node:makePolyline($(\'preview-travels\'),[motion.slice(0,3),motion.slice(3,6)])});\n  }\n  previewScene={region,nodes,ends,pathEnds,travels,duration,fullPoints:region.paths.map(line=>line.map(p=>projectPoint(p).join(\',\')).join(\' \')),states:nodes.map(()=>null)};\n  $(\'preview-nozzle\')?.setAttribute(\'r\',String(span*.009));\n  playbackTime=Math.min(playbackTime,duration);playbackEnabled(duration>0);\n  text(\'preview-caption\',`Overhang ${region.id+1} · Layer ${region.layer} · Z ${region.z} mm · T${region.tool} · ${region.mode===\'wave\'?\'Wave\':\'Arc\'}`);\n  renderPlayback(); renderRegionStats();\n}\nfunction clockText(seconds){const n=Math.max(0,Math.floor(seconds));return `${Math.floor(n/60)}:${String(n%60).padStart(2,\'0\')}`;}\nfunction renderPlayback() {\n  if(!activeRegion||!previewScene)return;\n  const {ends,pathEnds,nodes,travels,duration,fullPoints,states}=previewScene,motions=previewScene.region.motions||[];\n  let low=0,high=ends.length;\n  while(low<high){const middle=(low+high)>>1;if(ends[middle]<=playbackTime)low=middle+1;else high=middle;}\n  const index=Math.min(low,motions.length-1),motion=motions[index];\n  const start=index>0?ends[index-1]:0,ratio=motion?Math.max(0,Math.min(1,(playbackTime-start)/Math.max(motion[6],1e-12))):0;\n  const position=motion?motion.slice(0,3).map((value,axis)=>value+(motion[axis+3]-value)*ratio):null;\n  let printed=0;\n  nodes.forEach((node,path)=>{\n    const complete=pathEnds[path]<=playbackTime;\n    const partial=motion&&ratio>0&&motion[7]===1&&motion[8]===path&&!complete;\n    const state=complete?\'complete\':partial?\'active\':\'future\';\n    if(states[path]!==state){node.toggleAttribute(\'hidden\',state===\'future\'||!pathVisible(node.dataset.role));node.classList.toggle(\'active\',state===\'active\');if(complete)node.setAttribute(\'points\',fullPoints[path]);states[path]=state;}\n    if(complete)printed++;\n    else if(partial)node.setAttribute(\'points\',[...previewScene.region.paths[path].slice(0,motion[9]),position].map(p=>projectPoint(p).join(\',\')).join(\' \'));\n  });\n  for(const travel of travels){travel.node.toggleAttribute(\'hidden\',travel.index>index);if(travel.index===index&&motion[7]===0)travel.node.setAttribute(\'points\',[projectPoint(motion.slice(0,3)),projectPoint(position)].map(p=>p.join(\',\')).join(\' \'));else {const m=motions[travel.index];travel.node.setAttribute(\'points\',[projectPoint(m.slice(0,3)),projectPoint(m.slice(3,6))].map(p=>p.join(\',\')).join(\' \'));}}\n  const nozzle=$(\'preview-nozzle\');if(nozzle&&position){nozzle.removeAttribute(\'hidden\');const point=projectPoint(position);nozzle.setAttribute(\'cx\',point[0]);nozzle.setAttribute(\'cy\',point[1]);}\n  if($(\'preview-progress\'))$(\'preview-progress\').value=String(duration?Math.round(playbackTime/duration*1000):1000);\n  const state=playbackTime>=duration?\'Complete\':motion?.[7]===1?\'Printing\':motion?.[7]===0?\'Travel\':\'Retract / wait\';\n  text(\'preview-progress-label\',`${clockText(playbackTime)} / ${clockText(duration)} · ${printed}/${nodes.length} paths · ${state}${position?\' · Z \'+position[2].toFixed(2)+\' mm\':\'\'}`);\n}\nfunction playbackTick(timestamp) {\n  if(!previewScene){stopPlayback();return;}\n  if(lastFrameTime!==null)playbackTime=Math.min(previewScene.duration,playbackTime+Math.max(0,timestamp-lastFrameTime)/1000*Number($(\'preview-speed\')?.value||20));\n  lastFrameTime=timestamp;renderPlayback();\n  if(playbackTime>=previewScene.duration){stopPlayback();return;}\n  playbackFrame=requestAnimationFrame(playbackTick);\n}\nfunction togglePlayback() {\n  if(playbackFrame!==null){stopPlayback();return;}\n  if(!previewScene||!previewScene.duration)return;\n  if(playbackTime>=previewScene.duration)playbackTime=0;\n  text(\'preview-play\',\'Pause\');$(\'preview-play\').setAttribute(\'aria-label\',\'Pause print animation\');\n  lastFrameTime=null;renderPlayback();playbackFrame=requestAnimationFrame(playbackTick);\n}\nfunction renderReport(report) {\n  lastReport=report || null;\n  text(\'preview-area\',\'\');text(\'preview-time\',\'\');\n  const valid=report && !report.error;\n  text(\'stat-regions\',valid?report.replaced_features:\'—\');\n  text(\'stat-paths\',valid?report.generated_arcs:\'—\');\n  if ($(\'hilbert-summary\')) $(\'hilbert-summary\').hidden = !(valid && report.hilbert_features > 0);\n  text(\'stat-hilbert\',valid?(report.hilbert_features||0):\'—\');\n  text(\'last-report\',!report?\'Slice a model to generate the preview.\':report.error?\'Preview: \'+report.error:`Preview: ${report.replaced_features} regions replaced, ${report.generated_arcs} support paths, ${report.skipped_features} skipped.${report.preview_error?\' \'+report.preview_error:\'\'}`);\n  const reasons=Object.entries(report?.skip_reasons||{}), details=$(\'report-details\'),list=$(\'skip-list\');\n  if(details) details.hidden=!reasons.length;\n  if(list) { list.replaceChildren(); for(const [reason,count] of reasons) { const item=document.createElement(\'li\'); item.textContent=`${count} × ${reason}`; list.appendChild(item); } }\n  populatePreviewChoices(); renderPreviewWarning(); renderSuggestions();\n}\nfunction remember() { draft=collect(); status.textContent=settingsBridge.canSync===true?\'Changes pending…\':\'Unsaved changes.\'; renderState(); scheduleApply(); }\nfunction readonly() { return window.orca.getContext ? !!window.orca.getContext().readOnly : false; }\nasync function initialize(discard=false) {\n  try {\n    let saved=await settingsBridge.getConfig(); if(typeof saved===\'string\') saved=JSON.parse(saved);\n    if(discard===true){draft=null;if(applyTimer!==null){clearTimeout(applyTimer);applyTimer=null;}}\n    const incoming=normalizeSettings(saved);\n    if(draft && savedConfig && (fields.some(key=>incoming[key]!==savedConfig[key]) || JSON.stringify(typeof hostContext===\'undefined\'?null:hostContext)!==JSON.stringify(savedContext)))configConflict=true;\n    const values={...incoming,...draft};\n    for(const key of fields) {\n      const el=$(key); if(!el) continue;\n      if(typeof defaults[key]===\'boolean\') el.checked=values[key]; else el.value=values[key];\n      el.disabled=readonly(); el.removeAttribute?.(\'aria-invalid\');\n    }\n    savedConfig=incoming;savedContext=typeof hostContext===\'undefined\'?null:hostContext;\n    if(discard===true)configConflict=false;\n    const contextNote=all(\'.context-note\')[0];\n    if(contextNote && settingsBridge.getPreview)contextNote.textContent=settingsBridge.canSync===false?"This Orca build cannot edit process settings from this tab. Use Plugin Configuration in the sidebar, then Slice plate.":"Changes apply to the active process after a short pause. Slice plate in Orca to update both previews.";\n    ready=true; renderState(); refreshProfiles();\n    status.textContent=readonly()?\'This preset is read-only.\':draft?\'Unsaved changes.\':\'Settings loaded.\';\n  } catch(error) { status.textContent=\'Could not load settings: \'+error.message; }\n}\nfunction invalid(key,message) {\n  const el=$(key); el?.setAttribute?.(\'aria-invalid\',\'true\');\n  if(el?.closest) {\n    selectView(\'tuning\');\n    const overview=el.closest(\'#view-overview\'); if(overview) selectView(\'overview\');\n    let parent=el.parentElement;\n    while(parent) { if(parent.tagName===\'DETAILS\') parent.open=true; if(parent.dataset?.mode) parent.hidden=false; parent=parent.parentElement; }\n    el.focus();\n  }\n  status.textContent=message;\n}\nasync function saveSettings(automatic=false){\n  if(configConflict){status.textContent=\'Settings changed in Orca. Reload settings before applying edits.\';return false;}\n  if(applyTimer!==null){clearTimeout(applyTimer);applyTimer=null;}\n  if(!ready) { status.textContent=\'Wait for settings to load.\'; return; }\n  if(readonly()) { status.textContent=\'This preset is read-only.\'; return; }\n  if(savingUI) return;\n  const rejectValue=(key,message)=>{if(automatic){$(key)?.setAttribute?.(\'aria-invalid\',\'true\');status.textContent=message;}else invalid(key,message);};\n  const values=collect();\n  let applied=false;\n  for(const key of fields) {\n    $(key)?.removeAttribute?.(\'aria-invalid\');\n    if(typeof values[key]===\'number\' && (!Number.isFinite(values[key]) || $(key)?.value===\'\')) { rejectValue(key,\'Please enter a valid number for \'+key+\'.\'); return; }\n    if($(key)?.checkValidity && !$(key).checkValidity() && !($(key).step?.startsWith(\'0.\') && $(key).validity?.stepMismatch && Number.isFinite(values[key]) && !$(key).validity.rangeOverflow && !$(key).validity.rangeUnderflow)) { rejectValue(key,$(key).validationMessage); return; }\n  }\n  if(values.excluded_layers.trim() && values.excluded_layers.split(\',\').some(entry=>{\n    const numbers=entry.match(/^\\s*([1-9]\\d{0,8})(?:\\s*-\\s*([1-9]\\d{0,8}))?\\s*$/);\n    return !numbers || (numbers[2] && Number(numbers[2])<Number(numbers[1]));\n  })) { rejectValue(\'excluded_layers\',\'Use layer numbers or ranges such as 3, 10-12.\'); return; }\n  if(values.minimum_arc_speed_mm_s>values.arc_speed_mm_s) { rejectValue(\'minimum_arc_speed_mm_s\',\'Minimum speed must not exceed maximum arc speed.\'); return; }\n  if(values.z_min_mm>values.z_max_mm) { rejectValue(\'z_min_mm\',\'Invalid Z range.\'); return; }\n  settingsEpoch++;savingUI=true; $(\'save\').disabled=true; status.textContent=\'Saving…\'; renderPreviewWarning();\n  try {\n    const result=await settingsBridge.saveConfig(values);\n    if(result===false) status.textContent=\'Save failed.\';\n    else {\n      applied=true;savedConfig={...values};savedContext=result?.config_context??savedContext;\n      if(fields.every(key=>collect()[key]===values[key]))draft=null;\n      if(result?.state){canRebuild=!!result.can_rebuild;previewRevision=result.revision;renderReport(result.last_report);renderSliceState(result.state);}\n      status.textContent=result?.preset_override_active?\'The active preset overrides these values. Edit Plugin Configuration in Orca.\':automatic?\'Applied to process. Slice plate in Orca to update the preview.\':\'Saved.\';\n      return true;\n    }\n  } catch(error) {\n    const key=fields.find(key=>error.message.startsWith(key+\' \'));\n    if(key) rejectValue(key,\'Save failed: \'+error.message);\n    else status.textContent=\'Save failed: \'+error.message;\n  }\n  finally { settingsEpoch++;savingUI=false; $(\'save\').disabled=false; renderPreviewWarning();if(applied && draft)scheduleApply(); }\n  return false;\n}\n$(\'save\').onclick=()=>saveSettings();\nif($(\'preview-reslice\'))$(\'preview-reslice\').onclick=async()=>{if(await saveSettings())renderPreviewWarning();};\n// Rendered "Wave settings" labels of a waveoverhangs.com gallery entry -> WAVE_OVERHANG_CONFIG keys.\n// "Wave perimeters" has no plugin equivalent and is left out.\nconst GALLERY={\'line spacing\':\'line_spacing\',\'wave flow\':\'flow_mm3_per_mm\',\'print speed\':\'print_speed\',\'travel speed\':\'travel_speed\',\'fan speed\':\'fan_speed\',\'floor layers\':\'floor_layers\',\'replace bridges\':\'instead_of_bridges\'};\nfunction importProfile(text) {\n  const marker={},explicit={},prefixed=new Set(),ignored=[],gallery={};\n  const lines=text.split(/\\r?\\n/);\n  for(let i=0;i<lines.length;i++) {\n    const line=lines[i];\n    if(line.includes(\'WAVE_OVERHANG_CONFIG\')) for(const m of line.matchAll(/(\\w+)=(\\S+)/g)) marker[ALIASES[m[1]]||m[1]]=m[2];\n    for(const m of line.matchAll(/wave_overhang_(\\w+?)["\']?\\s*[:=]\\s*["\']?([^\\s"\',;]+)/g)) { explicit[m[1]]=m[2]; prefixed.add(m[1]); }\n    const label=line.replace(/\\*/g,\'\').trim();\n    let key=GALLERY[label.toLowerCase()],value=\'\';\n    if(key) value=lines[i+1]||\'\'; // value on the line below\n    else { // "Print speed: 2 mm/s" or "Print speed 2 mm/s" on one line\n      for(const name of Object.keys(GALLERY)) {\n        if(label.toLowerCase().startsWith(name)) { key=GALLERY[name]; value=label.includes(\':\')?label.split(\':\').slice(1).join(\':\'):label.slice(name.length); break; }\n      }\n    }\n    if(!key) continue;\n    const token=(value.replace(/\\\\\\./g,\'.\').replace(/\\*/g,\'\').replace(/^\\s*:\\s*/,\'\').trim().split(/\\s+/)[0]||\'\').toLowerCase();\n    if(token===\'yes\'||token===\'no\') gallery[key]=token===\'yes\'?\'1\':\'0\';\n    else if(token!==\'\'&&Number.isFinite(Number(token))) gallery[key]=token;\n  }\n  const found={...gallery,...marker,...explicit},values={overhang_mode:\'wave\'};\n  for(const [key,raw] of Object.entries(found)) {\n    const spec=IMPORT[key];\n    if(!spec) { if(prefixed.has(key)&&![\'min_angle\',\'spacing_mode\',\'seam_mode\',\'debug_gcode\',\'outer_perimeters\'].includes(key)) ignored.push(\'wave_overhang_\'+key); continue; }\n    const [target,kind]=spec,number=Number(raw);\n    if(kind===\'text\') { if([\'smart\',\'zigzag\',\'monotonic\'].includes(raw.toLowerCase())) values[target]=raw.toLowerCase(); else ignored.push(\'wave_overhang_\'+key); }\n    else if(kind===\'bool\') { if([\'0\',\'1\',\'true\',\'false\'].includes(raw.toLowerCase())) values[target]=[\'1\',\'true\'].includes(raw.toLowerCase()); else ignored.push(\'wave_overhang_\'+key); }\n    else if(!Number.isFinite(number)) ignored.push(\'wave_overhang_\'+key);\n    else if(kind===\'fan\') { values[target[0]]=number>=0; values[target[1]]=Math.max(0,number); }\n    else values[target]=number;\n  }\n  return {values,ignored};\n}\n$(\'import\').onclick=()=>{\n  if(readonly()) { status.textContent=\'This preset is read-only.\'; return; }\n  const text=$(\'import_text\').value||\'\';\n  const {values,ignored}=importProfile(text);\n  const count=Object.keys(values).length-1;\n  if(!count) {\n    status.textContent=/orca_arc_overhang/.test(text) ?\n      \'The config block of a print sliced by this plugin carries no wave settings (the plugin writes them only to the debug header). Paste the "View WaveOverhangs debug header" text instead.\' :\n      \'No wave settings found in the pasted text. Paste a waveoverhangs.com entry (its "Wave settings" section), a WAVE_OVERHANG_CONFIG line, or wave_overhang_ lines.\';\n    return;\n  }\n  for(const [key,value] of Object.entries(values)) { const el=$(key); if(!el) continue; if(typeof value===\'boolean\') el.checked=value; else el.value=value; }\n  remember(); $(\'import_text\').value=\'\';\n  status.textContent=(settingsBridge.canSync===true?`Imported ${count} settings; applying to the active process…`:`Imported ${count} settings; press Save to keep them.`)+(ignored.length?\' No equivalent for: \'+ignored.join(\', \')+\'.\':\'\');\n};\n$(\'refresh\').onclick=()=>initialize(true);\n$(\'settings\').addEventListener(\'input\',event=>{if([\'arc_part_percent\',\'arc_aux_percent\'].includes(event.target.id)) $(\'arc_full_cooling\').checked=true; if(fields.includes(event.target.id)) remember();});\n$(\'settings\').addEventListener(\'change\',event=>{if([\'arc_part_percent\',\'arc_aux_percent\'].includes(event.target.id)) $(\'arc_full_cooling\').checked=true; if(fields.includes(event.target.id)) remember();});\nfor(const button of all(\'[data-view]\')) button.onclick=()=>selectView(button.dataset.view);\nif($(\'open-guide\')) $(\'open-guide\').onclick=()=>selectView(\'guide\');\nif($(\'open-tuning\')) $(\'open-tuning\').onclick=()=>selectView(\'tuning\');\nif($(\'preview-layer\')) $(\'preview-layer\').onchange=()=>fillRegionChoices($(\'preview-layer\').value);\nif($(\'preview-region\')) $(\'preview-region\').onchange=()=>loadPreviewRegion(Number($(\'preview-region\').value));\nif($(\'preview-layer-range\')) $(\'preview-layer-range\').oninput=()=>{$(\'preview-layer\').value=previewLayerKeys[Number($(\'preview-layer-range\').value)];fillRegionChoices($(\'preview-layer\').value);};\nif($(\'preview-prev\')) $(\'preview-prev\').onclick=()=>moveRegion(-1);\nif($(\'preview-next\')) $(\'preview-next\').onclick=()=>moveRegion(1);\nif($(\'preview-play\')) $(\'preview-play\').onclick=togglePlayback;\nif($(\'preview-reset\')) $(\'preview-reset\').onclick=()=>{stopPlayback();playbackTime=0;renderPlayback();};\nif($(\'preview-progress\')) $(\'preview-progress\').oninput=()=>{stopPlayback();playbackTime=Number($(\'preview-progress\').value)/1000*(previewScene?.duration||0);renderPlayback();};\nif($(\'preview-show-travel\')) $(\'preview-show-travel\').onchange=()=>renderSnapshot();\nif($(\'preview-fit\')) $(\'preview-fit\').onclick=()=>{showWholeLayer=!showWholeLayer; $(\'preview-fit\').setAttribute(\'aria-pressed\',String(showWholeLayer)); $(\'preview-fit\').textContent=showWholeLayer?\'Fit support\':\'Show whole layer\'; renderSnapshot();};\ndocument.addEventListener(\'visibilitychange\',()=>{stopPlayback();if(!document.hidden) initialize();});\nif(window.matchMedia?.(\'(max-width: 600px)\').matches && $(\'preview-visibility\'))$(\'preview-visibility\').open=false;\ninitialize();\n\nfunction renderSliceState(state) {\n  previewState=state;renderPreviewWarning();\n  if($(\'preview-permission\'))$(\'preview-permission\').hidden=state!==\'permission\';\n  if($(\'preview-allow\'))$(\'preview-allow\').disabled=!settingsBridge.retryPreview;\n  const messages={waiting:\'Slice a model to generate the preview.\',slicing:\'Slicing your model…\',\n    calculating:\'Calculating Arc/Wave paths…\',stale:\'Model or settings changed. Slice again to update the preview.\',\n    cancelled:\'Slicing stopped. Slice again to generate a preview.\',failed:\'Preview unavailable. Check the message below.\',\n    permission:\'File access is needed. Click Allow access / retry preview and approve the request in Orca.\',\n    unavailable:\'No preview is available for this slice. Slice the model again.\',disabled:\'Select Arc Overhang in the process slicing pipeline, enable it, then slice your model.\'};\n  const complete=state===\'ready\'||state===\'cached\';\n  const noBridges=complete && lastReport?.bridge_features===0;\n  text(\'preview-empty-title\',complete?(noBridges?\'No bridge fill in this slice\':\'No eligible overhangs\'):state===\'calculating\'?\'Building your preview\':state===\'slicing\'?\'Slicing your model\':state===\'stale\'?\'Ready to slice again\':\'Slice preview\');\n  text(\'preview-empty-message\',messages[state] || (noBridges\n    ? \'Arc/Wave uses Bridge or Internal Bridge lines from Orca. This slice has none. Check the Line Type preview in Orca.\'\n    : (lastReport?.region_results?.find(item=>item.reason)?.reason || \'Check the layer and height limits in Fine tuning.\')));\n  if(messages[state]) {\n    text(\'preview-caption\',messages[state]);\n    text(\'last-report\',lastReport?.error?\'Preview: \'+lastReport.error:messages[state]);\n  } else if(complete && !(lastReport?.preview?.layers||[]).length) {\n    text(\'preview-caption\',noBridges?\'No bridge fill in this slice.\':\'No eligible Arc/Wave regions in this slice.\');\n  }\n}\nif($(\'preview-rebuild\'))$(\'preview-rebuild\').onclick=async()=>{\n  if(rebuilding || savingUI || draft || !settingsBridge.rebuildPreview)return;\n  const epoch=++settingsEpoch;\n  rebuilding=true;\n  $(\'preview-rebuild\').disabled=true;\n  text(\'preview-warning-message\',\'Recalculating the last slice…\');\n  try {\n    const response=await settingsBridge.rebuildPreview();\n    if(epoch!==settingsEpoch)return;\n    previewRevision=response.revision;\n    renderReport(response.last_report);\n    renderSliceState(response.state);\n  } catch(error) { text(\'preview-warning-message\',error.message); }\n  finally { rebuilding=false; $(\'preview-rebuild\').disabled=false; }\n};\nif($(\'preview-allow\'))$(\'preview-allow\').onclick=async()=>{\n  if(!settingsBridge.retryPreview)return;\n  $(\'preview-allow\').disabled=true;\n  try{\n    const response=await settingsBridge.retryPreview();\n    previewRevision=response.revision;renderReport(response.last_report);renderSliceState(response.state);\n  }catch(error){status.textContent=error.message;}\n  finally{$(\'preview-allow\').disabled=!settingsBridge.retryPreview;}\n};\nasync function pollSlicePreview() {\n  if(rebuilding || previewPollBusy || savingUI || document.hidden || !settingsBridge.getPreview) return;\n  const epoch=settingsEpoch;\n  previewPollBusy=true;\n  try {\n    const response=await settingsBridge.getPreview();\n    if(epoch!==settingsEpoch)return;\n    canRebuild=!!response.can_rebuild;\n    syncHostSettings(response);\n    if(response.changed) {\n      previewRevision=response.revision;\n      renderReport(response.last_report);\n      renderSliceState(response.state);\n    }\n  } catch(error) { /* The configuration connection reports host failures separately. */ }\n  finally { previewPollBusy=false; }\n}\nif(typeof setInterval===\'function\') setInterval(pollSlicePreview,1500);\n\n// Own local projection and explanatory drawings. No renderer or network dependencies.\nconst pathColors={support:\'#208369\',outer:\'#d08735\',inner:\'#a79c3d\',overhang:\'#b75c75\',bridge:\'#627eb0\',infill:\'#89949c\',solid:\'#9b79b0\',surface:\'#659d9c\',gap:\'#b5907b\',brim:\'#72974b\',other:\'#81888e\'};\nconst pathNames={support:\'Arcs / Waves\',outer:\'Outer walls\',inner:\'Inner walls\',overhang:\'Overhang walls\',bridge:\'Bridges\',infill:\'Sparse infill\',solid:\'Solid infill\',surface:\'Surfaces\',gap:\'Gap fill\',brim:\'Brim / skirt\',other:\'Other\'};\nlet cameraYaw=-.55,cameraPitch=.65;\nconst hiddenRoles=new Set();\nfunction pathVisible(role){return !hiddenRoles.has(role||\'support\');}\nfunction projectPoint(point){\n  if(!point)return [NaN,NaN];\n  const [x,y]=point,z=point[2]??activeRegion?.z??0;\n  if($(\'preview-view\')?.value!==\'3d\')return [x,y];\n  return [x*Math.cos(cameraYaw)-y*Math.sin(cameraYaw),(x*Math.sin(cameraYaw)+y*Math.cos(cameraYaw))*Math.sin(cameraPitch)-z*Math.cos(cameraPitch)];\n}\nfunction layerContext(){return activeRegion?.context||lastReport?.preview?.contexts?.[String(activeRegion?.layer)];}\nfunction displayRegion(){\n  if(!activeRegion)return null;\n  const context=layerContext();\n  if($(\'preview-scope\')?.value===\'layer\'&&context)return {...activeRegion,...context};\n  return activeRegion;\n}\nfunction visibleContextPaths(){\n  const context=layerContext();if(!context)return [];\n  const result=[];\n  if($(\'preview-context-toggle\')?.checked&&$(\'preview-scope\')?.value!==\'layer\'){\n    context.paths.forEach((points,i)=>{const role=context.roles[i];if(role!==\'support\'&&pathVisible(role))result.push({points,color:pathColors[role]||pathColors.other});});\n  }\n  if($(\'preview-previous-toggle\')?.checked)for(const points of context.previous||[])result.push({points,previous:true,color:\'#87919a\'});\n  return result;\n}\nfunction renderRegionStats(){\n  if($(\'preview-fit\'))$(\'preview-fit\').hidden=$(\'preview-scope\')?.value===\'layer\';\n  const r=activeRegion;if(!r)return;\n  const coverage=r.coverage_percent==null?\'\':` · Minimum generated coverage ${Number(r.coverage_percent).toFixed(1)}%`;\n  text(\'preview-area\',`${r.path_count??r.paths.length} support paths${r.deposited_area_mm2==null?\'\':` · Deposited footprint ${r.deposited_area_mm2} mm²`}${coverage}`);\n  text(\'preview-time\',lastReport?.time_change_s==null?\'\':`Estimated print-time change: ${lastReport.time_change_s<0?\'−\':\'+\'}${clockText(Math.abs(lastReport.time_change_s))}`);\n  text(\'preview-motion-note\',($(\'preview-scope\')?.value===\'layer\'&&layerContext()?\'Full selected layer\':\'Selected overhang\')+\' · movement time estimate, without acceleration or heater waits.\');\n}\nfunction renderSuggestions(){\n  const table=$(\'region-results\');\n  if(table){\n    table.replaceChildren();\n    for(const result of lastReport?.region_results||[]){\n      const row=document.createElement(\'tr\');\n      const detail=result.reason || (result.area_mm2+\' mm² · \'+result.coverage_percent+\'% coverage\');\n      for(const value of [result.layer,result.status,detail]){\n        const cell=document.createElement(\'td\');\n        cell.textContent=value;\n        row.appendChild(cell);\n      }\n      if(result.retry_key){\n        const button=document.createElement(\'button\');\n        button.type=\'button\';\n        button.className=\'text-button\';\n        button.disabled=readonly();\n        const key=result.retry_key;\n        const chosen=new Set($(\'region_exceptions\').value.split(\' \').filter(Boolean));\n        button.textContent=chosen.has(key)?\'Restore limits\':\'Retry this bridge\';\n        button.onclick=()=>{\n          if(readonly())return;\n          const keys=new Set($(\'region_exceptions\').value.split(\' \').filter(Boolean));\n          if(keys.has(key))keys.delete(key);\n          else keys.add(key);\n          $(\'region_exceptions\').value=[...keys].join(\' \');\n          remember();\n          renderSuggestions();\n        };\n        row.lastElementChild.append(\' \',button);\n      }\n      table.appendChild(row);\n    }\n    const clear=$(\'clear-exceptions\');\n    clear.hidden=!$(\'region_exceptions\').value || readonly();\n    clear.onclick=()=>{ $(\'region_exceptions\').value=\'\'; remember(); renderSuggestions(); };\n    $(\'region-diagnostics\').hidden=!lastReport?.region_results?.length && clear.hidden;\n  }\n  const select=$(\'suggestion-tool\');if(!select)return;\n  const previous=select.value;select.replaceChildren();\n  for(const item of lastReport?.preview?.suggestions||[]){const option=document.createElement(\'option\');option.value=String(item.tool);option.textContent=`T${item.tool} · ${item.material}`;select.appendChild(option);}\n  if([...select.options].some(option=>option.value===previous))select.value=previous;\n  showSuggestion();\n  refreshProfiles();\n}\nfunction selectedSuggestion(){\n  const item=(lastReport?.preview?.suggestions||[]).find(item=>String(item.tool)===$(\'suggestion-tool\')?.value);\n  const material=$(\'suggestion-material\')?.value||\'auto\';\n  if(!item)return null;\n  if(material===\'auto\')return {...item,selectedMaterial:item.material,automatic:true};\n  return item.materials?.[material]?{...item,values:item.materials[material],selectedMaterial:material,automatic:false}:null;\n}\nfunction showSuggestion(){\n  const suggestion=selectedSuggestion();\n  const spacing = $(\'effective-spacing\');\n  if (spacing) {\n    const nozzle = Number(suggestion?.nozzle), wave = $(\'overhang_mode\').value === \'wave\';\n    const ratio = Number($(wave ? \'wave_spacing_nozzle_ratio\' : \'arc_spacing_nozzle_ratio\').value);\n    const fixed = wave && Number($(\'wave_line_spacing_mm\').value);\n    spacing.textContent = fixed ? `Path spacing · ${fixed} mm` : nozzle > 0\n      ? `${ratio} × ${nozzle} mm nozzle = ${Number((ratio * nozzle).toFixed(3))} mm spacing`\n      : `${ratio} × nozzle diameter · slice to see spacing in mm`;\n  }\n  if($(\'apply-suggestion\'))$(\'apply-suggestion\').disabled=!suggestion||readonly();\n  text(\'suggestion-note\',suggestion ? `${suggestion.selectedMaterial} starting points · ${suggestion.nozzle} mm nozzle · ${suggestion.layer_height} mm layer. Applies to shared plugin settings.${$(\'arc_full_cooling\')?.checked && $(\'overhang_mode\')?.value===\'arc\'?\' Arc fan percentages take priority over support fan settings.\':\'\'}` : lastReport?.preview?.suggestion_error || \'Slice a model to read its nozzle and flow limits.\');\n  const changes = $(\'suggestion-changes\');\n  if (changes) {\n    changes.replaceChildren();\n    for (const [key, proposed] of Object.entries(suggestion?.values || {})) {\n      const field = $(key);\n      if (!field) continue;\n      const label = document.createElement(\'dt\'), value = document.createElement(\'dd\');\n      const current = field.type === \'checkbox\' ? field.checked : field.value;\n      const format = v => typeof v === \'boolean\' ? (v ? \'On\' : \'Off\') : String(v);\n      label.textContent = field.labels[0]?.textContent || key;\n      value.textContent = format(current) === format(proposed) ? format(proposed) : `${format(current)} → ${format(proposed)}`;\n      changes.append(label, value);\n    }\n  }\n}\nfunction renderParameterGuide(){\n  const root=$(\'parameter-guide\');if(!root)return;\n  const overlap=Number($(\'wall_overlap_mm\')?.value||0),spacing=Number($(\'arc_spacing_nozzle_ratio\')?.value||.95);\n  const gap=Number($(\'peel_gap_mm\')?.value||.1),slow=Number($(\'upper_speed_percent\')?.value||50);\n  const cards=[\n    [\'Inner wall overlap\',`Reach into inner walls: ${overlap} mm. In Arc mode, exposed outer and hole walls stay protected; anchoring stops before their beads.`, \'overlap\'],\n    [\'Path spacing\',`Arc spacing is ${spacing} × nozzle diameter. Smaller spacing means more paths.`, \'spacing\'],\n    [\'Removable floor\',`Vertical separation: ${gap} mm. A clear lower-layer insertion is required; otherwise this region is kept unchanged.`, \'gap\'],\n    [\'Layers above support\',`Inside the generated footprint: ${slow}% of the original feed. Outside: original feed.`, \'slow\'],\n    [\'Print sequence\',$(\'print_order\')?.value===\'slicer\'?\'Support follows the sliced Bridge position. Earlier Overhang walls follow support.\':\'Normal walls and infill → Arcs/Waves → Overhang walls, within each tool section.\', \'order\']\n  ];\n  root.replaceChildren();\n  for(const [title,copy,kind] of cards){\n    const card=document.createElement(\'article\'),heading=document.createElement(\'h3\'),note=document.createElement(\'p\');heading.textContent=title;note.textContent=copy;\n    const svg=document.createElementNS(\'http://www.w3.org/2000/svg\',\'svg\');svg.setAttribute(\'viewBox\',\'0 0 300 105\');svg.setAttribute(\'role\',\'img\');svg.setAttribute(\'aria-label\',title+\' concept\');\n    function line(points,color,width=3){const path=document.createElementNS(svg.namespaceURI,\'polyline\');path.setAttribute(\'points\',points);path.setAttribute(\'fill\',\'none\');path.setAttribute(\'stroke\',color);path.setAttribute(\'stroke-width\',width);svg.appendChild(path);}\n    if(kind===\'overlap\'){for(let x=65;x<=125;x+=20)line(`${x},15 ${x},90`,\'#89949c\',5);for(let y=25;y<=85;y+=20)line(`${Math.max(74,125-Math.min(100,overlap*45))},${y} 265,${y}`,\'#208369\');}\n    if(kind===\'spacing\'){const step=Math.max(5,Math.min(25,spacing*18));for(let x=40;x<265;x+=step)line(`${x},90 ${x+18},60 ${x},20`,\'#208369\');}\n    if(kind===\'gap\'){line(\'35,90 35,30 110,30\',\'#89949c\',10);line(\'110,30 270,30\',\'#89949c\',6);line(`95,${40+Math.min(35,gap*110)} 270,${40+Math.min(35,gap*110)}`,\'#208369\',5);}\n    if(kind===\'slow\'){line(\'25,60 100,60\',\'#89949c\',4);line(\'100,60 220,60\',\'#208369\',4);line(\'220,60 280,60\',\'#89949c\',4);for(let x=110;x<220;x+=Math.max(5,slow/4))line(`${x},48 ${x},72`,\'#208369\',2);}\n    if(kind===\'order\'){for(let i=0;i<3;i++){const x=35+i*95;line(`${x},30 ${x+45},30 ${x+45},80 ${x},80 ${x},30`,[\'#89949c\',\'#208369\',\'#b75c75\'][i],3);if(i<2)line(`${x+52},55 ${x+85},55 ${x+77},47`,\'#d08735\',2);}}\n    const button=document.createElement(\'button\');button.type=\'button\';button.className=\'text-button\';button.textContent=\'Replay explanation\';button.onclick=()=>{if(!window.matchMedia?.(\'(prefers-reduced-motion: reduce)\').matches)svg.animate?.([{opacity:.15},{opacity:1}],{duration:650});};\n    card.append(heading,svg,note,button);root.appendChild(card);\n  }\n}\nif($(\'preview-filters\'))for(const [role,name] of Object.entries(pathNames)){\n  const label=document.createElement(\'label\'),input=document.createElement(\'input\'),swatch=document.createElement(\'i\');input.type=\'checkbox\';input.checked=true;input.dataset.role=role;input.setAttribute(\'aria-label\',name);swatch.style.background=pathColors[role];label.append(input,swatch,document.createTextNode(name));$(\'preview-filters\').appendChild(label);\n  input.onchange=()=>{if(input.checked)hiddenRoles.delete(role);else hiddenRoles.add(role);renderSnapshot();};\n}\nfor(const id of [\'preview-view\',\'preview-context-toggle\',\'preview-previous-toggle\'])if($(id))$(id).onchange=()=>renderSnapshot();\nif($(\'preview-scope\'))$(\'preview-scope\').onchange=()=>{stopPlayback();playbackTime=displayRegion()?.duration||0;renderSnapshot();};\nif($(\'preview-home\'))$(\'preview-home\').onclick=()=>{cameraYaw=-.55;cameraPitch=.65;renderSnapshot();};\nif($(\'suggestion-tool\'))$(\'suggestion-tool\').onchange=()=>{showSuggestion();refreshProfiles();};\nif($(\'suggestion-material\'))$(\'suggestion-material\').onchange=showSuggestion;\nif($(\'apply-suggestion\'))$(\'apply-suggestion\').onclick=()=>{\n  if(readonly())return;\n  const item=selectedSuggestion();if(!item)return;\n  for(const [key,value] of Object.entries(item.values)){const el=$(key);if(!el)continue;if(typeof value===\'boolean\')el.checked=value;else el.value=value;}\n  remember();status.textContent=settingsBridge.canSync===true?\'Starting points selected. Applying to the active process…\':\'Starting points applied to draft. Review all tools and save before slicing.\';\n};\nif($(\'export-drawing\')){\n  const svg=$(\'export-drawing\');let drag=null;\n  svg.setAttribute(\'tabindex\',\'0\');\n  svg.addEventListener(\'keydown\',event=>{\n    if(!activeRegion||![\'ArrowLeft\',\'ArrowRight\',\'ArrowUp\',\'ArrowDown\',\'Home\',\'+\',\'-\'].includes(event.key))return;\n    event.preventDefault();\n    if(event.key===\'Home\'){cameraYaw=-.55;cameraPitch=.65;renderSnapshot();return;}\n    const dx=event.key===\'ArrowLeft\'?-1:event.key===\'ArrowRight\'?1:0,dy=event.key===\'ArrowUp\'?-1:event.key===\'ArrowDown\'?1:0;\n    if($(\'preview-view\').value===\'3d\'&&(dx||dy)){cameraYaw+=dx*.1;cameraPitch=Math.max(.15,Math.min(1.5,cameraPitch+dy*.1));renderSnapshot();return;}\n    const b=svg.getAttribute(\'viewBox\').split(\' \').map(Number),scale=event.key===\'+\'?.9:event.key===\'-\'?1.1:1;\n    if(b[2]*scale<.1||b[2]*scale>100000)return;\n    svg.setAttribute(\'viewBox\',`${b[0]+b[2]*dx*.05+b[2]*(1-scale)/2} ${b[1]+b[3]*dy*.05+b[3]*(1-scale)/2} ${b[2]*scale} ${b[3]*scale}`);\n  });\n  svg.addEventListener(\'wheel\',event=>{if(!activeRegion)return;event.preventDefault();const box=svg.getAttribute(\'viewBox\').split(\' \').map(Number),scale=event.deltaY>0?1.12:.89;if(box[2]*scale<.1||box[2]*scale>100000)return;svg.setAttribute(\'viewBox\',`${box[0]+box[2]*(1-scale)/2} ${box[1]+box[3]*(1-scale)/2} ${box[2]*scale} ${box[3]*scale}`);},{passive:false});\n  svg.addEventListener(\'pointerdown\',event=>{if(!activeRegion)return;drag={x:event.clientX,y:event.clientY};svg.setPointerCapture(event.pointerId);});\n  svg.addEventListener(\'pointermove\',event=>{if(!drag)return;const dx=event.clientX-drag.x,dy=event.clientY-drag.y;drag={x:event.clientX,y:event.clientY};if($(\'preview-view\').value===\'3d\'&&!event.shiftKey){cameraYaw+=dx*.008;cameraPitch=Math.max(.15,Math.min(1.5,cameraPitch+dy*.008));renderSnapshot();}else{const b=svg.getAttribute(\'viewBox\').split(\' \').map(Number),matrix=svg.getScreenCTM();if(!matrix)return;const inverse=matrix.inverse();svg.setAttribute(\'viewBox\',`${b[0]-dx*inverse.a-dy*inverse.c} ${b[1]-dx*inverse.b-dy*inverse.d} ${b[2]} ${b[3]}`);}});\n  svg.addEventListener(\'pointerup\',()=>drag=null);svg.addEventListener(\'pointercancel\',()=>drag=null);\n}\n\n\n// Keep personal presets in the local webview. A material match selects a\n// suggestion only. Loading it is an explicit action through the normal editor.\nfunction profileMatch(){\n  const items=lastReport?.preview?.suggestions || [];\n  const item=items.find(entry=>String(entry.tool)===$(\'suggestion-tool\')?.value) || items[0];\n  return item ? JSON.stringify([savedContext?.printer || \'\',item.material,item.nozzle]) : \'\';\n}\nfunction readProfiles(){\n  const profiles=JSON.parse(localStorage.getItem(\'arc-overhang:profiles:v1\') || \'[]\');\n  if(!Array.isArray(profiles))throw new Error(\'Invalid profile list\');\n  return profiles;\n}\nfunction refreshProfiles(){\n  const select=$(\'profile-list\');\n  if(!select)return;\n  try {\n    const profiles=readProfiles();\n    const previous=select.value;\n    select.replaceChildren();\n    const match=profileMatch();\n    profiles.forEach(profile=>{\n      const label=profile.name+(match && profile.match===match?\' · matches slice\':\'\');\n      select.add(new Option(label,profile.name));\n    });\n    if(!profiles.length)select.add(new Option(\'No saved profiles\',\'\'));\n    const suggested=match && profiles.find(profile=>profile.match===match);\n    if(suggested)select.value=suggested.name;\n    else if(profiles.some(profile=>profile.name===previous))select.value=previous;\n    $(\'profile-load\').disabled=readonly() || !profiles.length;\n  } catch {\n    text(\'profile-info\',\'Local storage is unavailable. Use an Orca process preset to keep your settings.\');\n    $(\'profile-load\').disabled=true;\n    $(\'profile-save\').disabled=true;\n  }\n  $(\'profile-reset\').disabled=readonly();\n}\nfunction applyProfile(values){\n  if(readonly() || !ready || configConflict)return;\n  for(const key of fields){\n    if(key===\'enabled\'||!Object.hasOwn(values,key))continue;\n    const field=$(key);\n    if(typeof defaults[key]===\'boolean\')field.checked=values[key];\n    else field.value=values[key];\n  }\n  remember();\n  renderSuggestions();\n}\nif($(\'profiles\')){\n  $(\'profile-save\').onclick=()=>{\n    const name=$(\'profile-name\').value.trim();\n    if(!name)return text(\'profile-info\',\'Enter a name for this profile.\');\n    const values=collect();\n    if(fields.some(key=>typeof values[key]===\'number\' && (!Number.isFinite(values[key]) || $(key).value===\'\' || $(key).validity.rangeUnderflow || $(key).validity.rangeOverflow || ($(key).step===\'1\' && $(key).validity.stepMismatch))))\n      return text(\'profile-info\',\'Correct invalid settings before saving a profile.\');\n    delete values.enabled;\n    delete values.region_exceptions;\n    delete values.excluded_layers;\n    try {\n      const profiles=readProfiles();\n      if(profiles.some(p=>p.name===name))return text(\'profile-info\',\'Choose a different name. This profile already exists.\');\n      profiles.push({name,values,match:profileMatch()});\n      localStorage.setItem(\'arc-overhang:profiles:v1\',JSON.stringify(profiles));\n      refreshProfiles();\n      $(\'profile-list\').value=name;\n      $(\'profile-name\').value=\'\';\n      text(\'profile-info\',\'Profile saved on this device.\');\n    } catch { text(\'profile-info\',\'Could not save this profile on this device.\'); }\n  };\n  $(\'profile-load\').onclick=()=>{\n    const profile=readProfiles().find(p=>p.name===$(\'profile-list\').value);\n    if(profile)applyProfile(profile.values);\n  };\n  $(\'profile-reset\').onclick=()=>applyProfile(defaults);\n  refreshProfiles();\n}\n\n// The same diagrams serve the process dialog and the workspace tab. Draw only\n// the active one so opening the page never builds dozens of hidden SVG trees.\n(function installFieldHelp() {\n  const tip = $(\'setting-tip\');\n  if (!tip) return;\n  const svg = tip.querySelector(\'svg\');\n  const accent = \'var(--accent)\', base = \'var(--muted)\', warm = \'var(--warm)\';\n  const topics = {\n    skip: \'excluded_layers\',\n    paths: \'overhang_mode wave_pattern wave_instead_of_bridges adaptive_paths\',\n    order: \'print_order\',\n    pattern: \'next_layer_pattern wave_floor_use_hilbert wave_floor_hilbert_density_percent\',\n    spacing: \'arc_spacing_nozzle_ratio wave_line_spacing_mm wave_spacing_nozzle_ratio wave_corner_spacing_mm\',\n    rim: \'arc_anchor_rings\',\n    overlap: \'wall_overlap_mm wave_perimeter_overlap_mm\',\n    radius: \'arc_center_offset_mm max_radius_mm max_centers points_per_circle\',\n    corner: \'wave_corner_taper wave_corner_distance_mm wave_corner_angle_deg\',\n    flow: \'flow_multiplier wave_flow_mm3_per_mm initial_flow_percent\',\n    speed: \'arc_speed_mm_s minimum_arc_speed_mm_s wave_speed_mm_s wave_perimeter_speed_mm_s wave_floor_print_speed_mm_s wave_floor_perimeter_speed_mm_s far_speed_percent upper_speed_percent\',\n    fan: \'arc_part_percent arc_aux_percent arc_full_cooling wave_fan_override wave_fan_percent wave_aux_fan_override wave_aux_fan_percent wave_floor_fan_override wave_floor_fan_percent wave_floor_aux_fan_override wave_floor_aux_fan_percent support_fan_override support_fan_percent initial_fan_percent\',\n    channel: \'arc_aux_channel arc_klipper_aux_name\',\n    heat: \'wave_temperature_c\',\n    time: \'path_cooling_s minimum_arc_time_s wave_min_time_s wave_min_layer_time_s\',\n    layer: \'upper_slowdown_layers wave_floor_layers wave_floor_hilbert_layers wave_floor_speed_ramp\',\n    count: \'initial_path_count wave_max_iterations\',\n    gap: \'support_mode peel_gap_mm z_hop_mm\',\n    travel: \'travel_speed_mm_s wave_travel_speed_mm_s connected_travel_mm wipe_mm edge_coast_mm\',\n    retract: \'retract_length_mm retract_speed_mm_s wave_end_retract_mm\',\n    acceleration: \'support_acceleration_mm_s2\',\n    area: \'minimum_area_mm2 wave_min_new_area_mm2 minimum_coverage_percent\',\n    length: \'max_edge_gap_mm minimum_overhang_length_mm wave_min_length_mm wave_min_width_mm\',\n    height: \'z_min_mm z_max_mm\'\n  };\n  const explain = {\n    overhang_mode:\'Arcs grow in concentric paths. Waves advance from the supported edge.\',\n    print_order:\'Walls and infill print first to give the arcs an anchor. Overhang walls follow the arcs within each tool section. Slicer order uses the original bridge position.\',\n    next_layer_pattern:\'Choose the path for eligible solid infill directly above the new support.\',\n    arc_part_percent:\'Part fan output during Arcs and the next two layers. Editing this value enables Arc cooling.\',\n    arc_aux_percent:\'Auxiliary fan output during Arcs and the next two layers. Set its printer channel in Fine tuning.\',\n    minimum_arc_speed_mm_s:\'Lower speed limit when slowing a short arc to give it more cooling time.\',\n    arc_center_offset_mm:\'Moves the arc center relative to the chosen starting point.\',\n    max_radius_mm:\'Limits the radius of a generated arc.\',\n    max_centers:\'Limits the number of candidate arc centers.\',\n    points_per_circle:\'More points divide a circle into shorter straight segments.\',\n    flow_multiplier:\'Scales the extrusion along each Arc path.\',\n    initial_flow_percent:\'Sets flow for the first group of support paths.\',\n    initial_path_count:\'Number of starting paths that use initial flow and cooling.\',\n    minimum_arc_time_s:\'Short arcs slow down to approach this duration, within the speed limits.\',\n    support_mode:\'Integrated support replaces bridge paths. Removable floors sit below the model where clearance permits.\',\n    upper_slowdown_layers:\'Number of layers slowed within the support footprint.\',\n    upper_speed_percent:\'Percentage of sliced speed inside the footprint above support.\',\n    far_speed_percent:\'Scales print speed at the far end of the sequence of support paths.\',\n    adaptive_paths:\'Favors supported starting points and paths connected to earlier branches.\',\n    path_cooling_s:\'Reserves cooling time for each support path.\',\n    initial_fan_percent:\'Fan output for the initial group of support paths.\',\n    support_fan_override:\'Use a separate fan setting while printing generated support.\',\n    support_fan_percent:\'Fan output while the support cooling override is active.\',\n    peel_gap_mm:\'Vertical separation between the removable floor and the model.\',\n    edge_coast_mm:\'Ends extrusion before the free end of the path.\',\n    wipe_mm:\'Moves back along the deposited path before travel.\',\n    connected_travel_mm:\'Short jumps between connected paths can skip retraction.\',\n    travel_speed_mm_s:\'Nozzle speed when moving between paths without depositing filament.\',\n    support_acceleration_mm_s2:\'Limits how quickly the nozzle changes speed on generated support.\',\n    retract_length_mm:\'Length of filament pulled back before travel.\',\n    retract_speed_mm_s:\'Speed at which the extruder pulls filament back.\',\n    max_edge_gap_mm:\'Maximum allowed gap at the edge of a support path.\',\n    minimum_coverage_percent:\'Minimum fraction of the eligible footprint that generated paths must cover.\',\n    z_min_mm:\'Lower height limit for processing overhang regions.\',\n    z_max_mm:\'Upper height limit for processing overhang regions.\'\n  };\n  function draw(key, kind, field) {\n    svg.replaceChildren();\n    const raw = field.value, n = Number(raw) || 0;\n    const bounded = (x, lo, hi) => Math.min(hi, Math.max(lo, x));\n    const on = field.type !== \'checkbox\' || field.checked;\n    function shape(tag, attrs) {\n      const el = document.createElementNS(svg.namespaceURI,tag);\n      for (const [name,val] of Object.entries(attrs)) el.setAttribute(name,val);\n      svg.appendChild(el);\n      return el;\n    }\n    function path(d, stroke=accent, width=3, dash=\'\') {\n      return shape(\'path\',{d,stroke,fill:\'none\',\'stroke-width\':width,\'stroke-linecap\':\'round\',\'stroke-linejoin\':\'round\',\'stroke-dasharray\':dash});\n    }\n    function circle(x,y,r,color) { shape(\'circle\',{cx:x,cy:y,r,fill:color}); }\n    function caption(x,y,copy) {\n      shape(\'text\',{x,y,fill:base,\'font-size\':10,\'text-anchor\':\'middle\'}).textContent=copy;\n    }\n    function arc(x,y,r) { path(`M${x} ${y} q0 ${-r} ${r} ${-r}`); }\n    function bar(x,y,w,h,color) { shape(\'rect\',{x,y,width:w,height:h,rx:2,fill:color}); }\n    switch(kind) {\n      case \'skip\':\n        for(let i=0;i<5;i++) bar(38,10+i*13,90,7,i===2?base:accent);\n        caption(174,41,\'Skipped layer\'); break;\n      case \'overlap\': {\n        const end=148-bounded(n*60,0,85);\n        for(let x=38;x<=148;x+=22) path(`M${x} 12v53`,x===38?warm:base,5);\n        for(let y=21;y<=58;y+=18) path(`M${end} ${y}H214`);\n        caption(49,78,\'Exposed wall\'); caption(183,78,\'Support\'); break;\n      }\n      case \'rim\': {\n        const ellipse=(rx,ry,stroke,width)=>shape(\'ellipse\',{cx:117,cy:35,rx,ry,stroke,fill:\'none\',\'stroke-width\':width});\n        ellipse(83,29,warm,2);\n        ellipse(73,24,base,5);\n        const visible=bounded(Math.floor(n),0,12);\n        const pitch=Math.min(4,20/Math.max(1,visible));\n        for(let i=0;i<visible;i++) ellipse(72-i*pitch,23-i*pitch,accent,Math.min(2,pitch*.7));\n        path(\'M39 45 26 65h12\',warm,1);\n        caption(53,78,\'Outer wall\');\n        caption(168,78,n===0?\'Rings off\':n>visible?`${n} rings (detail)`:`${n} anchor ring${n===1?\'\':\'s\'}`);\n        break;\n      }\n      case \'spacing\': {\n        const step=bounded(7+n*(key.includes(\'ratio\')?16:30),7,36);\n        for(let r=15;r<128;r+=step) path(`M50 ${r+5}Q50 8 ${50+r} 8`); break;\n      }\n      case \'paths\':\n        if(key===\'wave_instead_of_bridges\'){\n          bar(20,54,30,17,base);bar(185,54,30,17,base);\n          if(on){for(let i=0;i<7;i++)path(`M${49+i*20} 54q15 -20 0 -35`);}\n          else{for(let y=42;y<=53;y+=5)path(`M35 ${y}h165`,base);}\n          break;\n        }\n        path(\'M39 65V15H63\',base,6);\n        for(let i=0;i<6;i++) {\n          if(raw===\'arc\'||key===\'adaptive_paths\') arc(54+i*5,66,15+i*8);\n          else path(`M${68+i*22} 14q20 25 0 50`);\n        }\n        if(raw===\'zigzag\') for(let i=0;i<5;i++) path(`M${68+i*22} ${i%2?14:64}h22`);\n        if(key===\'adaptive_paths\' && on) circle(54,65,5,warm);\n        break;\n      case \'order\': {\n        const labels=raw===\'slicer\'?[\'Sliced paths\',\'Bridge slot\',\'Following paths\']:[\'Walls + infill\',\'Arcs / Waves\',\'Overhang walls\'];\n        labels.forEach((v,i)=>{bar(9+i*77,27,64,8,i===1?accent:base);caption(41+i*77,58,v);});break;\n      }\n      case \'pattern\':\n        if(raw===\'hilbert\'||(key===\'wave_floor_use_hilbert\'&&on)||key.includes(\'density\')){\n          // A second-order Hilbert curve, traversed in deposition order.\n          const vertices=[[0,0],[1,0],[1,1],[0,1],[0,2],[0,3],[1,3],[1,2],\n                          [2,2],[2,3],[3,3],[3,2],[3,1],[2,1],[2,0],[3,0]];\n          const pitch=key.includes(\'density\')?bounded(24-n*.09,15,24):18;\n          path(vertices.map(([x,y],i)=>(i?\'L\':\'M\')+(90+x*pitch)+\' \'+(5+y*pitch)).join(\' \'));\n        }else for(let i=0;i<8;i++)path(`M${25+i*21} 59l31 -38`); break;\n      case \'fan\': {\n        const aux=key.includes(\'aux\'), percent=field.type===\'checkbox\'?(on?100:0):bounded(n,0,100);\n        const x=aux?45:119;\n        circle(x,25,14,base);circle(x,25,5,accent);\n        for(let i=-1;i<=1;i++)path(aux?`M65 ${24+i*7}q40 0 ${50+percent*.67} ${18+i*5}`:`M${x+i*7} 43l${i*10} ${5+percent*.18}`,percent?accent:base,2,percent?\'\':\'3 4\');\n        path(\'M78 70h113\',base,5); break;\n      }\n      case \'channel\':\n        caption(45,40,\'Printer\');path(\'M73 35h53m-8 -7 8 7-8 7\');caption(178,40,raw||\'Auto channel\');break;\n      case \'radius\':\n        if(key===\'max_centers\'){for(let i=0;i<bounded(n,1,16);i++)circle(28+(i%8)*23,25+Math.floor(i/8)*25,4,accent);}\n        else if(key===\'points_per_circle\'){const m=bounded(n,3,80);let d=\'\';for(let i=0;i<m;i++){const a=i*2*Math.PI/m,x=120+60*Math.cos(a),y=40+31*Math.sin(a);d+=(i?\'L\':\'M\')+x+\' \'+y;circle(x,y,1.3,base);}path(d+\'Z\');}\n        else {const x=key===\'arc_center_offset_mm\'?45+bounded(n*5,0,45):47;circle(x,62,4,warm);const r=key===\'max_radius_mm\'?bounded(n,12,65):46;arc(x,62,r);path(`M${x} 62l${r} ${-r}`,base,1,\'4 4\');}break;\n      case \'corner\': {\n        const y=key.includes(\'angle\')?bounded(n*.4,5,60):25;\n        path(`M42 67L90 ${y}l117 44`,base);\n        if(on) for(let i=1;i<=3;i++)path(`M${66-i*2} ${y+28+i*4}l25 -24l${key.includes(\'distance\')?bounded(n*10,12,96):40} 15`);break;\n      }\n      case \'flow\':\n        path(\'M32 50q67 -53 174 -11\',accent,bounded(n*(key.includes(\'percent\')?.08:key.startsWith(\'wave\')?40:8),1,20));break;\n      case \'speed\': case \'acceleration\':\n        path(\'M24 63h194\',base,2);path(kind===\'acceleration\'?`M30 59l${bounded(140/(1+n/500),8,140)} -40h44`:`M28 43h${bounded(15+n*2,15,175)}l-7 -6`);\n        caption(119,77,kind===\'acceleration\'?\'Time →\':\'Along the printed path\');break;\n      case \'heat\':\n        path(\'M88 13h63v20l-23 23h-17L88 33Z\',base);for(let i=0;i<bounded(Math.ceil(n/70),0,5);i++)path(`M${92+i*12} 73q8 -5 0 -12`,warm,2);break;\n      case \'time\':\n        shape(\'circle\',{cx:83,cy:39,r:26,stroke:base,fill:\'none\',\'stroke-width\':3});path(\'M83 19v20l14 7\');caption(164,43,n+\' s\');break;\n      case \'layer\': case \'height\':\n        for(let i=0;i<7;i++){const active=kind===\'layer\'?i<bounded(n,0,7):key===\'z_min_mm\'?i>=3:i<=3;bar(45,63-i*8,150,4,active?accent:base);}\n        if(kind===\'height\')path(\'M29 40h181\',warm,1,\'3 4\');break;\n      case \'count\':\n        for(let i=0;i<9;i++)path(`M${38+i*18} 62v-41`,i<n?accent:base);break;\n      case \'gap\': {\n        const lift=key===\'support_mode\'?(raw===\'removable\'?19:0):bounded(n*34,0,38);\n        if(key===\'z_hop_mm\'){path(\'M27 60h186\',base,6);path(`M45 55v-${lift}h148v${lift}`,accent,3,\'5 4\');}\n        else{path(\'M44 21h152\',base,7);path(`M44 ${29+lift}h152`,accent,5);}break;\n      }\n      case \'travel\':\n        path(\'M25 57h60m67 -29h58\',base,6);\n        if(key===\'wipe_mm\'||key===\'edge_coast_mm\')path(`M85 57h-${bounded(n*15,1,59)}`,warm,3);\n        else path(\'M85 57l67 -29\',accent,2,\'5 4\');break;\n      case \'retract\':\n        path(\'M91 34h54v18l-19 18h-16L91 52Z\',base);path(`M118 49V${40-bounded(n*4,4,31)}l-6 7`);break;\n      case \'area\': {\n        const w=key.includes(\'percent\')?bounded(n,0,100):bounded(Math.sqrt(n)*6,6,101);\n        shape(\'rect\',{x:58,y:12,width:110,height:53,fill:\'none\',stroke:base,\'stroke-dasharray\':\'4 3\'});\n        bar(61,15,w,47,accent);break;\n      }\n      case \'length\':\n        path(\'M42 19v42m0 -21h148m0 -21v42\',base,2);path(`M43 40h${bounded(n*8,2,147)}`,accent,5);break;\n    }\n  }\n  let active=null, pinned=false, closeTimer;\n  function cancelClose(){ clearTimeout(closeTimer); }\n  function delayClose(){ cancelClose(); closeTimer=setTimeout(()=>{if(!pinned)hide();},160); }\n  tip.addEventListener(\'pointerenter\',cancelClose);\n  tip.addEventListener(\'pointerleave\',delayClose);\n  function hide() { cancelClose(); if(active) active.button.removeAttribute(\'aria-describedby\'); tip.hidden=true; active=null; pinned=false; }\n  function position() {\n    if(!active)return;\n    const r=active.button.getBoundingClientRect(), box=tip.getBoundingClientRect();\n    if(r.bottom<0 || r.top>innerHeight || !r.width){hide();return;}\n    tip.style.left=Math.max(8,Math.min(innerWidth-box.width-8,r.left))+\'px\';\n    tip.style.top=Math.max(8,Math.min(innerHeight-box.height-8,r.bottom+box.height+10<=innerHeight?r.bottom+7:r.top-box.height-7))+\'px\';\n  }\n  function show(item) {\n    cancelClose();\n    if(active && active!==item)hide();\n    active=item;\n    const {field,key,kind,label,button}=item;\n    tip.querySelector(\'strong\').textContent=label.textContent;\n    const unit=field.closest(\'.field\').querySelector(\'.number-control span\')?.textContent || \'\';\n    tip.querySelector(\'output\').textContent=field.type===\'checkbox\'?(field.checked?\'On\':\'Off\'):field.selectedOptions?.[0]?.textContent || [field.value,unit].filter(Boolean).join(\' \');\n    tip.querySelector(\'p\').textContent=explain[key] || field.closest(\'.field\').querySelector(\'.field-help\')?.textContent || label.textContent;\n    draw(key,kind,field);\n    tip.hidden=false;button.setAttribute(\'aria-describedby\',tip.id);position();\n  }\n  for(const [kind,keys] of Object.entries(topics)) for(const key of keys.split(\' \')) {\n    const field=$(key), label=field?.labels?.[0];\n    if(!label)continue;\n    const wrap=document.createElement(\'span\'), button=document.createElement(\'button\');\n    wrap.className=\'field-name\';button.type=\'button\';button.className=\'field-info\';button.textContent=\'?\';\n    button.setAttribute(\'aria-label\',\'Explain \'+label.textContent);\n    label.before(wrap);wrap.append(label,button);\n    const item={key,kind,field,label,button};\n    wrap.addEventListener(\'pointerenter\',e=>{if(e.pointerType!==\'touch\'&&!pinned)show(item);});\n    wrap.addEventListener(\'pointerleave\',()=>{if(active===item&&!pinned&&document.activeElement!==button)delayClose();});\n    button.addEventListener(\'focus\',()=>show(item));\n    button.addEventListener(\'blur\',hide);\n    button.addEventListener(\'click\',()=>{if(active===item&&pinned)hide();else{show(item);pinned=true;}});\n    field.addEventListener(\'input\',()=>{if(active===item)show(item);});\n  }\n  document.addEventListener(\'keydown\',e=>{if(e.key===\'Escape\')hide();});\n  document.addEventListener(\'pointerdown\',e=>{if(active&&!active.button.parentElement.contains(e.target)&&!tip.contains(e.target))hide();});\n  window.addEventListener(\'resize\',position);\n  window.addEventListener(\'scroll\',position,true);\n})();\n</script></body></html>\n'

VERSION = "1.0.2"
MARKER = "; ARC_OVERHANG_PLUGIN:"
DEFAULTS = {
    "enabled": True,
    "arc_full_cooling": True,
    "arc_part_percent": 100.0,
    "arc_aux_percent": 100.0,
    "arc_aux_channel": "auto",
    "arc_klipper_aux_name": "",
    "arc_anchor_rings": 2,
    "support_mode": "integrated",
    "peel_gap_mm": 0.1,
    "upper_slowdown_layers": 0,
    "upper_speed_percent": 50.0,
    "adaptive_paths": False,
    "path_cooling_s": 0.0,
    "support_acceleration_mm_s2": 0.0,
    "support_fan_percent": 0.0,
    "support_fan_override": False,
    "initial_path_count": 0,
    "initial_flow_percent": 100.0,
    "initial_fan_percent": 70.0,
    "far_speed_percent": 100.0,
    "edge_coast_mm": 0.0,
    "wipe_mm": 0.0,
    "connected_travel_mm": 0.0,
    "next_layer_pattern": "slicer",
    "print_order": "layer_tail",
    "overhang_mode": "arc",
    "wave_pattern": "smart",
    "wave_spacing_nozzle_ratio": 0.875,
    "wave_line_spacing_mm": 0.35,
    "wave_speed_mm_s": 2.0,
    "wave_travel_speed_mm_s": 40.0,
    "wave_flow_mm3_per_mm": 0.15,
    "wave_perimeter_overlap_mm": 0.1,
    "wave_min_width_mm": 0.7,
    "wave_min_new_area_mm2": 0.01,
    "wave_min_length_mm": 0.0,
    "wave_max_iterations": 0,
    "wave_corner_taper": False,
    "wave_corner_spacing_mm": 0.2,
    "wave_corner_distance_mm": 3.0,
    "wave_corner_angle_deg": 90.0,
    "wave_fan_override": False,
    "wave_fan_percent": 100.0,
    "wave_aux_fan_override": False,
    "wave_aux_fan_percent": 0.0,
    "wave_temperature_c": 0.0,
    "wave_min_time_s": 0.0,
    "wave_min_layer_time_s": 0.0,
    "wave_instead_of_bridges": True,
    "wave_end_retract_mm": 0.0,
    "wave_perimeter_speed_mm_s": 0.0,
    "wave_floor_layers": 2,
    "wave_floor_print_speed_mm_s": 0.0,
    "wave_floor_perimeter_speed_mm_s": 0.0,
    "wave_floor_speed_ramp": 0,
    "wave_floor_use_hilbert": False,
    "wave_floor_hilbert_layers": 0,
    "wave_floor_hilbert_density_percent": 100.0,
    "wave_floor_fan_override": False,
    "wave_floor_fan_percent": 0.0,
    "wave_floor_aux_fan_override": False,
    "wave_floor_aux_fan_percent": 0.0,
    "z_hop_mm": 0.0,
    "arc_speed_mm_s": 1.5,
    "minimum_arc_speed_mm_s": 0.5,
    "travel_speed_mm_s": 30.0,
    "arc_spacing_nozzle_ratio": 0.95,
    "wall_overlap_mm": 0.2,
    "arc_center_offset_mm": 2.0,
    "max_radius_mm": 100.0,
    "minimum_area_mm2": 50.0,
    "minimum_overhang_length_mm": 5.0,
    "minimum_coverage_percent": 90.0,
    "flow_multiplier": 1.35,
    "minimum_arc_time_s": 3.0,
    "max_edge_gap_mm": 0.8,
    "points_per_circle": 80,
    "max_centers": 2000,
    "retract_length_mm": 0.8,
    "retract_speed_mm_s": 35.0,
    "excluded_layers": "",
    "region_exceptions": "",
    "z_min_mm": 0.0,
    "z_max_mm": 10000.0,
}
CHOICES = {"arc_aux_channel": ("auto", "off", "P1", "P2", "P3", "P4"), "support_mode": ("integrated", "removable"), "print_order": ("layer_tail", "slicer"), "next_layer_pattern": ("slicer", "hilbert"), "overhang_mode": ("arc", "wave"),
           "wave_pattern": ("smart", "zigzag", "monotonic")}
CONFIG_KEYS = ("nozzle_diameter", "filament_diameter", "outer_wall_line_width",
               "line_width", "layer_height", "filament_flow_ratio", "use_volumetric_e",
               "filament_max_volumetric_speed", "filament_type", "fan_max_speed")
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
WORD = re.compile(r"([A-Z])\s*(" + NUMBER + r")", re.I)

class UnsupportedGCode(ValueError):
    pass

class Cancelled(RuntimeError):
    pass

def layer_ranges(value):
    """Match Orca's one-based layer numbers without expanding large ranges."""
    if not isinstance(value, str):
        raise ValueError("Excluded layers must be a list of layer numbers.")
    ranges = []
    if value.strip():
        for entry in value.split(","):
            match = re.fullmatch(r"\s*([1-9][0-9]{0,8})(?:\s*-\s*([1-9][0-9]{0,8}))?\s*", entry)
            if not match or int(match[2] or match[1]) < int(match[1]):
                raise ValueError("Use layer numbers or ranges such as 3, 10-12.")
            ranges.append((int(match[1]), int(match[2] or match[1])))
    return ranges


def configuration(overrides=None):
    result = dict(DEFAULTS)
    if overrides:
        if not isinstance(overrides, dict):
            raise ValueError("Plugin configuration must be a JSON object.")
        unknown = set(overrides) - set(DEFAULTS)
        if unknown:
            raise ValueError("Unknown settings: " + ", ".join(sorted(unknown)))
        result.update(overrides)
    if isinstance(result["arc_anchor_rings"], bool):
        result["arc_anchor_rings"] = 2 if result["arc_anchor_rings"] else 0
    for key, value in result.items():
        if isinstance(DEFAULTS[key], bool):
            if type(value) is not bool:
                raise ValueError(key + " must be true or false.")
        elif key == "excluded_layers":
            layer_ranges(value)
        elif key == "region_exceptions":
            if not isinstance(value, str) or any(not re.fullmatch("[0-9a-f]{24}", v) for v in value.split()):
                raise ValueError("Invalid region selection.")
        elif key == "arc_klipper_aux_name":
            if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_]{0,64}", value):
                raise ValueError("Use the configured auxiliary fan name (letters, digits and underscores).")
        elif isinstance(DEFAULTS[key], str):
            if type(value) is not str or value not in CHOICES[key]:
                raise ValueError(key + " must be one of: " + ", ".join(CHOICES[key]) + ".")
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(key + " must be a finite number.")
        elif value < 0:
            raise ValueError(key + " must not be negative.")
    for key in ("arc_speed_mm_s", "minimum_arc_speed_mm_s", "travel_speed_mm_s",
                "arc_spacing_nozzle_ratio", "max_radius_mm", "flow_multiplier",
                "minimum_arc_time_s", "max_edge_gap_mm", "retract_speed_mm_s",
                "wave_speed_mm_s", "wave_flow_mm3_per_mm", "wave_travel_speed_mm_s"):
        if result[key] <= 0:
            raise ValueError(key + " must be greater than 0.")
    if result["minimum_arc_speed_mm_s"] > result["arc_speed_mm_s"]:
        raise ValueError("Minimum arc speed exceeds maximum arc speed.")
    for key in ("arc_spacing_nozzle_ratio", "wave_spacing_nozzle_ratio"):
        if not 0.1 <= result[key] <= 1.5:
            raise ValueError(key + " must be between 0.1 and 1.5.")
    if result["wave_line_spacing_mm"] and not 0.05 <= result["wave_line_spacing_mm"] <= 1.5:
        raise ValueError("wave_line_spacing_mm must be 0 (use the ratio) or between 0.05 and 1.5.")
    if not 0 <= result["wave_fan_percent"] <= 100:
        raise ValueError("wave_fan_percent must be between 0 and 100.")
    if result["wave_temperature_c"] and not 100 <= result["wave_temperature_c"] <= 400:
        raise ValueError("wave_temperature_c must be 0 (off) or between 100 and 400.")
    if not 10 <= result["wave_corner_angle_deg"] <= 179:
        raise ValueError("wave_corner_angle_deg must be between 10 and 179.")
    count = result["arc_anchor_rings"]
    if int(count) != count:
        raise ValueError("Anchor rings must be a whole number.")
    result["arc_anchor_rings"] = int(count)
    if int(result["wave_max_iterations"]) != result["wave_max_iterations"]:
        raise ValueError("wave_max_iterations must be a whole number.")
    if result["wave_corner_taper"] and not 0 < result["wave_corner_spacing_mm"]:
        raise ValueError("wave_corner_spacing_mm must be greater than 0 when the corner taper is on.")
    for key in ("wave_min_time_s", "wave_min_layer_time_s"):
        if result[key] > 600:
            raise ValueError(key + " must not exceed 600.")
    for key, top in (("wave_floor_layers", 20), ("wave_floor_hilbert_layers", 20), ("wave_floor_speed_ramp", 64)):
        if int(result[key]) != result[key] or result[key] > top:
            raise ValueError(f"{key} must be a whole number from 0 to {top}.")
    for key in ("wave_perimeter_speed_mm_s", "wave_floor_print_speed_mm_s", "wave_floor_perimeter_speed_mm_s"):
        if result[key] > 1000:
            raise ValueError(key + " must not exceed 1000.")
    for key in ("wave_floor_fan_percent", "wave_floor_aux_fan_percent", "wave_aux_fan_percent"):
        if result[key] > 100:
            raise ValueError(key + " must be between 0 and 100.")
    if not 1 <= result["wave_floor_hilbert_density_percent"] <= 100:
        raise ValueError("wave_floor_hilbert_density_percent must be between 1 and 100.")
    if result["wave_end_retract_mm"] > 10:
        raise ValueError("wave_end_retract_mm must not exceed 10.")
    if not 50 <= result["minimum_coverage_percent"] <= 100:
        raise ValueError("minimum_coverage_percent must be between 50 and 100.")
    if not 16 <= result["points_per_circle"] <= 80 or int(result["points_per_circle"]) != result["points_per_circle"]:
        raise ValueError("points_per_circle must be an integer from 16 to 80.")
    if not 1 <= result["max_centers"] <= 10000 or int(result["max_centers"]) != result["max_centers"]:
        raise ValueError("max_centers must be an integer from 1 to 10000.")
    if result["z_min_mm"] > result["z_max_mm"]:
        raise ValueError("z_min_mm exceeds z_max_mm.")
    for key in ("upper_slowdown_layers", "initial_path_count"):
        if int(result[key]) != result[key] or result[key] > 20:
            raise ValueError(key + " must be a whole number from 0 to 20.")
    for key in ("upper_speed_percent", "far_speed_percent"):
        if not 1 <= result[key] <= 100:
            raise ValueError(key + " must be between 1 and 100.")
    for key in ("support_fan_percent", "initial_fan_percent", "arc_part_percent", "arc_aux_percent"):
        if result[key] > 100:
            raise ValueError(key + " must be between 0 and 100.")
    if not 50 <= result["initial_flow_percent"] <= 150:
        raise ValueError("initial_flow_percent must be between 50 and 150.")
    for key, limit in (("path_cooling_s", 60), ("peel_gap_mm", 0.5), ("edge_coast_mm", 1), ("wipe_mm", 5),
                       ("connected_travel_mm", 1), ("support_acceleration_mm_s2", 2000)):
        if result[key] > limit:
            raise ValueError(key + " exceeds its supported limit.")
    return result

def scalar(value, key, tool_index=0):
    if isinstance(value, (list, tuple)):
        if len(value) == 1:
            value = value[0]
        elif 0 <= tool_index < len(value):
            value = value[tool_index]
        else:
            raise UnsupportedGCode(f"No {key} value for physical tool T{tool_index}.")
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            value = value[1:-1].strip()
        parts = [part.strip().strip('[]"') for part in re.split(r"[;,]", value)]
        if len(parts) > 1:
            if not 0 <= tool_index < len(parts):
                raise UnsupportedGCode(f"No {key} value for physical tool T{tool_index}.")
            value = parts[tool_index]
        else:
            value = parts[0]
        if value.endswith("%"):
            return ("percent", float(value[:-1]))
    try:
        value = float(value)
    except (ValueError, TypeError):
        raise UnsupportedGCode("Missing or invalid print setting: " + key)
    if not math.isfinite(value):
        raise UnsupportedGCode("Invalid print setting: " + key)
    return value

def printer_settings(lines, resolved=None, tool_index=0):
    raw = {}
    for line in lines:
        match = re.match(r"^;\s*(\w+)\s*=\s*(.*?)\s*$", line)
        if match and match[1] in CONFIG_KEYS:
            raw[match[1]] = match[2]
    sliced_filament_diameter = raw.get("filament_diameter")
    raw.update({k: v for k, v in (resolved or {}).items() if v is not None})
    result = {}
    for key in ("nozzle_diameter", "filament_diameter", "layer_height"):
        try:
            result[key] = scalar(raw.get(key), key, tool_index)
        except UnsupportedGCode as error:
            # Preset data can omit a slot that is present in the sliced file.
            # Resolve the same tool from that file; never pick another slot.
            if key != "filament_diameter" or sliced_filament_diameter is None or (resolved or {}).get(key) is None:
                raise
            try:
                result[key] = scalar(sliced_filament_diameter, key, tool_index)
            except UnsupportedGCode:
                raise error from None
        if not isinstance(result[key], float) or result[key] <= 0:
            raise UnsupportedGCode(key + " must be positive.")
    width = scalar(raw.get("outer_wall_line_width", raw.get("line_width", result["nozzle_diameter"])), "outer_wall_line_width", tool_index)
    if isinstance(width, tuple):
        width = result["layer_height"] * width[1] / 100
    if width == 0:
        width = result["nozzle_diameter"] * 1.125
    result["outer_wall_line_width"] = width
    flow = scalar(raw.get("filament_flow_ratio", 1), "filament_flow_ratio", tool_index)
    if not isinstance(flow, float) or flow <= 0:
        raise UnsupportedGCode("Invalid filament_flow_ratio.")
    result["filament_flow_ratio"] = flow
    try:
        cap = scalar(raw.get("filament_max_volumetric_speed", 0), "filament_max_volumetric_speed", tool_index)
    except UnsupportedGCode:
        cap = 0.0
    result["max_volumetric_speed"] = cap if isinstance(cap, float) and cap > 0 else 0.0
    volumetric = raw.get("use_volumetric_e", False)
    if str(volumetric).strip().lower() not in ("0", "false", "none", ""):
        raise UnsupportedGCode("Volumetric extrusion is not supported.")
    return result

@dataclass
class State:
    x: float | None = None
    y: float | None = None
    z: float | None = None
    e: float = 0.0
    feed: float = 1800.0
    relative_e: bool = False
    absolute_xyz: bool = True
    retracted: float = 0.0
    firmware_retracted: bool = False
    tool: int = 0
    modal: tuple = ()
    default_fan: int = 0

@dataclass
class Move:
    index: int
    before: State
    after: State
    delta_e: float
    command: str
    words: dict = field(default_factory=dict)

@dataclass
class Feature:
    layer: int
    role: str
    start: int
    end: int = 0
    moves: list = field(default_factory=list)

VELOCITY_LIMIT_PARAMETERS = {"ACCEL", "VELOCITY", "SQUARE_CORNER_VELOCITY", "MINIMUM_CRUISE_RATIO"}


def velocity_limit_words(body):
    """Read only understood numeric Klipper limits; unknown macros stay protected."""
    words = {}
    for token in body.split()[1:]:
        match = re.fullmatch(r"([A-Z_]+)=([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:E[+-]?\d+)?)", token)
        if not match or match[1] not in VELOCITY_LIMIT_PARAMETERS or match[1] in words:
            return None
        key, value = match[1], float(match[2])
        if not math.isfinite(value) or value < 0:
            return None
        if key in ("ACCEL", "VELOCITY") and value == 0:
            return None
        if key == "MINIMUM_CRUISE_RATIO" and value >= 1:
            return None
        words[key] = value
    return words


def update_motion_modal(modal, cmd, words):
    """Store partial Klipper updates independently; M204 and ACCEL share one state."""
    if cmd == "M204" and words:
        modal["acceleration"] = "M204 " + " ".join(f"{k}{v:g}" for k, v in sorted(words.items())) + "\n"
    elif cmd == "SET_VELOCITY_LIMIT":
        for key, value in words.items():
            slot = "acceleration" if key == "ACCEL" else "klipper:" + key
            modal[slot] = f"SET_VELOCITY_LIMIT {key}={value:.15g}\n"


def command(line):
    body = line.split(";", 1)[0].strip().upper()
    if not body:
        return "", {}
    if body.split()[0] == "SET_VELOCITY_LIMIT":
        return "SET_VELOCITY_LIMIT", velocity_limit_words(body) or {}
    # Orca may emit compact commands such as G1E-.6 or G1Z6.1F36000.
    match = re.match(r"^([GMT]\d+(?:\.\d+)?|T\d+)(?=\s|[A-Z]|$)", body)
    if not match:
        return body.split()[0], {}
    return {"G00":"G0","G01":"G1","G02":"G2","G03":"G3"}.get(match[1], match[1]), {k: float(v) for k, v in WORD.findall(body[match.end():])}


def rrf_temperature_commands(line, cmd):
    """Recognize RRF temperature commands and tool queries, without coordinate offsets.

    Heater lists must be preserved verbatim: G10 S200:210 controls two heaters,
    whereas the general G-code word parser only represents scalar parameters.
    """
    if cmd not in ("G10", "M568"):
        return None
    body = line.split(";", 1)[0].strip().upper()
    tail = body[len(cmd):].strip()
    matches = list(re.finditer(r"([PRSA])\s*(" + NUMBER + r"(?::" + NUMBER + r")*)", tail))
    if not matches or re.sub(r"([PRSA])\s*(" + NUMBER + r"(?::" + NUMBER + r")*)", "", tail).strip():
        return None
    params = {match[1]: match[2] for match in matches}
    if len(params) != len(matches) or "P" not in params:
        return None
    if cmd == "G10" and "A" in params:
        return None
    try:
        tool = float(params["P"])
        if not tool.is_integer() or tool < 0:
            return None
        for key, value in params.items():
            if not all(math.isfinite(float(part)) for part in value.split(":")):
                return None
            if key == "A" and value not in ("0", "1", "2"):
                return None
    except ValueError:
        return None
    tool = int(tool)
    result = {}
    for parameter, slot in (("S", "temperature"), ("R", "standby_temperature")):
        if parameter in params:
            result[f"{slot}:{tool}"] = f"G10 P{tool} {parameter}{params[parameter]}\n"
    if "A" in params:
        result[f"heater_mode:{tool}"] = f"M568 P{tool} A{params['A']}\n"
    return result


VIRTUAL_TOOLS = {255, 1000, 1100}


def parse(lines, cancelled=lambda: False):
    state = State()
    features = []
    feature = None
    layer = -1
    # Bambu inserts T1000/T1100/T255 as virtual markers; T0 in that stream is not
    # a physical multi-tool change. Ordinary Orca T0/T1 commands are physical.
    tool_commands = {command(line)[0] for line in lines if line.lstrip().startswith(("T", "t"))}
    has_bambu_virtual_markers = any(f"T{tool}" in tool_commands for tool in VIRTUAL_TOOLS)
    # Bambu's unqualified M106/M107 controls P1, not an independent P0 fan.
    state.default_fan = 1 if has_bambu_virtual_markers else 0
    has_nonzero_physical_tool = any(cmd[1:].isdigit() and int(cmd[1:]) not in VIRTUAL_TOOLS and int(cmd[1:]) != 0
                                    for cmd in tool_commands)
    for i, line in enumerate(lines):
        if i % 2048 == 0 and cancelled():
            raise Cancelled("Cancelled.")
        if re.match(r"^;\s*(?:LAYER_CHANGE|CHANGE_LAYER)\s*$", line):
            if feature:
                feature.end = i
                features.append(feature)
                feature = None
            layer += 1
        role = re.match(r"^;\s*(?:TYPE|FEATURE)\s*:\s*(.*?)\s*$", line)
        if role:
            if feature:
                feature.end = i
                features.append(feature)
            feature = Feature(layer, role[1].lower(), i)
        cmd, words = command(line)
        if cmd == "G20":
            raise UnsupportedGCode("G20/inch units are not supported.")
        if cmd in ("G90", "G91"):
            state.absolute_xyz = cmd == "G90"
        elif cmd in ("M82", "M83"):
            state.relative_e = cmd == "M83"
        elif cmd == "G92":
            for key in ("X", "Y", "Z", "E"):
                if key in words:
                    setattr(state, key.lower(), words[key])
        elif cmd in ("G0", "G00", "G1", "G01", "G2", "G3"):
            before = replace(state)
            if feature and layer >= 0 and "E" in words and not state.relative_e:
                raise UnsupportedGCode("Enable relative extrusion (M83).")
            for key in ("X", "Y", "Z"):
                if key in words:
                    previous = getattr(state, key.lower())
                    setattr(state, key.lower(), words[key] if state.absolute_xyz else (previous or 0) + words[key])
            if "F" in words:
                state.feed = words["F"]
            delta = 0.0
            if "E" in words:
                delta = words["E"] if state.relative_e else words["E"] - state.e
                state.e = state.e + words["E"] if state.relative_e else words["E"]
                if delta < 0:
                    state.retracted -= delta
                elif delta > 0:
                    # Positive E repays a previous retraction even during XY motion.
                    # Rounded wipe segments can differ from their matching prime by
                    # fractions of a micron of filament; do not accumulate that noise.
                    state.retracted = max(0, state.retracted - delta)
                    if state.retracted < 0.0005:
                        state.retracted = 0.0
            if feature:
                feature.moves.append(Move(i, before, replace(state), delta, cmd, words))
        elif cmd in ("G10", "G11", "M568"):
            temperature = rrf_temperature_commands(line, cmd)
            if temperature is not None:
                state.modal = tuple(sorted({**dict(state.modal), **temperature}.items()))
                continue
            if line.split(";", 1)[0].strip().upper() != cmd or cmd == "M568":
                body = line.split(";", 1)[0].strip()
                raise UnsupportedGCode(f"Unsupported {cmd} at G-code line {i + 1}: {body}. "
                                       "Supported: firmware retract/unretract, RRF tool queries and temperature-only commands. "
                                       "Share this command when reporting the error.")
            # Orca emits parameterless G10/G11 for firmware retract. Track the
            # state independently from E-based retracts because only G11 clears it.
            state.firmware_retracted = cmd == "G10"
        elif cmd in ("G60", "G61", "G90.1", "G18", "G19", "G68", "G69"):
            raise UnsupportedGCode("Unsupported state command: " + cmd)
        elif cmd.startswith("T") and cmd[1:].isdigit():
            tool = int(cmd[1:])
            if tool in VIRTUAL_TOOLS or (has_bambu_virtual_markers and not has_nonzero_physical_tool and tool == 0):
                continue
            state.tool = tool
        elif cmd in ("M204", "SET_VELOCITY_LIMIT", "M104", "M109", "M106", "M107"):
            # Immutable snapshots let relocated blocks restore the fan, active
            # tool's temperature and acceleration expected at each location.
            modal = dict(state.modal)
            update_motion_modal(modal, cmd, words)
            if cmd in ("M104", "M109"):
                tool = int(words.get("T", state.tool))
                value = words.get("S", words.get("R") if cmd == "M109" else None)
                if value is not None:
                    modal[f"temperature:{tool}"] = f"M104 T{tool} S{value:g}\n"
            elif cmd in ("M106", "M107"):
                channel = int(words.get("P", state.default_fan))
                speed = words.get("S", 255) if cmd == "M106" else 0
                modal[f"fan:{channel}"] = f"M106 P{channel} S{speed:g}\n"
            state.modal = tuple(sorted(modal.items()))
        elif cmd == "M200" and words.get("D", 0) > 0:
            raise UnsupportedGCode("M200/volumetric extrusion is not supported.")
    if feature:
        feature.end = len(lines)
        features.append(feature)
    return features

def arc_polyline(move, tolerance=0.01):
    a, b, words = move.before, move.after, move.words
    clockwise = move.command == "G2"
    if "I" in words or "J" in words:
        cx, cy = a.x + words.get("I", 0), a.y + words.get("J", 0)
    elif "R" in words:
        radius = abs(words["R"])
        dx, dy = b.x - a.x, b.y - a.y
        chord = math.hypot(dx, dy)
        if chord < 1e-9 or chord > 2 * radius + 0.02:
            raise UnsupportedGCode("Invalid R arc.")
        height = math.sqrt(max(0, radius * radius - (chord / 2) ** 2))
        centers = [((a.x+b.x)/2 - sign*dy/chord*height,
                    (a.y+b.y)/2 + sign*dx/chord*height) for sign in (1,-1)]
        def size(center):
            x,y=center
            start=math.atan2(a.y-y,a.x-x)
            end=math.atan2(b.y-y,b.x-x)
            return ((start-end) if clockwise else (end-start)) % (2*math.pi)
        cx,cy = min(centers,key=size) if words["R"] >= 0 else max(centers,key=size)
    else:
        raise UnsupportedGCode("G2/G3 requires I/J or R.")
    radius = math.hypot(a.x-cx,a.y-cy)
    if radius < 1e-9 or abs(math.hypot(b.x-cx,b.y-cy)-radius) > max(0.03,radius*0.005):
        raise UnsupportedGCode("Inconsistent G2/G3 radius.")
    start=math.atan2(a.y-cy,a.x-cx)
    end=math.atan2(b.y-cy,b.x-cx)
    sweep = ((start-end) if clockwise else (end-start)) % (2*math.pi)
    if math.hypot(b.x-a.x,b.y-a.y) < 1e-6:
        sweep = 2*math.pi
    max_angle = 2*math.acos(max(-1,min(1,1-tolerance/radius)))
    count = max(2,math.ceil(sweep/max(max_angle,1e-8)))
    if count > 16384:
        raise UnsupportedGCode("G2/G3 arc is too large for geometry analysis.")
    direction = -1 if clockwise else 1
    points=[(a.x,a.y)]
    points.extend((cx+radius*math.cos(start+direction*sweep*i/count),
                   cy+radius*math.sin(start+direction*sweep*i/count)) for i in range(1,count))
    points.append((b.x,b.y))
    return LineString(points)

def segment(move):
    a, b = move.before, move.after
    if move.delta_e <= 1e-9 or None in (a.x, a.y, b.x, b.y):
        return None
    if not a.absolute_xyz or not a.relative_e:
        raise UnsupportedGCode(f"Requires G90 and relative extrusion (M83); at G-code line {move.index + 1} G90 is {'on' if a.absolute_xyz else 'off'} and M83 is {'on' if a.relative_e else 'off'}.")
    if move.command in ("G2", "G3"):
        return arc_polyline(move)
    if math.hypot(b.x - a.x, b.y - a.y) < 1e-8:
        return None
    return LineString([(a.x, a.y), (b.x, b.y)])

def layer_shape(features, width):
    # Merge walls across feature boundaries: Orca splits overhang wall from outer wall.
    segments = []
    for feature in features:
        if feature.role not in ("outer wall", "external perimeter", "overhang wall", "overhang perimeter"):
            continue
        for move in feature.moves:
            ls = segment(move)
            if ls is not None:
                segments.append(ls)
    if not segments:
        return GeometryCollection()
    network = unary_union(segments)
    merged = network if network.geom_type == "LineString" else linemerge(network)
    parts = [merged] if merged.geom_type == "LineString" else list(merged.geoms)
    shape = GeometryCollection()
    ring_count = 0
    for line in parts:
        coords = list(line.coords)
        if len(coords) > 3 and math.dist(coords[0], coords[-1]) <= width:
            ring = Polygon(coords).buffer(0)
            shape = shape.symmetric_difference(ring)
            ring_count += 1
    # Scarf seams retrace a contour with overlapping tails. Exact line merging
    # then sees open/branched paths. A thin stroke closes only sub-nozzle gaps;
    # its holes identify complete contours without inventing long closing chords.
    radius = min(width * 0.1, 0.03)
    stroke = network.buffer(radius)
    loops = [part for part in polygons(stroke) if any(Polygon(r).area > width*width for r in part.interiors)]
    if loops and len(loops) != ring_count:
        shape = GeometryCollection()
        for part in loops:
            footprint = Polygon(part.exterior).buffer(-radius)
            shape = shape.symmetric_difference(footprint)
    return shape

TOPOLOGY_ERRORS = (GEOSException, TopologicalError)
TOPOLOGY_REASON = "Bridge geometry could not be calculated; kept Orca's original paths"


def is_topology_error(error):
    # GEOS can also fail to find a usable precision scale for an overlay.
    # Keep that region unchanged, like a topology failure. Other GEOS errors
    # still propagate so unexpected failures remain visible.
    return (isinstance(error, TopologicalError) or "TopologyException" in str(error)
            or "Scale factor must be non-zero" in str(error))


def record_kept_region(report, layer, reason):
    report["skipped_features"] += 1
    report["skip_reasons"][reason] = report["skip_reasons"].get(reason, 0) + 1
    report["region_results"].append({"layer": layer + 1, "status": "kept", "reason": reason})


def polygons(geom):
    if geom.geom_type == "Polygon":
        return [geom]
    if hasattr(geom, "geoms"):
        return [p for g in geom.geoms for p in polygons(g)]
    return []

def polygonal_area(geometry):
    """Keep the area in an overlay result and discard isolated lines and points."""
    if geometry.geom_type in ("Polygon", "MultiPolygon"):
        return geometry
    parts = polygons(geometry)
    if not parts:
        return Polygon()
    return parts[0] if len(parts) == 1 else unary_union(parts)


def parameters(config, printer, cancelled):
    return {
        "ArcWidth": printer["nozzle_diameter"] * config["arc_spacing_nozzle_ratio"],
        "ArcCenterOffset": config["arc_center_offset_mm"],
        "PointsPerCircle": int(config["points_per_circle"]),
        "CornerImportanceMultiplier": 0.2,
        "UseLeastAmountOfCenterPoints": False,
        "_rng": random.Random(0),
        "_cancelled": cancelled,
    }

@lru_cache(maxsize=65)
def unit_circle_vertices(n):
    angles = np.linspace(0, 2 * np.pi - 2 * np.pi / n, n)
    return np.column_stack((np.sin(angles), np.cos(angles)))


def create_circle(p, radius, n):
    return Polygon(unit_circle_vertices(n) * radius + shapely.get_coordinates(p)[0])


def get_farthest_point(arc, base_poly, remaining_empty_space):
    if arc.geom_type == "Polygon":
        coords = np.asarray(arc.exterior.coords)
    else:
        coords = np.linspace(arc.coords[0], arc.coords[1])
    # Only material within the offset distance can reach these vertices.
    # Crop well outside that distance so the artificial cut edges cannot
    # affect containment, even around the tips of narrow islands.
    x0, y0, x1, y1 = arc.bounds
    neighborhood = shapely.box(x0 - 1, y0 - 1, x1 + 1, y1 + 1)
    try:
        local = remaining_empty_space.intersection(neighborhood)
    except TOPOLOGY_ERRORS as error:
        if not is_topology_error(error):
            raise
        local = remaining_empty_space
    remaining = local.buffer(0.01)
    inside = shapely.contains_xy(remaining, coords[:, 0], coords[:, 1])
    if not inside.any():
        return None, None, None
    points = shapely.points(coords[inside])
    distances = shapely.distance(points, base_poly.boundary)
    index = distances.argmax()  # First vertex wins equal distances.
    point = points[index]
    return point, distances[index], nearest_points(base_poly, point)[0]


def anchor_arc_paths(paths, support, arc_width, wall_width, cancelled=lambda: False):
    """Order extrusion paths so every new arc starts on printed material."""
    if support.is_empty:
        return None
    paths = [path for path in paths if not path.is_empty and path.length > 1e-5]
    if not paths:
        return None
    endpoints = shapely.points([pt for path in paths for pt in (path.coords[0], path.coords[-1])])
    tree = shapely.STRtree(endpoints)
    gaps = shapely.distance(endpoints, support.buffer(wall_width * 0.5))
    active = np.ones(len(endpoints), dtype=bool)
    ordered = []
    reach = arc_width * 0.5 + max(0.01, arc_width * 0.05)
    while len(ordered) < len(paths):
        if cancelled():
            raise Cancelled("Cancelled.")
        endpoint = gaps.argmin()  # Original path order, start before end on ties.
        if gaps[endpoint] > reach:
            return None
        index, reverse = divmod(int(endpoint), 2)
        path = paths[index]
        if reverse:
            path = LineString(list(path.coords)[::-1])
        ordered.append(path)
        pair = slice(index * 2, index * 2 + 2)
        active[pair] = False
        gaps[pair] = np.inf
        # Distance to a union is the minimum distance to its members. Only
        # update endpoints within anchoring reach of the newly printed bead.
        bead = path.buffer(arc_width * 0.5)
        x0, y0, x1, y1 = bead.bounds
        nearby = tree.query(shapely.box(x0 - reach, y0 - reach, x1 + reach, y1 + reach))
        nearby = nearby[active[nearby] & (gaps[nearby] > 0)]
        gaps[nearby] = np.minimum(gaps[nearby], shapely.distance(endpoints[nearby], bead))
    return ordered

def bridge_region(segments, current, wall_width, arc_width, wall_overlap, protect_outer=True):
    """Allow inner-wall anchoring without entering exposed perimeter beads."""
    strokes = [line.buffer(wall_width * 0.6)
               for line in segments if line is not None and not line.is_empty]
    if not strokes:
        return GeometryCollection()
    region = unary_union(strokes).buffer(wall_overlap)
    # current follows outer-wall centre lines, including hole contours. Reserve
    # the outer bead AND half the deposited Arc bead, irrespective of overlap.
    # Large overlaps may reach multiple inner walls, never the exposed wall.
    clearance = (wall_width + arc_width) * 0.5 + 0.01
    wall_limit = current.buffer(-clearance)
    if not protect_outer:  # Retain the separate Wave anchoring behaviour.
        clearance = max(0.0, (wall_width + arc_width) * 0.5 - wall_overlap)
        wall_limit = current.buffer(wall_width * 0.5) if wall_overlap >= (wall_width + arc_width) * 0.5 else current.buffer(-clearance)
    return region.intersection(wall_limit)

def fill_polygon(poly, support, cfg, printer, cancelled):
    if cfg["arc_anchor_rings"]:
        ring_fill = fill_from_rim(poly, support, cfg, printer, cancelled)
        if ring_fill is not None:
            return ring_fill
    fill = fill_from_seeds(poly, support, cfg, printer, cancelled)
    if fill is not None or not poly.interiors:
        return fill
    # Bridge strokes can stop just outside a central column's wall centreline.
    # Only widen the search for seeds. Validate all paths against real support.
    wall_radius = printer["outer_wall_line_width"] / 2
    for ring in poly.interiors:
        hole = Polygon(ring)
        if hole.intersects(support) and ring.distance(support) < wall_radius:
            return fill_from_seeds(poly, support, cfg, printer, cancelled,
                                   seed_support=support.buffer(wall_radius))
    return None


def anchor_filament_per_mm(printer):
    height = printer["layer_height"]
    width = printer["outer_wall_line_width"]
    # Cross section of a supported wall bead with rounded sides.
    area = height * (width - height * (1 - math.pi / 4))
    return area * printer["filament_flow_ratio"] / (math.pi * (printer["filament_diameter"] / 2) ** 2)


def fill_from_rim(poly, support, cfg, printer, cancelled):
    """Lay the requested number of inward anchor passes around one opening."""
    count = cfg["arc_anchor_rings"]
    if not count:
        return None
    diameter = printer["nozzle_diameter"]
    rim_tolerance = diameter / 2
    near_roof = poly.buffer(rim_tolerance)
    holes = [Polygon(ring) for part in polygons(support) for ring in part.interiors
             if near_roof.covers(ring)]
    if len(holes) != 1:
        return None
    opening = holes[0]
    if not support.union(opening).covers(poly):
        return None
    # Start on the rim, then step inward by half a nozzle per ring.
    for offset in (diameter / 2, diameter / 4, 0):
        outer = opening.buffer(offset).intersection(poly)
        if outer.geom_type != "Polygon" or outer.is_empty or outer.interiors:
            continue
        if not support.buffer(printer["outer_wall_line_width"] / 2).covers(outer.exterior):
            continue
        break
    else:
        return None
    ring_paths = []
    core = outer
    while len(ring_paths) < count:
        if cancelled():
            raise Cancelled("Cancelled.")
        inset = core.buffer(-diameter / 2)
        if inset.is_empty:
            if core.exterior.buffer(diameter / 2).covers(core):
                ring_paths.append(core.exterior)
                core = inset
            break
        if inset.geom_type != "Polygon" or inset.interiors:
            break
        ring_paths.append(core.exterior)
        core = inset
    if not ring_paths:
        return None
    # Seed the regular fill on the innermost deposited bead.
    laid = ring_paths[-1].buffer(diameter / 2)
    seed_area = laid.buffer(diameter * .05)
    if core.is_empty or laid.covers(core):
        paths = []
    else:
        fill = fill_from_seeds(core, seed_area, cfg, printer, cancelled)
        if fill is None:
            return None
        paths, _ = fill
        if not paths or Point(paths[0].coords[0]).distance(laid) > diameter * .5:
            return None
    deposited = unary_union([path.buffer(diameter / 2) for path in ring_paths + paths])
    coverage = 100 * poly.intersection(deposited.union(support)).area / poly.area
    if coverage < cfg["minimum_coverage_percent"]:
        return None
    return ring_paths + paths, min(100., coverage)


def fill_from_seeds(poly, support, cfg, printer, cancelled, seed_support=None):
    params = parameters(cfg, printer, cancelled)
    seed_support = support if seed_support is None else seed_support
    overlap = polygonal_area(seed_support.intersection(poly))
    if overlap.is_empty or overlap.area < 1e-5:
        return None
    overlap_boundary = overlap.boundary
    startline = overlap_boundary.intersection(poly.boundary.buffer(0.01))
    ls_parts = _parts(startline, "LineString")
    if not ls_parts:
        startline = overlap_boundary
        ls_parts = _parts(startline, "LineString")
    boundary = poly.boundary.difference(overlap_boundary.buffer(0.01))
    candidates = [getStartPtOnLS(startline, params)]
    candidates.extend(ls.interpolate(f, normalized=True) for ls in ls_parts for f in (0.25, 0.5, 0.75))
    if cfg["adaptive_paths"]:
        candidates.sort(key=lambda pt: (-support.intersection(pt.buffer(printer["nozzle_diameter"] * 3)).area, pt.x, pt.y))
    initial = []
    tried = set()
    for pt in candidates:
        if cancelled():
            raise Cancelled("Cancelled.")
        tried.add((pt.x, pt.y))
        initial = generateMultipleConcentricArcs(pt, printer["nozzle_diameter"], cfg["max_radius_mm"], boundary, poly, params)
        if len(initial) >= 2:
            generated = complete_arc_fill(initial, poly, support, cfg, printer, params, cancelled)
            if generated is not None:
                return generated
            break

    # The usual seed missed coverage or anchoring. A central rib can offer
    # a better interface even when part of the support reaches the rim.
    candidates.extend(ls.interpolate(f, normalized=True)
                      for ls in _parts(overlap_boundary, "LineString")
                      for f in (0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875))
    best = initial if len(initial) >= 2 else []
    best_area = sum(arc.poly.area for arc in best)
    for pt in candidates:
        if cancelled():
            raise Cancelled("Cancelled.")
        coords = (pt.x, pt.y)
        if coords in tried:
            continue
        tried.add(coords)
        trial = generateMultipleConcentricArcs(pt, printer["nozzle_diameter"], cfg["max_radius_mm"], boundary, poly, params)
        area = sum(arc.poly.area for arc in trial)
        if len(trial) >= 2 and area > best_area:
            best, best_area = trial, area
    if not best or best is initial:
        return None
    return complete_arc_fill(best, poly, support, cfg, printer, params, cancelled)


def complete_arc_fill(initial, poly, support, cfg, printer, params, cancelled):
    remaining = poly
    boundary = poly.boundary
    lines = getArcBoundarys(initial)
    frontier = [initial[-1]]
    for arc in initial:
        remaining = remaining.difference(arc.poly.buffer(0.01))
    index = 0
    iterations = 0
    while index < len(frontier):
        if cancelled():
            raise Cancelled("Cancelled.")
        if iterations >= cfg["max_centers"]:
            break
        cur = frontier[index]
        choices = []
        for piece in polygons(cur.poly):
            pt, dist, _ = get_farthest_point(piece, poly, remaining)
            if pt is not None:
                choices.append((dist, pt))
        if not choices:
            index += 1
            continue
        dist, pt = max(choices, key=lambda v: v[0])
        if dist < cfg["max_edge_gap_mm"]:
            index += 1
            continue
        start = move_toward_point(pt, cur.center, cfg["arc_center_offset_mm"])
        arcs = generateMultipleConcentricArcs(start, cfg["arc_center_offset_mm"] + params["ArcWidth"] / 1.5,
                                              cfg["max_radius_mm"], boundary, remaining, params)
        iterations += 1
        if not arcs:
            index += 1
            continue
        lines.extend(getArcBoundarys(arcs))
        before = remaining.area
        for arc in arcs:
            remaining = remaining.difference(arc.poly.buffer(0.01))
        if before - remaining.area <= 1e-7:
            index += 1
        else:
            frontier.append(arcs[-1])
    coverage = 100 * (1 - remaining.area / poly.area)
    if coverage + 1e-6 < cfg["minimum_coverage_percent"]:
        return None
    arc_width = params["ArcWidth"]
    anchored = anchor_arc_paths(lines, support, arc_width, printer["outer_wall_line_width"], cancelled)
    if anchored is None:
        return None
    return adaptive_order(anchored, support, printer["nozzle_diameter"], cancelled) if cfg["adaptive_paths"] else anchored, coverage

def _parts(geom, kind):
    return [g for g in shapely.get_parts(geom) if g.geom_type == kind and not g.is_empty]

def _lines(geom):
    """Coordinate lists of every LineString in a geometry (clipper intersection_pl)."""
    return [list(g.coords) for g in _parts(geom, "LineString") if len(g.coords) >= 2]

def _simplify(line, tolerance):
    return list(LineString(line).simplify(tolerance, preserve_topology=False).coords)

def _path_length(line):
    return sum(math.dist(a, b) for a, b in zip(line, line[1:]))

def reconnect_polylines(polylines, limit):
    """Greedily chain polylines whose end points are closer than limit (WaveOverhangs detail::reconnect_polylines)."""
    chains = [list(p) for p in polylines]
    alive = [bool(p) for p in chains]
    close = lambda p, q: math.dist(p, q) ** 2 < limit * limit
    changed = True
    while changed:
        changed = False
        for i in range(len(chains)):
            if not alive[i]:
                continue
            for j in range(i + 1, len(chains)):
                if not alive[j]:
                    continue
                base, nxt = chains[i], chains[j]
                if close(base[-1], nxt[0]):
                    base.extend(nxt)
                elif close(base[-1], nxt[-1]):
                    base.extend(reversed(nxt))
                elif close(base[0], nxt[-1]):
                    chains[i] = nxt + base
                elif close(base[0], nxt[0]):
                    chains[i] = base[::-1] + nxt
                else:
                    continue
                alive[j] = False
                changed = True
    return [c for c, ok in zip(chains, alive) if ok]

def detect_overhang_corners(geom, angle_rad):
    """Convex vertices whose interior angle is below the threshold."""
    corners = []
    for poly in polygons(geom):
        poly = shapely.geometry.polygon.orient(poly, 1.0)
        rings = [(list(poly.exterior.coords)[:-1], True)] + [(list(r.coords)[:-1], False) for r in poly.interiors]
        for pts, ccw in rings:
            n = len(pts)
            if n < 3:
                continue
            for i in range(n):
                a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
                v1, v2 = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
                if v1[0] ** 2 + v1[1] ** 2 < 1e-12 or v2[0] ** 2 + v2[1] ** 2 < 1e-12:
                    continue
                turn = math.atan2(v1[0] * v2[1] - v1[1] * v2[0], v1[0] * v2[0] + v1[1] * v2[1])
                if (turn > 0 if ccw else turn < 0) and math.pi - abs(turn) < angle_rad:
                    corners.append(b)
    return corners

def corner_influence(corners, radius):
    """Union of 16-sided disks around each corner: the reinforcement zone mask."""
    if not corners or radius <= 0:
        return GeometryCollection()
    disks = [Polygon([(x + math.cos(2 * math.pi * k / 16) * radius, y + math.sin(2 * math.pi * k / 16) * radius)
                      for k in range(16)]) for x, y in corners]
    return unary_union(disks)

def _boundary_points(poly):
    return list(poly.exterior.coords)[:-1] + [p for r in poly.interiors for p in list(r.coords)[:-1]]

def _closest_boundary_pair(a, b, container):
    best = None
    for src_poly, other, src_is_a in ((a, b, True), (b, a, False)):
        for src in _boundary_points(src_poly):
            projected = nearest_points(other.boundary, Point(src))[0]
            dist = math.dist(src, (projected.x, projected.y))
            if best is not None and dist >= best[0]:
                continue
            mid = Point((src[0] + projected.x) / 2, (src[1] + projected.y) / 2)
            if not container.covers(mid):
                continue
            pair = (src, (projected.x, projected.y)) if src_is_a else ((projected.x, projected.y), src)
            best = (dist, pair[0], pair[1])
    return best

def _slit(a, b, extension, half_width):
    length = math.dist(a, b)
    if length <= 0:
        return None
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = -dy * half_width, dx * half_width
    s = (a[0] - dx * extension, a[1] - dy * extension)
    e = (b[0] + dx * extension, b[1] + dy * extension)
    return Polygon([(s[0] + nx, s[1] + ny), (e[0] + nx, e[1] + ny), (e[0] - nx, e[1] - ny), (s[0] - nx, s[1] - ny)])

def _hole_count(geom):
    return sum(len(p.interiors) for p in polygons(geom))

def _effective_slit(cover, a, b, extension, spacing):
    """A slit about one line spacing wide that really splits the cover (or opens a hole)."""
    half = spacing / 2 + 1e-6
    for _ in range(6):
        slit = _slit(a, b, extension, half)
        if slit is not None and slit.is_valid:
            split = cover.difference(slit)
            if len(polygons(split)) != 1 or _hole_count(split) != len(cover.interiors):
                return slit
        half = max(half + 1e-6, half * 2)
    return None

def narrow_split_slits(cover, spacing, minimum_width):
    """Slits that cut the wave cover where a neck is narrower than minimum_width."""
    if minimum_width <= 0:
        return None
    max_gap = minimum_width
    thin = max(1e-6, spacing / 20)
    extension = max(thin, minimum_width)
    holes = len(cover.interiors)
    candidates = []
    def add(pair):
        if pair is None or pair[0] > max_gap:
            return
        slit = _effective_slit(cover, pair[1], pair[2], spacing + extension, spacing)
        if slit is not None:
            candidates.append((pair[0], ((pair[1][0] + pair[2][0]) / 2, (pair[1][1] + pair[2][1]) / 2), slit))
    for fraction in (0.25, 0.5, 0.75, 1.0):
        inset = cover.buffer(-max(1e-6, fraction * spacing), join_style="round")
        parts = polygons(inset)
        count_changed, hole_changed = len(parts) > 1, _hole_count(inset) != holes
        if not count_changed and not hole_changed:
            continue
        if count_changed:
            for i in range(len(parts)):
                for j in range(i + 1, len(parts)):
                    add(_closest_boundary_pair(parts[i], parts[j], cover))
        if hole_changed and cover.interiors:
            outer = Polygon(cover.exterior)
            for i, hole in enumerate(cover.interiors):
                hp = Polygon(hole)
                add(_closest_boundary_pair(outer, hp, cover))
                for other in list(cover.interiors)[i + 1:]:
                    add(_closest_boundary_pair(hp, Polygon(other), cover))
    kept, slits = [], []
    for dist, mid, slit in sorted(candidates, key=lambda c: c[0]):
        if any(math.dist(mid, m) <= spacing / 2 for m in kept):
            continue
        kept.append(mid)
        slits.append(slit)
    return unary_union(slits) if slits else None

def _point_at(line, distance):
    if distance <= 0 or len(line) == 1:
        return line[0]
    walked = 0.0
    for a, b in zip(line, line[1:]):
        seg = math.dist(a, b)
        if seg <= 0:
            continue
        if walked + seg >= distance:
            t = (distance - walked) / seg
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        walked += seg
    return line[-1]

def _foot(line, pt):
    """Segment index and clamped foot point of pt on a polyline."""
    best = None
    for i, (a, b) in enumerate(zip(line, line[1:])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        denom = dx * dx + dy * dy
        t = 0.0 if denom == 0 else max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / denom))
        foot = (a[0] + t * dx, a[1] + t * dy)
        d = math.dist(pt, foot)
        if best is None or d < best[0]:
            best = (d, i, foot, 0.0 < t < 1.0)
    return best

def _support_score(candidate, supports, reach, prefix):
    if not supports or len(candidate) < 2:
        return -1.0
    length = _path_length(candidate)
    if length <= 0:
        return -1.0
    sample = min(length, max(1e-6, prefix))
    best = -1.0
    for support in reversed(supports):
        if len(support) < 2:
            continue
        score = 0.0
        for dist, weight in ((0.0, 3.0), (0.5 * sample, 2.0), (sample, 1.0)):
            found = _foot(support, _point_at(candidate, dist))
            if found is None:
                continue
            normalized = max(0.0, 1.0 - found[0] / max(1e-6, reach))
            score += weight * (3.0 * normalized + (1.5 if found[3] else 0.2))
        best = max(best, score)
    return best

def wave_smart_order(fronts, reach, prefix):
    """Smart pattern: flip each front to start nearest the paths already laid down."""
    laid = []
    for front in fronts:
        if len(front) < 2:
            continue
        if _support_score(front[::-1], laid, reach, prefix) > _support_score(front, laid, reach, prefix):
            front = front[::-1]
        laid.append(front)
    return laid

def wave_zigzag(levels, connector_limit):
    """ZigZag pattern: chain fronts of successive levels into continuous paths."""
    used = [[False] * len(level) for level in levels]
    limit_sq = connector_limit * connector_limit
    region = []
    def append_or_start(front):
        if not region:
            region.append(list(front))
            return
        cur = region[-1]
        d_keep, d_flip = math.dist(cur[-1], front[0]) ** 2, math.dist(cur[-1], front[-1]) ** 2
        if min(d_keep, d_flip) > limit_sq:
            region.append(list(front))
            return
        if d_flip < d_keep:
            front = front[::-1]
        cur.extend(front[1:] if cur[-1] == front[0] else front)
    def follow(level, idx, rev):
        while True:
            used[level][idx] = True
            cur = levels[level][idx]
            if len(cur) < 2:
                return
            append_or_start(cur[::-1] if rev else cur)
            anchor, found = region[-1][-1], None
            for nl in range(level + 1, len(levels)):
                best_idx, best_d, best_rev = None, limit_sq, False
                for ci, cand in enumerate(levels[nl]):
                    if used[nl][ci] or len(cand) < 2:
                        continue
                    d = math.dist(anchor, cand[0]) ** 2
                    if d <= best_d:
                        best_d, best_idx, best_rev = d, ci, False
                    d = math.dist(anchor, cand[-1]) ** 2
                    if d <= best_d:
                        best_d, best_idx, best_rev = d, ci, True
                if best_idx is not None:
                    found = (nl, best_idx, best_rev)
                break
            if found is None:
                return
            level, idx, rev = found
    for li, level in enumerate(levels):
        for fi in range(len(level)):
            if not used[li][fi]:
                follow(li, fi, False)
    return region

def _clean_fronts(next_region, trim, tolerance, reconnect, mask=None):
    fronts = polygonal_area(next_region).boundary.intersection(trim)
    if mask is not None:
        fronts = fronts.intersection(mask)
    lines = [_simplify(l, tolerance) for l in _lines(fronts)]
    return reconnect_polylines([l for l in lines if len(l) >= 2], reconnect)

def bridging_unsupported_distance(real_overhang, anchors):
    """Port of detect_bridging_direction's cost: length of overhang edge left floating for the best bridge direction."""
    area = polygonal_area(real_overhang.difference(anchors))
    if area.is_empty:
        return 0.0
    floating = area.boundary.difference(anchors.buffer(1e-3))
    edges = [(a, b) for line in _lines(floating) for a, b in zip(line, line[1:]) if math.dist(a, b) > 1e-9]
    if not edges:
        return 0.0
    normals = {}
    for (ax, ay), (bx, by) in edges:
        length = math.hypot(bx - ax, by - ay)
        nx, ny = -(by - ay) / length, (bx - ax) / length
        normals.setdefault(math.ceil(math.atan2(ny, nx) * 1000.0), (nx, ny))
    return min(sum(abs((bx - ax) * nx + (by - ay) * ny) for (ax, ay), (bx, by) in edges) for nx, ny in normals.values())

def should_generate_waves(region, real_overhang, anchors, inset_anchors, cover_area, spacing, instead_of_bridges):
    """Port of should_generate_waves_for_region: False means a plain bridge is good enough."""
    if real_overhang.is_empty:
        return False
    if instead_of_bridges or region.interiors:
        return True
    anchoring = cover_area.buffer(1.1 * spacing, join_style="round").intersection(inset_anchors)
    unbridgeable = real_overhang.difference(anchoring.convex_hull).area if not anchoring.is_empty else real_overhang.area
    return (unbridgeable >= 0.2 * real_overhang.area
            or bridging_unsupported_distance(real_overhang, anchors) >= real_overhang.length * 0.2)

def wave_generate(poly, support, cfg, printer, cancelled):
    """Port of WaveOverhangs::generate (Andersons / Klappe). Returns (paths as point lists, covered geometry) or None."""
    nozzle = printer["nozzle_diameter"]
    spacing = max(1e-6, cfg["wave_line_spacing_mm"] or nozzle * cfg["wave_spacing_nozzle_ratio"])
    width = nozzle
    base = spacing
    overlap = cfg["wave_perimeter_overlap_mm"]
    resolution = 0.0125
    anchors_size = min(3.0, base * 2)
    seed_expansion = max(1e-6, base / 10)
    connector = max(spacing, width) + overlap
    growth = cfg["wave_min_new_area_mm2"] if cfg["wave_min_new_area_mm2"] > 0 else 0.05 * spacing * spacing
    corner_spacing = cfg["wave_corner_spacing_mm"]
    taper = cfg["wave_corner_taper"] and 0 < corner_spacing < spacing and cfg["wave_corner_distance_mm"] > 0
    substeps = min(8, max(2, round(spacing / corner_spacing))) if taper else 1
    step = max(corner_spacing, spacing / substeps) if taper else spacing
    angle = math.radians(max(10.0, min(179.0, cfg["wave_corner_angle_deg"])))
    pattern = cfg["wave_pattern"]
    max_iter = int(cfg["wave_max_iterations"])

    lower = support
    overhangs = poly.difference(lower)
    if overhangs.is_empty:
        return None
    anchors = polygonal_area(poly.intersection(lower))
    inset_anchors = anchors.difference(overhangs.buffer(anchors_size + 0.1 * width, join_style="bevel"))
    inset_area = poly.difference(inset_anchors)
    out_paths, filled = [], []
    for overhang in polygons(unary_union(polygons(inset_area))):
        if cancelled():
            raise Cancelled("Cancelled.")
        if cfg["wave_min_length_mm"] > 0 and overhang.exterior.length < cfg["wave_min_length_mm"]:
            continue
        cover_area = overhang.buffer(overlap, join_style="round")
        influence = GeometryCollection()
        if taper:
            influence = corner_influence(detect_overhang_corners(overhang, angle), cfg["wave_corner_distance_mm"])
        if cover_area.intersection(overhangs).is_empty:
            continue
        if not should_generate_waves(overhang, cover_area.intersection(overhangs), anchors, inset_anchors,
                                     cover_area, base, cfg["wave_instead_of_bridges"]):
            continue
        region_paths = []
        for cover in polygons(unary_union(polygons(cover_area))):
            slits = narrow_split_slits(cover, spacing, cfg["wave_min_width_mm"])
            splits = polygons(cover.difference(slits)) if slits is not None else [cover]
            splits = polygons(unary_union(splits))
            anchor_reach = cover.buffer(1.1 * base, join_style="round")
            anchoring = polygonal_area(anchor_reach.intersection(inset_anchors))
            if anchoring.is_empty:
                anchoring = polygonal_area(anchor_reach.intersection(anchors))
            if anchoring.is_empty:
                anchoring = polygonal_area(anchor_reach.intersection(lower))
            if anchoring.is_empty:
                continue
            # wave_seeds: the anchoring outline (grown a little) clipped to the cover; fallback is the cover edge inside it.
            grown_anchor = anchoring.buffer(seed_expansion, join_style="round")
            base_seeds = grown_anchor.boundary.intersection(cover)
            if not _lines(base_seeds):
                base_seeds = cover.boundary.intersection(grown_anchor)
            if base_seeds.is_empty:
                continue
            for split in splits:
                seeds = base_seeds.intersection(split)
                if seeds.is_empty:
                    continue
                trim = split.buffer(-width / 2, join_style="round")
                if trim.is_empty:
                    trim = split.buffer(-0.1 * base, join_style="round")
                if trim.is_empty:
                    trim = split
                accumulated = polygonal_area(seeds.buffer(seed_expansion, cap_style="round").intersection(split))
                if accumulated.is_empty:
                    continue
                levels, area, iteration = [], accumulated.area, 0
                taper_active = taper and not influence.is_empty and not influence.intersection(split).is_empty
                while True:
                    if cancelled():
                        raise Cancelled("Cancelled.")
                    if max_iter > 0 and iteration >= max_iter:
                        break
                    iteration += 1
                    if taper_active:
                        for sub in range(1, substeps):
                            grown = accumulated.buffer(sub * step, join_style="round").intersection(split)
                            if grown.is_empty:
                                continue
                            fronts = _clean_fronts(grown, trim, min(0.05 * step, resolution), step, influence)
                            if fronts:
                                levels.append(fronts)
                    next_region = polygonal_area(accumulated.buffer(spacing, join_style="round").intersection(split))
                    if next_region.is_empty or next_region.area <= area + growth:
                        break
                    fronts = _clean_fronts(next_region, trim, min(0.05 * spacing, resolution), spacing)
                    if fronts:
                        levels.append(fronts)
                    accumulated, area = next_region, next_region.area
                if not levels:
                    continue
                if pattern == "zigzag":
                    paths = wave_zigzag(levels, connector)
                elif pattern == "smart":
                    paths = wave_smart_order([f for level in levels for f in level], max(width, connector), max(width, connector / 2))
                else:
                    paths = [f for level in levels for f in level]
                if paths:
                    region_paths.extend(paths)
                    filled.append(accumulated)
        out_paths.extend(region_paths)
    if not out_paths:
        return None
    return out_paths, unary_union(filled).buffer(base / 2).buffer(-base / 2)

def fill_polygon_wave(poly, support, cfg, printer, cancelled):
    """Wave overhang fill. Same return contract as fill_polygon: (ordered paths, coverage %) or None.

    Algorithm: Janis Andersons; Orca C++ port: Dennis Klappe's OrcaSlicer-WaveOverhangs (AGPL-3.0).
    Ported: narrow-neck slit splitting, anchor fallbacks, wavefront propagation with
    min-new-area / max-iterations / min-length, corner taper, reconnect, Smart / ZigZag /
    Monotonic patterns, wave_seeds (with the library's own boundary fallback) and the
    bridge-versus-wave heuristic (wave_instead_of_bridges).
    """
    printed = poly.intersection(support.buffer(printer["outer_wall_line_width"] * 0.05))
    result = wave_generate(poly, support, cfg, printer, cancelled)
    if result is None:
        return None
    paths, _ = result
    lines = [LineString(p).intersection(poly) for p in paths if len(p) >= 2 and _path_length(p) > 1e-5]
    lines = [part for line in lines for part in _parts(line, "LineString")]
    anchored = anchor_arc_paths(lines, support, printer["nozzle_diameter"], printer["outer_wall_line_width"], cancelled)
    if anchored is None:
        return None
    covered = unary_union([printed] + [line.buffer(printer["nozzle_diameter"] / 2) for line in anchored]).intersection(poly)
    coverage = 100 * covered.area / poly.area
    if coverage + 1e-6 < cfg["minimum_coverage_percent"]:
        return None
    return adaptive_order(anchored, support, printer["nozzle_diameter"], cancelled) if cfg["adaptive_paths"] else anchored, coverage


def fan_override(lines, index, percent, auxiliary=False):
    """Override exactly the fan channel used by the original G-code."""
    for text in reversed(lines[:index]):
        cmd, words = command(text)
        channel = int(words.get("P", 0))
        if cmd not in ("M106", "M107") or (channel != 2 if auxiliary else channel not in (0, 1)):
            continue
        prefix = f"M106 P{channel}" if "P" in words else "M106"
        old = words.get("S", 255) if cmd == "M106" else 0
        return [f"{prefix} S{round(percent * 2.55)}\n"], [f"{prefix} S{old:g}\n"]
    prefix = "M106 P2" if auxiliary else "M106"
    return [f"{prefix} S{round(percent * 2.55)}\n"], [prefix + " S0\n"]


def wave_wrappers(lines, index, arcs, cfg, state=None, printer=None):
    """G-code run before and after waves; never borrow another tool's temperature."""
    pre, post = [], []
    for auxiliary in (False, True):
        if cfg["wave_aux_fan_override" if auxiliary else "wave_fan_override"]:
            begin, end = fan_override(lines, index, cfg["wave_aux_fan_percent" if auxiliary else "wave_fan_percent"], auxiliary)
            pre.extend(begin)
            post.extend(end)
    if cfg["wave_temperature_c"] and state is not None:
        old = dict(state.modal).get(f"temperature:{state.tool}")
        # A startup heater-off command can precede heating inside an opaque
        # printer macro. Never use that stale zero as a restoration target.
        # Multi-heater RRF tools are left untouched by this scalar override.
        if old and command(old)[1].get("S", 0) > 0 and ":" not in old:
            prefix = f"G10 P{state.tool}" if command(old)[0] == "G10" else f"M104 T{state.tool}"
            pre.append(f"{prefix} S{cfg['wave_temperature_c']:g}\n")
            post.append(old)
    speed = cfg["wave_speed_mm_s"]
    if printer and printer.get("max_volumetric_speed"):
        speed = min(speed, printer["max_volumetric_speed"] /
                    (cfg["wave_flow_mm3_per_mm"] * printer["filament_flow_ratio"]))
    spent = sum(arc.length for arc in arcs) / speed
    if spent < cfg["wave_min_time_s"]:
        post.insert(0, f"G4 P{round((cfg['wave_min_time_s'] - spent) * 1000)}\n")
    return pre, post

# Commands that may sit inside a block the plugin edits. M204 is Orca's acceleration change; G17 selects the
# XY plane before Orca's spiral Z lift (a G3 with Z), which the replaced block does not need.
KEPT_COMMANDS = ("", "G0", "G1", "G2", "G3", "M73", "M204", "G17")
MOTION_LIMIT_COMMANDS = ("M204", "SET_VELOCITY_LIMIT")


def editable_command(line):
    cmd, words = command(line)
    # Do not whitelist arbitrary Klipper macros or silently discard unsupported parameters.
    return cmd in KEPT_COMMANDS or (cmd == "SET_VELOCITY_LIMIT" and bool(words))

WALL_ROLES = ("outer wall", "inner wall", "overhang wall")
SOLID_ROLES = ("solid infill", "internal solid infill", "bottom surface")

def fan_wrappers(lines, index, cfg):
    """Floor-layer fan overrides with the original fan channels restored."""
    pre, post = [], []
    for auxiliary in (False, True):
        if cfg["wave_floor_aux_fan_override" if auxiliary else "wave_floor_fan_override"]:
            begin, end = fan_override(lines, index, cfg["wave_floor_aux_fan_percent" if auxiliary else "wave_floor_fan_percent"], auxiliary)
            pre.extend(begin)
            post.extend(end)
    return pre, post


def retime_feature(feature, lines, speed_for):
    """Rewrite feed rates of extruding moves. speed_for(move) -> mm/s or None (unchanged). Returns lines or None."""
    if any(not editable_command(lines[i]) for i in range(feature.start, feature.end)):
        return None
    if len({m.before.tool for m in feature.moves}) > 1:
        return None
    by_index = {m.index: m for m in feature.moves}
    running = feature.moves[0].before.feed if feature.moves else None
    out, changed = [], False
    for i in range(feature.start, feature.end):
        move = by_index.get(i)
        if move is None:
            out.append(lines[i])
            continue
        speed = speed_for(move) if move.delta_e > 0 else None
        want = speed * 60 if speed else move.after.feed
        reference = move.words["F"] if "F" in move.words else running
        if abs(want - reference) < 1e-6:
            out.append(lines[i])
            running = want
            continue
        body, sep, comment = lines[i].partition(";")
        ending = body[len(body.rstrip("\r\n")):] if not sep else ""
        body = re.sub(r"\s[Ff]\s*" + NUMBER, "", body.rstrip("\r\n")).rstrip()
        text = f"{body} F{want:.1f}"
        out.append(text + (" ;" + comment.rstrip("\r\n") if sep else "") + (ending or "\n"))
        running, changed = want, True
    if feature.moves and running is not None and abs(running - feature.moves[-1].after.feed) > 1e-6:
        out.append(f"G1 F{feature.moves[-1].after.feed:.2f}\n")
        changed = True
    return out if changed else None

def is_retracted(state):
    return state.retracted > 1e-5 or state.firmware_retracted

def emit_arcs(arcs, before, after, cfg, printer, restore_state=None, pre=(), post=(), support=None):
    if is_retracted(before) or is_retracted(after):
        raise UnsupportedGCode(
            f"Bridge region starts or ends with unrecovered retraction "
            f"(start {before.retracted:.5f} mm, end {after.retracted:.5f} mm). "
            "The region will not be modified.")
    restore = restore_state or after
    if is_retracted(restore):
        raise UnsupportedGCode("Arc insertion point has an unrecovered retraction.")
    if any((cfg["adaptive_paths"], cfg["support_acceleration_mm_s2"], cfg["support_fan_override"],
            cfg["initial_path_count"], cfg["edge_coast_mm"], cfg["wipe_mm"], cfg["connected_travel_mm"],
            cfg["far_speed_percent"] != 100, cfg["path_cooling_s"])):
        return emit_refined_arcs(arcs, before, after, cfg, printer, restore, pre, post, support)
    wave = cfg["overhang_mode"] == "wave"
    if wave:
        e_per_mm = cfg["wave_flow_mm3_per_mm"] / (math.pi * (printer["filament_diameter"] / 2) ** 2) * printer["filament_flow_ratio"]
    else:
        e_per_mm = (printer["nozzle_diameter"] / printer["filament_diameter"]) ** 2 * cfg["flow_multiplier"] * printer["filament_flow_ratio"]
    travel = (cfg["wave_travel_speed_mm_s"] if wave else cfg["travel_speed_mm_s"]) * 60
    hop = cfg["z_hop_mm"]
    z = before.z
    retract = cfg["wave_end_retract_mm"] if wave and cfg["wave_end_retract_mm"] else cfg["retract_length_mm"]
    retract_feed = cfg["retract_speed_mm_s"] * 60
    out = [MARKER + "BEGIN\n", ";TYPE:Bridge\n", *pre]
    for i, arc in enumerate(arcs):
        coords = list(arc.coords)
        if len(coords) < 2:
            continue
        if wave:
            # Respect the filament's volumetric limit, as WaveOverhangs does (PR 115).
            speed = cfg["wave_speed_mm_s"]
            if printer.get("max_volumetric_speed"):
                speed = min(speed, printer["max_volumetric_speed"] / (cfg["wave_flow_mm3_per_mm"] * printer["filament_flow_ratio"]))
            speed *= 60
        else:
            speed = max(cfg["minimum_arc_speed_mm_s"], min(cfg["arc_speed_mm_s"], arc.length / cfg["minimum_arc_time_s"])) * 60
        path_e = e_per_mm
        if not wave and arc.geom_type == "LinearRing":
            out.append("; Rim anchor ring\n")
            speed = min(speed, 300.0)
            path_e = anchor_filament_per_mm(printer)
        if retract:
            out.append(f"G1 E{-retract:.5f} F{retract_feed:.1f}\n")
        x, y = coords[0]
        if hop:
            out.append(f"G1 Z{z + hop:.5f} F{travel:.1f}\n")
        out.append(f"G1 X{x:.5f} Y{y:.5f} F{travel:.1f}\n")
        if hop:
            out.append(f"G1 Z{z:.5f} F{travel:.1f}\n")
        if retract:
            out.append(f"G1 E{retract:.5f} F{retract_feed:.1f}\n")
        out.append(f"; Arc {i + 1}\nG1 F{speed:.2f}\n")
        last = coords[0]
        for pt in coords[1:]:
            distance = math.dist(last, pt)
            if distance > 1e-8:
                out.append(f"G1 X{pt[0]:.5f} Y{pt[1]:.5f} E{distance * path_e:.7f}\n")
            last = pt
    if retract:
        out.append(f"G1 E{-retract:.5f} F{retract_feed:.1f}\n")
    if hop:
        out.append(f"G1 Z{z + hop:.5f} F{travel:.1f}\n")
    out.append(f"G1 X{restore.x:.5f} Y{restore.y:.5f} F{travel:.1f}\n")
    if hop:
        out.append(f"G1 Z{z:.5f} F{travel:.1f}\n")
    if retract:
        out.append(f"G1 E{retract:.5f} F{retract_feed:.1f}\n")
    out.extend(post)
    out.append(f"G92 E{restore.e:.7f}\nG1 F{restore.feed:.2f}\n")
    out.append(MARKER + "END\n")
    return out

def hilbert_xy(index, bits):
    """Return integer Hilbert-grid coordinates for a curve index."""
    x = y = 0
    scale = 1
    while scale < (1 << bits):
        rx = 1 & (index // 2)
        ry = 1 & (index ^ rx)
        if ry == 0:
            if rx == 1:
                x, y = scale - 1 - x, scale - 1 - y
            x, y = y, x
        x += scale * rx
        y += scale * ry
        index //= 4
        scale *= 2
    return x, y

def hilbert_paths(poly, spacing, cancelled=lambda: False):
    """Build Hilbert extrusion strokes inside one polygon, splitting at its boundary."""
    min_x, min_y, max_x, max_y = poly.bounds
    side = max(max_x - min_x, max_y - min_y)
    if side <= 1e-6:
        return []
    intervals = max(1, math.ceil(side / max(spacing, 0.05)))
    size, bits = 1, 0
    while size < intervals + 1:
        size *= 2
        bits += 1
    if bits > 9:
        return []
    step = side / max(1, size - 1)
    paths, run, previous = [], [], None
    def flush():
        if len(run) >= 2:
            clipped = LineString(run).intersection(poly)
            if clipped.geom_type == "LineString" and clipped.length > 1e-5:
                paths.append((clipped, step))
            elif hasattr(clipped, "geoms"):
                paths.extend((g, step) for g in clipped.geoms if g.geom_type == "LineString" and g.length > 1e-5)
        run.clear()
    for index in range(size * size):
        if index % 4096 == 0 and cancelled():
            raise Cancelled("Cancelled.")
        gx, gy = hilbert_xy(index, bits)
        point = (min_x + gx * step, min_y + gy * step)
        if poly.covers(Point(point)):
            if previous is not None and index == previous[0] + 1:
                run.append(point)
            else:
                flush()
                run.append(point)
            previous = (index, point)
        else:
            flush()
            previous = None
    flush()
    return paths

def hilbert_feature_replacement(feature, lines, target, cfg, printer, cancelled, feed=None, density=100.0, pre=(), post=()):
    """Replace infill inside the Arc zone and retain original infill outside it."""
    if feature.role not in ("solid infill", "internal solid infill"):
        return None
    moves = feature.moves
    strokes = [(move, segment(move)) for move in moves]
    # A pure-E move (unretract/prime) has no geometry and is not an extrusion stroke.
    if any(move.delta_e > 1e-9 and line is None and ("X" in move.words or "Y" in move.words)
           for move, line in strokes):
        return None
    strokes = [(move, line) for move, line in strokes if line is not None]
    if not strokes or any(move.before.z != strokes[0][0].before.z or move.after.z != strokes[0][0].after.z for move, _ in strokes):
        return None
    if len({move.before.tool for move in moves}) != 1:
        return None
    first, last = strokes[0][0], strokes[-1][0]
    if any(not editable_command(lines[i]) for i in range(first.index, last.index + 1)):
        return None
    # Orca writes ;TYPE before the retract/travel/unretract that opens a feature, so
    # moves inside it are legitimately retracted. Only the replaced extrusion
    # span must be unretracted; its approach and departure remain unchanged.
    if any(is_retracted(move.before) or is_retracted(move.after) for move, _ in strokes):
        return None
    width = printer["outer_wall_line_width"]
    footprints = [line.buffer(width * 0.5) for _, line in strokes]
    footprint = unary_union(footprints)
    fill_zone = target.intersection(footprint)
    fill_polys = [poly for poly in polygons(fill_zone) if poly.area >= width * width * 2]
    if not fill_polys:
        return None
    hilbert = []
    for poly in fill_polys:
        hilbert.extend(hilbert_paths(poly, width * 100.0 / density, cancelled))
    if not hilbert:
        return None

    before, after = first.before, last.after
    filament_area = math.pi * (printer["filament_diameter"] / 2) ** 2
    travel = cfg["travel_speed_mm_s"] * 60
    hilbert_feed = feed * 60 if feed else max(60.0, first.after.feed)
    # Keep the original approach and departure, including Z hops, firmware
    # retracts and state commands outside the replaced extrusion span.
    out = list(lines[feature.start:first.index])
    out.extend(["; FEATURE: Internal solid infill (Hilbert)\n; Hilbert replacement in Arc zone\n", *pre])
    out.extend(lines[i] for i in range(first.index, last.index + 1)
               if command(lines[i])[0] in (*MOTION_LIMIT_COMMANDS, "G17"))
    retract, retract_feed = cfg["retract_length_mm"], cfg["retract_speed_mm_s"] * 60
    def jump(x, y):
        if retract:
            out.append(f"G1 E{-retract:.5f} F{retract_feed:.1f}\n")
        out.append(f"G0 X{x:.5f} Y{y:.5f} F{travel:.1f}\n")
        if retract:
            out.append(f"G1 E{retract:.5f} F{retract_feed:.1f}\n")
    # Preserve the sliced infill outside the replacement zone, clipping only
    # the material footprint that the Hilbert paths will cover.
    cut_zone = unary_union(fill_polys).buffer(0.01)
    for move, line in strokes:
        outside = line.difference(cut_zone)
        parts = [outside] if outside.geom_type == "LineString" else [g for g in getattr(outside, "geoms", ()) if g.geom_type == "LineString"]
        for part in parts:
            coords = list(part.coords)
            if len(coords) < 2 or part.length < width:  # slivers left by the cut are not worth a retract and travel
                continue
            jump(*coords[0])
            out.append(f"G1 F{max(60.0, move.before.feed):.1f}\n")
            e_per_mm = move.delta_e / line.length
            for a, b in zip(coords, coords[1:]):
                distance = math.dist(a, b)
                if distance > 1e-8:
                    out.append(f"G1 X{b[0]:.5f} Y{b[1]:.5f} E{distance * e_per_mm:.7f}\n")
    for path, path_spacing in hilbert:
        coords = list(path.coords)
        if len(coords) < 2:
            continue
        jump(*coords[0])
        out.append(f"G1 F{hilbert_feed:.1f}\n")
        e_per_mm = (path_spacing * density / 100.0 * printer["layer_height"] / filament_area) * printer["filament_flow_ratio"]
        for a, b in zip(coords, coords[1:]):
            distance = math.dist(a, b)
            if distance > 1e-8:
                out.append(f"G1 X{b[0]:.5f} Y{b[1]:.5f} E{distance * e_per_mm:.7f}\n")
    jump(after.x, after.y)
    out.extend(post)
    out.extend(lines[i] for i in range(first.index, last.index + 1) if command(lines[i])[0] == "M73")
    out.append(f"G92 E{after.e:.7f}\nG1 F{after.feed:.2f}\n")
    out.extend(lines[last.index + 1:feature.end])
    return out


def relocate_travel(target, cfg, current):
    """Restore the state needed by an unchanged block without extruding a path."""
    if is_retracted(target) or None in (target.x, target.y, target.z):
        raise UnsupportedGCode("Cannot safely relocate a retracted or unknown-position block.")
    retract = cfg["retract_length_mm"]
    feed = cfg["retract_speed_mm_s"] * 60
    current_modal = dict(current.modal)
    thermal_slots = ("temperature:", "standby_temperature:", "heater_mode:")
    # Replaying an unchanged startup S0 can turn off a nozzle that a printer
    # macro has since heated. Only emit thermal state that actually differs.
    out = [text for key, text in target.modal
           if not key.startswith(thermal_slots) or current_modal.get(key) != text]
    if retract:
        out.append(f"G1 E{-retract:.7f} F{feed:.2f}\n")
    out.append(f"G0 X{target.x:.5f} Y{target.y:.5f} Z{target.z:.5f} F{cfg['travel_speed_mm_s'] * 60:.2f}\n")
    if retract:
        out.append(f"G1 E{retract:.7f} F{feed:.2f}\n")
    out.append(f"G92 E{target.e:.7f}\nG1 F{target.feed:.2f}\n")
    return out

def schedule_arc_tails(lines, cfg, cancelled):
    """Schedule support with either the compatible layer tail or the slicer order.

    Tool-selection boundaries stay in place, including their purge macros.
    Every moved block retains its original start coordinates, feed and E state.
    """
    # Emitters may return multiple physical lines per item. Parse G92 and
    # its following feed restore separately before capturing any modal state.
    lines = "".join(lines).splitlines(keepends=True)
    features = parse(lines, cancelled)
    moves = {m.index: m for f in features for m in f.moves}
    boundaries = [0]
    for index, line in enumerate(lines):
        cmd, _ = command(line)
        if re.match(r"^;\s*(?:LAYER_CHANGE|CHANGE_LAYER)\s*$", line) or (cmd.startswith("T") and cmd[1:].isdigit()):
            boundaries.append(index)
    boundaries.append(len(lines))
    boundaries = sorted(set(boundaries))
    def window(index):
        return next((a, b) for a, b in zip(boundaries, boundaries[1:]) if a <= index < b)
    groups = {}
    start = None
    for index, line in enumerate(lines):
        if line.strip() == MARKER + "BEGIN":
            start = index
        elif line.strip() == MARKER + "END" and start is not None:
            block_moves = [m for i, m in moves.items() if start <= i <= index]
            if not block_moves:
                raise UnsupportedGCode("Arc block has no movement state.")
            block_moves.sort(key=lambda m: m.index)
            key = window(start)
            if index >= key[1]:
                raise UnsupportedGCode("Arc block crosses a tool or layer boundary.")
            groups.setdefault(key, {"arcs": [], "walls": []})["arcs"].append(
                (start, index + 1, list(lines[start:index + 1]), block_moves[0].before, block_moves[-1].after))
            start = None
    for feature in features:
        if feature.role not in ("overhang wall", "overhang perimeter"):
            continue
        printed = [m for m in feature.moves if segment(m) is not None]
        if not printed:
            continue
        first, last = printed[0], printed[-1]
        key = window(first.index)
        if key not in groups:
            continue
        if last.index >= key[1]:
            raise UnsupportedGCode("Overhang wall crosses a tool or layer boundary.")
        if any(not editable_command(lines[i])
               for i in range(first.index, last.index + 1)):
            raise UnsupportedGCode("Overhang wall contains a state command that cannot be moved.")
        raw = [lines[feature.start]] + list(lines[first.index:last.index + 1])
        groups[key]["walls"].append((first.index, last.index + 1, raw, first.before, last.after))
    edits = []
    for (lo, hi), group in groups.items():
        if cancelled():
            raise Cancelled("Cancelled.")
        if cfg["print_order"] == "slicer":
            last_arc = max(group["arcs"], key=lambda block: block[1])
            insertion, restore = last_arc[1], last_arc[4]
            blocks = [wall for wall in group["walls"] if wall[0] < insertion]
            if not blocks:
                continue
        else:
            blocks = group["arcs"] + group["walls"]
            remaining = [m for i, m in moves.items() if lo <= i < hi and segment(m) is not None
                         and not any(a <= i < b for a, b, *_ in blocks)]
            if remaining:
                anchor = max(remaining, key=lambda m: m.index)
                insertion, restore = anchor.index + 1, anchor.after
            else:
                first_block = min(blocks, key=lambda b: b[0])
                insertion, restore = first_block[0], first_block[3]
        tail = []
        current = restore
        for start, end, raw, before, after in blocks:
            if is_retracted(before) or is_retracted(after) or before.tool != after.tool:
                raise UnsupportedGCode("Cannot move an Arc/overhang block across an active retraction or tool change.")
            if before.tool != restore.tool:
                raise UnsupportedGCode("Arc tail would require an additional material change.")
            # Keep progress and acceleration state at the original location too.
            kept = [line for line in raw if command(line)[0] in ("M73", *MOTION_LIMIT_COMMANDS, "G17")]
            edits.append((start, end, kept + relocate_travel(after, cfg, before)))
            tail.extend(relocate_travel(before, cfg, current))
            tail.extend(line for line in raw if command(line)[0] != "M73")
            current = after
        tail.extend(relocate_travel(restore, cfg, current))
        edits.append((insertion, insertion, tail))
    for start, end, replacement in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        lines[start:end] = replacement
    return lines


def floor_speed(cfg, k, override, original):
    """Speed (mm/s) for floor layer k >= 1, ramping linearly back to `original`; None = unchanged."""
    if not override:
        return None
    m = min(cfg["wave_floor_speed_ramp"], cfg["wave_floor_layers"])
    t = min(1.0, (k - 1) / (m - 1)) if m > 1 else 0.0
    return min(original, override + (original - override) * t)

def move_time(move):
    line = segment(move)
    a, b = move.before, move.after
    if line is not None:
        length = line.length
    elif None not in (a.x, a.y, b.x, b.y):
        length = math.dist((a.x, a.y), (b.x, b.y))
    else:
        return 0.0
    return length / max(b.feed / 60, 1e-6)

RE_M73_REMAINING = re.compile(r"^(M73\s+P(\d+)\s+R)(\d+)")
RE_TIME_HEADER = re.compile(r"^(;\s*model printing time:\s*)([0-9hms ]+?)(;\s*total estimated time:\s*)([0-9hms ]+?)\s*$")

def move_seconds(lines):
    """Seconds per line from length / modal feed, plus G4 dwells. Only differences are used."""
    out, x, y, feed = [], 0.0, 0.0, 6000.0
    for line in lines:
        seconds = 0.0
        code = line.split(";")[0]
        cmd, _ = command(code)
        if cmd in ("G0", "G1", "G2", "G3"):
            words = {k: float(v) for k, v in re.findall(r"([XYF])(-?[0-9.]+)", code)}
            feed = words.get("F", feed)
            nx, ny = words.get("X", x), words.get("Y", y)
            # shortcut: G2/G3 count as their chord, close enough for a time difference
            seconds = math.hypot(nx - x, ny - y) / (feed / 60.0) if feed > 0 else 0.0
            x, y = nx, ny
        elif cmd == "G4":
            dwell = re.search(r"P([0-9.]+)", code)
            seconds = float(dwell.group(1)) / 1000.0 if dwell else 0.0
        out.append(seconds)
    return out

def format_duration(seconds):
    seconds = max(0, int(round(seconds)))
    h, rest = divmod(seconds, 3600)
    m, sec = divmod(rest, 60)
    return (f"{h}h " if h else "") + (f"{m}m " if h or m else "") + f"{sec}s"

def parse_duration(text):
    return float(sum(int(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+)([hms])", text)))

def update_time_estimates(old_lines, new_lines):
    """Shift M73 remaining-time lines and the header estimate by the time the edit adds or removes.

    Orca estimated the time before post-processing and the plugin docs do not say it is redone.
    Edits new_lines in place and returns the change in seconds. The k-th M73 of the new text is
    matched to the k-th M73 of the old text and shifted by how much more (or less) time follows it.
    """
    old_time, new_time = move_seconds(old_lines), move_seconds(new_lines)
    total = sum(new_time) - sum(old_time)
    if abs(total) < 0.5:
        return 0.0
    # Pair M73 lines by progress percent (a replaced block may swallow one), in order.
    old_by_percent = {}
    for j, line in enumerate(old_lines):
        match = RE_M73_REMAINING.match(line)
        if match:
            old_by_percent.setdefault(match.group(2), []).append(j)
    old_after = [0.0] * (len(old_time) + 1)
    new_after = [0.0] * (len(new_time) + 1)
    for k in range(len(old_time) - 1, -1, -1):
        old_after[k] = old_after[k + 1] + old_time[k]
    for k in range(len(new_time) - 1, -1, -1):
        new_after[k] = new_after[k + 1] + new_time[k]
    for i, line in enumerate(new_lines):
        match = RE_M73_REMAINING.match(line)
        if match and old_by_percent.get(match.group(2)):
            j = old_by_percent[match.group(2)].pop(0)
            minutes = max(0, round(int(match.group(3)) + (new_after[i] - old_after[j]) / 60.0))
            new_lines[i] = f"{match.group(1)}{minutes}" + line[match.end():]
    for i, line in enumerate(new_lines[:300]):
        body = line.rstrip("\r\n")
        match = RE_TIME_HEADER.match(body)
        if match:
            model = format_duration(parse_duration(match.group(2)) + total)
            whole = format_duration(parse_duration(match.group(4)) + total)
            new_lines[i] = f"{match.group(1)}{model}{match.group(3)}{whole}" + line[len(body):]
            break
    return total

BED_TEMP_KEYS = {"cool plate": "cool_plate_temp", "engineering plate": "eng_plate_temp", "textured pei plate": "textured_plate_temp"}

def config_value_reader(text):
    block = dict(re.findall(r"^; (\w+) = (.*)$", text, re.M))
    return lambda key: block.get(key, "").split(",")[0].strip().strip('"')

def gallery_print_profile(text):
    """Wall, shell and infill settings the site shows under "Print profile"."""
    first = config_value_reader(text)
    density = first("sparse_infill_density").rstrip("%")
    fields = [("wall_loops", first("wall_loops")), ("top_shell_layers", first("top_shell_layers")),
              ("bottom_shell_layers", first("bottom_shell_layers")), ("infill_density", density),
              ("infill_pattern", first("sparse_infill_pattern"))]
    return "".join(f" {key}={value}" for key, value in fields if value)

def gallery_build_info(text):
    """Printer, filament and temperatures from Orca's trailing "; key = value" config block, in the site's key names."""
    first = config_value_reader(text)
    bed = first(BED_TEMP_KEYS.get(first("curr_bed_type").lower(), "hot_plate_temp"))
    support = first("enable_support")
    info = [("printer", first("printer_model")), ("filament_type", first("filament_type")),
            ("layer_height", first("layer_height")), ("nozzle_diameter", first("nozzle_diameter")),
            ("nozzle_temp", first("nozzle_temperature")), ("bed_temp", bed),
            ("filament_flow_ratio", first("filament_flow_ratio")),
            ("support_enabled", "true" if support in ("1", "true") else "false" if support else ""),
            ("support_type", first("support_type") if support in ("1", "true") else "")]
    return "".join(f" {key}=\"{value}\"" if " " in value else f" {key}={value}" for key, value in info if value)

def gallery_header(cfg, text=""):
    """Header comments the waveoverhangs.com upload page reads (first 128 KB, lines starting "; WAVE_OVERHANG_")."""
    if cfg["overhang_mode"] != "wave":
        return ""
    fan = cfg["wave_fan_percent"] if cfg["wave_fan_override"] else -1
    fields = [("spacing", cfg["wave_line_spacing_mm"]), ("flow_mm3_per_mm", cfg["wave_flow_mm3_per_mm"]),
              ("speed", cfg["wave_speed_mm_s"]), ("travel", cfg["wave_travel_speed_mm_s"]), ("fan", fan),
              ("floor_layers", cfg["wave_floor_layers"]), ("min_length", cfg["wave_min_length_mm"]),
              ("max_iterations", cfg["wave_max_iterations"]), ("pattern", cfg["wave_pattern"]),
              ("perimeter_overlap", cfg["wave_perimeter_overlap_mm"]), ("minimum_wave_width", cfg["wave_min_width_mm"]),
              ("min_new_area", cfg["wave_min_new_area_mm2"]), ("corner_enable", int(cfg["wave_corner_taper"])),
              ("corner_spacing", cfg["wave_corner_spacing_mm"]), ("corner_taper", cfg["wave_corner_distance_mm"]),
              ("corner_angle", cfg["wave_corner_angle_deg"]), ("end_retract", cfg["wave_end_retract_mm"]),
              ("nozzle_temp_override", int(cfg["wave_temperature_c"])), ("min_wave_time", cfg["wave_min_time_s"]),
              ("min_layer_time", cfg["wave_min_layer_time_s"]),
              ("instead_of_bridges", int(cfg["wave_instead_of_bridges"]))]
    # No wave_overhangs_version on purpose: the site compares it with the fork's releases.
    return ("; WAVE_OVERHANG_BUILD plugin=orca_arc_overhang-" + VERSION + gallery_build_info(text)
            + "\n; WAVE_OVERHANG_CONFIG region=0 "
            + " ".join(f"{key}={value:g}" if isinstance(value, (int, float)) else f"{key}={value}"
                       for key, value in fields) + gallery_print_profile(text) + "\n")

def export_preview(records, cfg, lines, cancelled=lambda: False):
    """Read every generated block in final print order. Geometry never changes output."""
    spans, start = [], None
    for index, line in enumerate(lines):
        if line.strip() == MARKER + "BEGIN":
            start = index
        elif line.strip() == MARKER + "END" and start is not None:
            spans.append((start, index + 1))
            start = None
    if not spans:
        return {"schema": 2, "layers": [], "limited": False, "settings": dict(cfg)}
    # Keep only moves inside generated blocks, including their actual approach/return state.
    block_moves = [{} for _ in spans]
    block = 0
    for feature in parse(lines, cancelled):
        for move in feature.moves:
            while block < len(spans) and move.index >= spans[block][1]:
                block += 1
            if block == len(spans):
                break
            if move.index > spans[block][0]:
                block_moves[block][move.index] = (feature.layer, move)
    contours = {(layer + 1, tool): contour for layer, z, tool, mode, paths, contour in records}
    entries = []
    for region_id, ((start, end), moves) in enumerate(zip(spans, block_moves)):
        if cancelled():
            raise Cancelled("Cancelled.")
        entry = {"id": region_id, "mode": cfg["overhang_mode"], "paths": [], "outlines": [], "motions": []}
        active_path = None
        position = None
        total = 0.0
        for index in range(start + 1, end):
            if lines[index].startswith("; Arc "):
                active_path = None
            item = moves.get(index)
            if item is None:
                cmd, words = command(lines[index])
                if cmd == "G4" and position is not None:
                    seconds = max(0.0, words.get("S", words.get("P", 0) / 1000))
                    if seconds:
                        entry["motions"].append([*position, *position, seconds, 2, -1, -1])
                        total += seconds
                continue
            layer, move = item
            before, after = move.before, move.after
            origin = [before.x, before.y, before.z]
            target = [after.x, after.y, after.z]
            if any(v is None or not math.isfinite(v) for v in origin + target):
                continue
            distance = math.dist(origin, target)
            if distance <= 1e-9 and abs(move.delta_e) <= 1e-9:
                continue
            kind = 1 if distance > 1e-9 and move.delta_e > 0 else (0 if distance > 1e-9 else 2)
            seconds = (distance if distance > 1e-9 else abs(move.delta_e)) / max(after.feed / 60, 1e-9)
            path_id = vertex = -1
            if kind == 1:
                if active_path is None:
                    active_path = len(entry["paths"])
                    entry["paths"].append([origin[:2]])
                entry["paths"][active_path].append(target[:2])
                path_id = active_path
                vertex = len(entry["paths"][active_path]) - 1
                entry.update(layer=layer + 1, z=round(after.z, 5), tool=after.tool)
            else:
                active_path = None
            # xyz from/to, nominal duration, kind (travel/print/pause), path, vertex.
            entry["motions"].append([*origin, *target, seconds, kind, path_id, vertex])
            total += seconds
            position = target
        if not entry["paths"]:
            continue
        contour = contours.get((entry["layer"], entry["tool"]))
        if contour is not None:
            for poly in polygons(contour.simplify(0.04, preserve_topology=True)):
                for ring in (poly.exterior, *poly.interiors):
                    entry["outlines"].append([[round(x, 5), round(y, 5)] for x, y in ring.coords])
        entry["duration"] = total
        entry["path_count"] = len(entry["paths"])
        entries.append(entry)
    return {"schema": 2, "layers": entries, "limited": False, "settings": dict(cfg)}


def preview_catalog(report):
    """Small region index; the page requests full geometry for one region at a time."""
    if not report or "preview" not in report:
        return report
    preview = report["preview"]
    return {**report, "preview": {**{k: v for k, v in preview.items() if k != "contexts"}, "layers": [
        {key: value for key, value in region.items() if key not in ("paths", "outlines", "motions")}
        for region in preview["layers"]]}}


def process_text(text, overrides=None, resolved=None, cancelled=lambda: False):
    cfg = configuration(overrides)
    if cfg["support_mode"] == "removable" and cfg["enabled"] and MARKER not in text:
        return process_removable(text, cfg, resolved, cancelled)
    report = {"replaced_features": 0, "generated_arcs": 0, "skipped_features": 0, "minimum_coverage_percent": None, "bridge_features": 0, "hilbert_features": 0, "retimed_features": 0, "print_order": cfg["print_order"], "skip_reasons": {}, "region_results": []}
    if not cfg["enabled"] or MARKER in text:
        return text, report
    lines = text.splitlines(keepends=True)
    features = parse(lines, cancelled)
    bridges = [f for f in features if f.role in ("bridge", "bridge infill", "internal bridge")]
    report["bridge_features"] = len(bridges)
    def skipped(reason):
        record_kept_region(report, feature.layer, reason)
    if not bridges:
        empty_slice_preview(report, lines, cfg, resolved, cancelled, features)
        return text, report
    printer_by_tool = {}
    by_layer = {}
    for feature in features:
        by_layer.setdefault(feature.layer, []).append(feature)
    shapes = {}
    replacements = []
    preview_records = []
    hilbert_targets = {}
    wave_mode = cfg["overhang_mode"] == "wave"
    wave_regions = {}
    layer_delta = {}
    hilbert_layers = cfg["wave_floor_hilbert_layers"] or cfg["wave_floor_layers"] if wave_mode and cfg["wave_floor_use_hilbert"] else 0
    if cfg["next_layer_pattern"] == "hilbert":
        hilbert_layers = max(hilbert_layers, 1)
    excluded = layer_ranges(cfg["excluded_layers"])
    exceptions = set(cfg["region_exceptions"].split())
    for feature in bridges:
        if cancelled():
            raise Cancelled("Cancelled.")
        try:
            moves = [m for m in feature.moves if segment(m) is not None]
            if not moves:
                continue
            if any(lo <= feature.layer + 1 <= hi for lo, hi in excluded):
                skipped("Layer excluded in Fine tuning")
                continue
            selected_tools = {m.before.tool for m in moves}
            if len(selected_tools) != 1:
                skipped("Tool change inside bridge feature")
                continue
            tool_index = selected_tools.pop()
            if tool_index not in printer_by_tool:
                printer_by_tool[tool_index] = printer_settings(lines, resolved, tool_index)
            printer = printer_by_tool[tool_index]
            width = printer["outer_wall_line_width"]
            first, last = moves[0], moves[-1]
            z = first.after.z
            if feature.layer < 1 or z is None:
                continue
            if not cfg["z_min_mm"] <= z <= cfg["z_max_mm"]:
                skipped("Outside the selected Z range")
                continue
            if any(m.before.z != z or m.after.z != z for m in moves):
                raise UnsupportedGCode("Non-planar bridges are not supported.")
            if is_retracted(first.before) or is_retracted(last.after):
                skipped("Bridge starts or ends during firmware retraction")
                continue
            if any(not editable_command(lines[i]) for i in range(first.index, last.index + 1)):
                skipped("State command inside bridge region")
                continue
            for layer in (feature.layer - 1, feature.layer):
                shape_key = (layer, tool_index)
                if shape_key not in shapes:
                    shapes[shape_key] = layer_shape(by_layer.get(layer, []), width)
            support, current = shapes[(feature.layer - 1, tool_index)], shapes[(feature.layer, tool_index)]
            if support.is_empty or current.is_empty:
                skipped("No closed contour")
                continue
            # Only real extrusion segments form the region; travel moves cannot join islands.
            arc_width = printer["nozzle_diameter"] * cfg["arc_spacing_nozzle_ratio"]
            region = bridge_region([segment(m) for m in moves], current, width,
                                   arc_width if wave_mode else max(arc_width, printer["nozzle_diameter"]),
                                   cfg["wall_overlap_mm"], protect_outer=not wave_mode)
            # Scope an exception to this exact bridge, including its layer and tool.
            key = hashlib.sha256(f"{feature.layer}:{z}:{tool_index}:".encode() + region.wkb).hexdigest()[:24]
            relaxed = key in exceptions
            pieces = polygons(region)
            arcs = []
            coverages = []
            valid = bool(pieces)
            can_retry = False
            reason = "No bridge area inside the current layer outline"
            supported_margin = support.buffer(width * 0.05)
            for poly in pieces:
                unsupported = poly.difference(supported_margin)
                geometric_overhang = unsupported.area > 1e-6 and unsupported.length > 0
                # A nearby Orca overhang label is not proof of a real overhang.
                # In particular, keep Bridge paths that are supported by the
                # previous layer's footprint unchanged.
                below_limit = unsupported.area < cfg["minimum_area_mm2"] or unsupported.length < cfg["minimum_overhang_length_mm"]
                if not geometric_overhang or (below_limit and not relaxed):
                    can_retry = geometric_overhang
                    reason = (f"Unsupported bridge area below minimum ({unsupported.area:.2f} mm²; "
                              f"required {cfg['minimum_area_mm2']:g} mm²)" if unsupported.area < cfg["minimum_area_mm2"]
                              else f"Unsupported boundary below minimum length ({unsupported.length:.2f} mm; "
                                   f"required {cfg['minimum_overhang_length_mm']:g} mm)")
                    valid = False
                    break
                # Small contour differences can otherwise trigger a full fill of
                # a large, almost completely supported bridge. Require room for
                # at least one Arc spacing in the actual unsupported footprint.
                if not wave_mode and unsupported.buffer(-arc_width / 2).is_empty:
                    reason = "Unsupported area too narrow for an Arc path"
                    valid = False
                    break
                fill = fill_polygon_wave if wave_mode else fill_polygon
                generated = fill(poly, support, cfg, printer, cancelled)
                if generated is None:
                    reason = f"Arc/Wave anchoring or coverage check failed (minimum coverage {cfg['minimum_coverage_percent']:g}%)"
                    valid = False
                    break
                part, coverage = generated
                arcs.extend(part)
                coverages.append(coverage)
            if not valid or not arcs:
                skipped(reason)
                if relaxed or can_retry:
                    report["region_results"][-1]["retry_key"] = key
                continue
            pre, post = wave_wrappers(lines, first.index, arcs, cfg, first.before, printer) if cfg["overhang_mode"] == "wave" else ((), ())
            accel = [lines[i] for i in range(first.index, last.index + 1) if command(lines[i])[0] in MOTION_LIMIT_COMMANDS]
            pre = [*pre, *accel]
            replacement = emit_arcs(arcs, first.before, last.after, cfg, printer, pre=pre, post=post, support=support)
            replacement.extend(lines[i] for i in range(first.index, last.index + 1)
                               if command(lines[i])[0] in ("M73", *MOTION_LIMIT_COMMANDS))  # the lift's G17 is dropped with the lift itself
        except TOPOLOGY_ERRORS as error:
            if not is_topology_error(error):
                raise
            skipped(TOPOLOGY_REASON)
            continue
        replacements.append((first.index, last.index + 1, replacement))
        preview_records.append((feature.layer, z, tool_index, cfg["overhang_mode"], (), current))
        for k in range(1, hilbert_layers + 1):
            hilbert_targets.setdefault((feature.layer + k, tool_index), []).append((k, region))
        if wave_mode:
            wave_regions.setdefault((feature.layer, tool_index), []).append(region)
            speed = cfg["wave_speed_mm_s"]
            layer_delta[feature.layer] = layer_delta.get(feature.layer, 0.0) + sum(a.length for a in arcs) / speed \
                - sum(move_time(m) for m in feature.moves)
        report["region_results"].append({"layer": feature.layer+1, "tool": tool_index, "status": "generated",
                                         "area_mm2": round(region.area,2), "coverage_percent": round(min(coverages),1)})
        if relaxed:
            report["region_results"][-1]["retry_key"] = key
        report["replaced_features"] += 1
        report["generated_arcs"] += len(arcs)
        previous = report["minimum_coverage_percent"]
        report["minimum_coverage_percent"] = min(coverages + ([previous] if previous is not None else []))
    floor_done = set()
    if hilbert_targets:
        for feature in features:
            if feature.layer < 0 or any(lo <= feature.layer + 1 <= hi for lo, hi in excluded):
                continue
            feature_tools = {m.before.tool for m in feature.moves if segment(m) is not None}
            if len(feature_tools) != 1:
                continue
            tool_index = feature_tools.pop()
            matching = hilbert_targets.get((feature.layer, tool_index), [])
            if not matching:
                continue
            if tool_index not in printer_by_tool:
                printer_by_tool[tool_index] = printer_settings(lines, resolved, tool_index)
            k = min(k for k, _ in matching)
            feed, pre, post, density = None, (), (), 100.0
            if wave_mode:
                original = feature.moves[0].before.feed / 60 if feature.moves else 0
                feed = floor_speed(cfg, k, cfg["wave_floor_print_speed_mm_s"], original)
                pre, post = fan_wrappers(lines, feature.start, cfg)
                density = cfg["wave_floor_hilbert_density_percent"]
            try:
                replacement = hilbert_feature_replacement(
                    feature, lines, unary_union([geom for _, geom in matching]), cfg, printer_by_tool[tool_index],
                    cancelled, feed, density, pre, post)
            except TOPOLOGY_ERRORS as error:
                if not is_topology_error(error):
                    raise
                record_kept_region(report, feature.layer, "Hilbert geometry could not be calculated")
                continue
            if replacement is not None:
                replacements.append((feature.start, feature.end, replacement))
                floor_done.add(id(feature))
                report["hilbert_features"] += 1
    if wave_regions and (cfg["wave_perimeter_speed_mm_s"] or cfg["wave_floor_print_speed_mm_s"] or cfg["wave_floor_perimeter_speed_mm_s"]):
        bridge_ids = {id(f) for f in bridges}
        for feature in features:
            if any(lo <= feature.layer + 1 <= hi for lo, hi in excluded):
                continue
            wall, solid = feature.role in WALL_ROLES, feature.role in SOLID_ROLES
            if not (wall or solid) or id(feature) in floor_done or id(feature) in bridge_ids:
                continue
            feature_tools = {m.before.tool for m in feature.moves}
            if len(feature_tools) != 1:
                continue
            tool_index = feature_tools.pop()
            try:
                zones = [(k, unary_union(wave_regions[(feature.layer - k, tool_index)]))
                         for k in range(cfg["wave_floor_layers"] + 1) if (feature.layer - k, tool_index) in wave_regions]
                if not zones:
                    continue
                if tool_index not in printer_by_tool:
                    printer_by_tool[tool_index] = printer_settings(lines, resolved, tool_index)
                width = printer_by_tool[tool_index]["outer_wall_line_width"]
                zones = [(k, zone.buffer(2 * width if k == 0 else width / 2)) for k, zone in zones]
                def speed_for(move, zones=zones, wall=wall):
                    line = segment(move)
                    if line is None:
                        return None
                    original = move.after.feed / 60
                    for k, zone in zones:
                        if zone.intersects(line):
                            if k == 0:
                                override = cfg["wave_perimeter_speed_mm_s"] if wall else 0
                                return min(original, override) if override else None
                            return floor_speed(cfg, k, cfg["wave_floor_perimeter_speed_mm_s" if wall else "wave_floor_print_speed_mm_s"], original)
                    return None
                replacement = retime_feature(feature, lines, speed_for)
            except TOPOLOGY_ERRORS as error:
                if not is_topology_error(error):
                    raise
                record_kept_region(report, feature.layer, "Wave floor geometry could not be calculated")
                continue
            if replacement is not None:
                replacements.append((feature.start, feature.end, replacement))
                report["retimed_features"] += 1
    if wave_mode and cfg["wave_min_layer_time_s"]:
        for layer, delta in layer_delta.items():
            layer_features = by_layer[layer]
            short = cfg["wave_min_layer_time_s"] - delta - sum(move_time(m) for f in layer_features for m in f.moves)
            last = layer_features[-1]
            if short > 0 and last.moves and not is_retracted(last.moves[-1].after):
                replacements.append((last.end, last.end, [f"G4 P{round(short * 1000)}\n"]))
    if not replacements:
        empty_slice_preview(report, lines, cfg, resolved, cancelled, features)
        return text, report
    # Zero-width arc insertions can be earlier or later than the Bridge
    # feature they replace. Group coincident insertions and apply every edit
    # from the end of the original file toward its beginning.
    insertions, spans = {}, []
    for start, end, replacement in replacements:
        if start == end:
            insertions.setdefault(start, []).extend(replacement)
        else:
            spans.append((start, end, replacement))
    spans.extend((index, index, replacement) for index, replacement in insertions.items())
    for start, end, replacement in sorted(spans, key=lambda item: (item[0], item[1]), reverse=True):
        lines[start:end] = replacement
    try:
        lines = schedule_arc_tails(lines, cfg, cancelled)
    except (UnsupportedGCode, GEOSException, TopologicalError) as error:
        if not isinstance(error, UnsupportedGCode) and not is_topology_error(error):
            raise
        reason = str(error) if isinstance(error, UnsupportedGCode) else "Geometry calculation failed"
        report["skip_reasons"]["Unsafe Arc tail scheduling: " + reason] = report["replaced_features"]
        report["skipped_features"] += report["replaced_features"]
        report["replaced_features"] = report["generated_arcs"] = report["hilbert_features"] = report["retimed_features"] = 0
        report["minimum_coverage_percent"] = None
        for result in report["region_results"]:
            if result["status"] == "generated": result.update(status="kept", reason="Unsafe scheduling: " + reason)
        return text, report
    lines = "".join(lines).splitlines(keepends=True)
    if cfg["upper_slowdown_layers"]:
        lines, count = try_upper_slowdown(lines, cfg, cancelled, resolved, report)
        report["retimed_features"] += count
    lines = full_arc_cooling(lines, cfg, cancelled)
    report["time_change_s"] = update_time_estimates(text.splitlines(keepends=True), lines)
    try:
        report["preview"] = export_preview(preview_records, cfg, lines, cancelled)
        enrich_preview(report, lines, cfg, resolved, cancelled)
    except Cancelled:
        raise
    except Exception:
        # A presentation failure must not turn a successful G-code export into
        # a failed print export. Do not log geometry or source paths here.
        report["preview_error"] = "Support was generated, but its UI snapshot is unavailable."
    return MARKER + VERSION + "\n" + gallery_header(cfg, text) + "".join(lines), report

def process_file(path, overrides=None, resolved=None, cancelled=lambda: False):
    target = Path(path)
    original = target.read_bytes()
    if original[:2] == b"PK" or b"\0" in original[:1024]:
        raise UnsupportedGCode("Expected uncompressed text G-code, not a 3MF/BGCode file.")
    # utf-8-sig lazily imports a codec under Program Files and triggers repeated
    # audited pycache writes in Orca's embedded Python. UTF-8 itself is built in.
    text = (original[3:] if original.startswith(b"\xef\xbb\xbf") else original).decode("utf-8")
    output, report = process_text(text, overrides, resolved, cancelled)
    if output == text:
        return report
    if cancelled():
        raise Cancelled("Cancelled.")
    data = output.encode("utf-8")
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=".arc-overhang-", suffix=".tmp", dir=target.parent, delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if target.read_bytes() != original:
            raise RuntimeError("G-code was changed during processing.")
        if cancelled():
            raise Cancelled("Cancelled.")
        os.replace(temp_path, target)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()
    return report

# WaveOverhangs (Orca fork) setting -> (plugin setting(s), kind). Keys are wave_overhang_<name>.
WAVE_IMPORT = {
    "pattern": ("wave_pattern", "text"),
    "line_spacing": ("wave_line_spacing_mm", "num"),
    "flow_mm3_per_mm": ("wave_flow_mm3_per_mm", "num"),
    "print_speed": ("wave_speed_mm_s", "num"),
    "travel_speed": ("wave_travel_speed_mm_s", "num"),
    "perimeter_speed": ("wave_perimeter_speed_mm_s", "num"),
    "perimeter_overlap": ("wave_perimeter_overlap_mm", "num"),
    "minimum_width": ("wave_min_width_mm", "num"),
    "min_new_area": ("wave_min_new_area_mm2", "num"),
    "min_length": ("wave_min_length_mm", "num"),
    "max_iterations": ("wave_max_iterations", "num"),
    "corner_taper_enable": ("wave_corner_taper", "bool"),
    "line_spacing_corner": ("wave_corner_spacing_mm", "num"),
    "corner_taper_distance": ("wave_corner_distance_mm", "num"),
    "corner_angle_threshold": ("wave_corner_angle_deg", "num"),
    "fan_speed": (("wave_fan_override", "wave_fan_percent"), "fan"),
    "aux_fan_speed": (("wave_aux_fan_override", "wave_aux_fan_percent"), "fan"),
    "nozzle_temp": ("wave_temperature_c", "num"),
    "min_wave_time": ("wave_min_time_s", "num"),
    "min_layer_time": ("wave_min_layer_time_s", "num"),
    "end_retract_length": ("wave_end_retract_mm", "num"),
    "instead_of_bridges": ("wave_instead_of_bridges", "bool"),
    "floor_layers": ("wave_floor_layers", "num"),
    "floor_print_speed": ("wave_floor_print_speed_mm_s", "num"),
    "floor_perimeter_speed": ("wave_floor_perimeter_speed_mm_s", "num"),
    "floor_speed_ramp": ("wave_floor_speed_ramp", "num"),
    "floor_use_hilbert": ("wave_floor_use_hilbert", "bool"),
    "floor_hilbert_layers": ("wave_floor_hilbert_layers", "num"),
    "floor_hilbert_density": ("wave_floor_hilbert_density_percent", "num"),
    "floor_fan_speed": (("wave_floor_fan_override", "wave_floor_fan_percent"), "fan"),
    "floor_aux_fan_speed": (("wave_floor_aux_fan_override", "wave_floor_aux_fan_percent"), "fan"),
}
# WaveOverhangs settings that need no plugin option: min_angle, spacing_mode and seam_mode do nothing in the fork
# (kept for old profiles), debug_gcode only adds comments, and the plugin keeps whatever walls Orca printed.
WAVE_NO_EFFECT = ("min_angle", "spacing_mode", "seam_mode", "debug_gcode", "outer_perimeters")
# Names used by the one-line "WAVE_OVERHANG_CONFIG key=value ..." comment in WaveOverhangs G-code.
WAVE_MARKER_ALIASES = {
    "spacing": "line_spacing", "flow_mm3_per_mm": "flow_mm3_per_mm", "speed": "print_speed", "travel": "travel_speed",
    "fan": "fan_speed", "minimum_wave_width": "minimum_width", "corner_enable": "corner_taper_enable",
    "corner_spacing": "line_spacing_corner", "corner_taper": "corner_taper_distance",
    "corner_angle": "corner_angle_threshold", "end_retract": "end_retract_length", "nozzle_temp_override": "nozzle_temp",
}
# Labels of the rendered "Wave settings" list on a waveoverhangs.com gallery entry, mapped to
# WAVE_OVERHANG_CONFIG key names. "Wave perimeters" has no plugin equivalent and is left out.
WAVE_GALLERY_LABELS = {
    "line spacing": "line_spacing", "wave flow": "flow_mm3_per_mm", "print speed": "print_speed",
    "travel speed": "travel_speed", "fan speed": "fan_speed", "floor layers": "floor_layers",
    "replace bridges": "instead_of_bridges",
}

def gallery_wave_values(text):
    """Read the rendered "Wave settings" section of a gallery entry (label lines, value below or after)."""
    values = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        label = line.replace("*", "").strip()
        match = next((key for name, key in WAVE_GALLERY_LABELS.items() if label.lower() == name), None)
        value = lines[index + 1] if match is not None and index + 1 < len(lines) else ""
        if match is None:  # "Print speed: 2 mm/s" or "Print speed 2 mm/s" on one line
            for name, key in WAVE_GALLERY_LABELS.items():
                if label.lower().startswith(name):
                    match = key
                    value = label.split(":", 1)[1] if ":" in label else label[len(name):]
                    break
        if match is None:
            continue
        token = value.replace("\\.", ".").replace("*", "").strip().lstrip(":").strip().split()
        token = token[0] if token else ""
        if token.lower() in ("yes", "no"):
            token = "1" if token.lower() == "yes" else "0"
        else:
            try:
                float(token)
            except ValueError:  # "-", a missing value or an unreadable unit
                continue
        values[match] = token
    return values

def import_wave_profile(text):
    """Read WaveOverhangs settings from G-code comments, a profile/JSON or a gallery entry.

    Returns (plugin settings, names that have no plugin equivalent)."""
    marker, found = {}, {}
    prefixed = set()
    gallery = gallery_wave_values(text)
    for line in text.splitlines():
        if "WAVE_OVERHANG_CONFIG" in line:
            for key, value in re.findall(r"(\w+)=(\S+)", line):
                marker[WAVE_MARKER_ALIASES.get(key, key)] = value
        for key, value in re.findall(r"wave_overhang_(\w+?)[\"']?\s*[:=]\s*[\"']?([^\s\"',;]+)", line):
            found[key] = value
            prefixed.add(key)
    found = {**gallery, **marker, **found}  # gallery < debug header < explicit wave_overhang_ lines
    values, ignored = {"overhang_mode": "wave"}, []
    for key, raw in found.items():
        if key not in WAVE_IMPORT:
            if key in prefixed and key not in WAVE_NO_EFFECT:
                ignored.append("wave_overhang_" + key)
            continue
        target, kind = WAVE_IMPORT[key]
        try:
            if kind == "text":
                if raw.lower() not in CHOICES[target]:
                    ignored.append("wave_overhang_" + key)
                    continue
                values[target] = raw.lower()
            elif kind == "bool":
                values[target] = raw.lower() in ("1", "true")
            elif kind == "fan":
                number = float(raw)
                values[target[0]], values[target[1]] = number >= 0, max(0.0, number)
            else:
                values[target] = float(raw)
        except ValueError:
            ignored.append("wave_overhang_" + key)
    return values, ignored

HELP = {
    "wave_pattern": "Order of the wave lines. Smart follows the wavefront, Zigzag joins neighbouring lines into one path (helps against curling at line ends), Monotonic prints every line separately.",
    "wave_line_spacing_mm": "Distance between neighbouring wave lines. 0.35 mm is the usual value for a 0.4 mm nozzle.",
    "wave_flow_mm3_per_mm": "Plastic pushed out per mm of wave line (an absolute volume, not a multiplier).",
    "wave_speed_mm_s": "Print speed of the wave lines. Very slow on purpose so each line cools in the air.",
    "wave_travel_speed_mm_s": "Speed of moves between wave lines.",
    "wave_perimeter_speed_mm_s": "Speed of the walls on the layer that has waves. 0 keeps the slicer's wall speed.",
    "wave_perimeter_overlap_mm": "How far the waves reach under the wall so the wall bonds to them. Raise it if the wall comes loose from the waves.",
    "wave_min_width_mm": "Necks narrower than this split the wave region so the wavefront does not pinch shut.",
    "wave_min_new_area_mm2": "Stop adding wave lines once a new line would cover less than this area.",
    "wave_min_length_mm": "Overhangs with a shorter outline stay normal bridges. 0 = off.",
    "wave_max_iterations": "Most wave lines grown per overhang region. 0 = no limit.",
    "wave_corner_taper": "Add denser lines near sharp overhang corners, which curl first.",
    "wave_corner_spacing_mm": "Line spacing used near corners (smaller than the normal wave line spacing).",
    "wave_corner_distance_mm": "How far from a corner the denser lines reach.",
    "wave_corner_angle_deg": "Corners sharper than this angle get the reinforcement.",
    "wave_fan_override": "Force the part fan to the speed below while printing waves; the previous fan speed is restored afterwards.",
    "wave_fan_percent": "Part fan speed while printing waves.",
    "minimum_area_mm2": "Smallest bridge area to replace, and also the smallest part of it that hangs in the air. Lower it (for example to 1-5) to get waves or arcs on small overhangs; the default 50 skips them.",
    "minimum_overhang_length_mm": "Smallest length of the unsupported edge. Lower it together with the minimum area for small overhangs.",
    "wave_aux_fan_override": "Force the auxiliary fan (M106 P2) while printing waves; the previous speed is restored afterwards.",
    "wave_aux_fan_percent": "Auxiliary fan speed while printing waves.",
    "wave_temperature_c": "Nozzle temperature while printing waves, restored afterwards. 0 = leave unchanged.",
    "wave_min_time_s": "Pause after the waves so they get at least this much cooling time. 0 = off.",
    "wave_min_layer_time_s": "Pause at the end of a layer with waves so the whole layer takes at least this long. 0 = off.",
    "wave_instead_of_bridges": "On: every overhang found gets waves. Off: spans a normal bridge can handle (anchored on both sides, mostly convex) keep Orca's bridge.",
    "wave_end_retract_mm": "Retraction before each jump between wave lines. 0 = use the general Retraction setting.",
    "wave_floor_layers": "Number of layers above the waves that get the floor settings below. Orca decides how many of them are solid; this only changes how they print.",
    "wave_floor_print_speed_mm_s": "Speed of solid infill on the floor layers. 0 = unchanged.",
    "wave_floor_perimeter_speed_mm_s": "Speed of walls on the floor layers. 0 = unchanged.",
    "wave_floor_speed_ramp": "Floor layers over which the two floor speeds ramp back up to normal. 0 = no ramp.",
    "wave_floor_use_hilbert": "Use an experimental Hilbert pattern for eligible solid floor infill above waves; print quality depends on the material and cooling.",
    "wave_floor_hilbert_layers": "How many of the floor layers use Hilbert. 0 = all of them.",
    "wave_floor_hilbert_density_percent": "Fill density of the Hilbert floor. 100 = solid.",
    "wave_floor_fan_override": "Force the part fan on the Hilbert floor layers (a low fan keeps them warm and reduces curl).",
    "wave_floor_fan_percent": "Part fan speed on the Hilbert floor layers.",
    "wave_floor_aux_fan_override": "Force the auxiliary fan (M106 P2) on the Hilbert floor layers.",
    "wave_floor_aux_fan_percent": "Auxiliary fan speed on the Hilbert floor layers.",
    "z_hop_mm": "Lift the nozzle by this much for jumps between arcs or waves. 0 = off.",
}

def config_page(as_tab=False):
    fields = [
        (None, "Arc mode", ""),
        ("arc_speed_mm_s", "Arc speed", "mm/s"),
        ("minimum_arc_speed_mm_s", "Minimum arc speed", "mm/s"),
        ("arc_spacing_nozzle_ratio", "Arc spacing / nozzle diameter", "Factor"),
        ("wall_overlap_mm", "Inner wall overlap", "mm"),
        ("arc_part_percent", "Part fan", "%"),
        ("arc_aux_percent", "Auxiliary fan", "%"),
        ("arc_anchor_rings", "Anchor rings", "rings"),
        ("arc_full_cooling", "Use Arc fan settings", "bool"),
        ("arc_aux_channel", "Auxiliary fan channel", "select"),
        ("arc_klipper_aux_name", "Klipper auxiliary fan name", "name"),
        ("arc_center_offset_mm", "Arc center offset", "mm"),
        ("max_radius_mm", "Maximum radius", "mm"),
        ("flow_multiplier", "Arc flow", "Factor"),
        ("minimum_arc_time_s", "Minimum time per arc", "s"),
        (None, "Wave mode", ""),
        ("wave_pattern", "Wave pattern", "select"),
        ("wave_line_spacing_mm", "Wave line spacing", "mm"),
        ("wave_flow_mm3_per_mm", "Wave flow", "mm3/mm"),
        ("wave_speed_mm_s", "Wave print speed", "mm/s"),
        ("wave_travel_speed_mm_s", "Wave travel speed", "mm/s"),
        ("wave_perimeter_speed_mm_s", "Wave perimeter speed", "mm/s"),
        ("wave_perimeter_overlap_mm", "Wave perimeter overlap", "mm"),
        ("wave_min_width_mm", "Minimum wave width", "mm"),
        ("wave_min_new_area_mm2", "Minimum new area", "mm2"),
        ("wave_min_length_mm", "Minimum overhang length for waves", "mm"),
        ("wave_max_iterations", "Maximum wave lines per region", "Count"),
        ("wave_instead_of_bridges", "Use waves instead of bridges", "bool"),
        ("wave_corner_taper", "Corner reinforcement", "bool"),
        ("wave_corner_spacing_mm", "Corner line spacing", "mm"),
        ("wave_corner_distance_mm", "Corner reinforcement radius", "mm"),
        ("wave_corner_angle_deg", "Corner angle threshold", "deg"),
        ("wave_fan_override", "Wave fan speed override", "bool"),
        ("wave_fan_percent", "Wave fan speed", "%"),
        ("wave_aux_fan_override", "Wave aux fan speed override", "bool"),
        ("wave_aux_fan_percent", "Wave aux fan speed", "%"),
        ("wave_temperature_c", "Wave nozzle temperature (0 = unchanged)", "C"),
        ("wave_min_time_s", "Minimum wave time", "s"),
        ("wave_min_layer_time_s", "Minimum layer time", "s"),
        ("wave_end_retract_mm", "End-of-line retract length", "mm"),
        (None, "Wave floor (layers above the waves)", ""),
        ("wave_floor_layers", "Floor layers", "Layers"),
        ("wave_floor_print_speed_mm_s", "Floor print speed", "mm/s"),
        ("wave_floor_perimeter_speed_mm_s", "Floor perimeter speed", "mm/s"),
        ("wave_floor_speed_ramp", "Floor speed ramp", "Layers"),
        ("wave_floor_use_hilbert", "Floor: Hilbert curve", "bool"),
        ("wave_floor_hilbert_layers", "Floor: Hilbert layers", "Layers"),
        ("wave_floor_hilbert_density_percent", "Floor: Hilbert density", "%"),
        ("wave_floor_fan_override", "Floor: fan speed override", "bool"),
        ("wave_floor_fan_percent", "Floor: fan speed", "%"),
        ("wave_floor_aux_fan_override", "Floor: aux fan speed override", "bool"),
        ("wave_floor_aux_fan_percent", "Floor: aux fan speed", "%"),
        (None, "Both modes", ""),
        ("support_mode", "Support mode", "select"),
        ("peel_gap_mm", "Removable floor: vertical gap (experimental)", "mm"),
        ("upper_slowdown_layers", "Slow layers above support (0 = off)", "Layers"),
        ("upper_speed_percent", "Speed over support", "%"),
        ("adaptive_paths", "Prefer strong anchors and connected branches", "bool"),
        ("support_acceleration_mm_s2", "Support acceleration (0 = unchanged)", "mm/s2"),
        ("support_fan_override", "Override support cooling", "bool"),
        ("support_fan_percent", "Support fan", "%"),
        ("initial_path_count", "Initial paths with separate flow and cooling", "Count"),
        ("initial_flow_percent", "Initial path flow", "%"),
        ("initial_fan_percent", "Initial path fan", "%"),
        ("far_speed_percent", "Speed furthest from the first support path", "%"),
        ("path_cooling_s", "Minimum time per support path (0 = off)", "s"),
        ("edge_coast_mm", "Coast at free path ends (0 = off)", "mm"),
        ("wipe_mm", "Wipe along last path before travel (0 = off)", "mm"),
        ("connected_travel_mm", "Skip retract for connected paths (0 = off)", "mm"),
        ("z_hop_mm", "Z hop between arcs/waves (0 = off)", "mm"),
        ("max_edge_gap_mm", "Maximum edge gap", "mm"),
        ("minimum_area_mm2", "Minimum overhang area", "mm2"),
        ("minimum_overhang_length_mm", "Minimum overhang length", "mm"),
        ("minimum_coverage_percent", "Required area coverage", "%"),
        ("travel_speed_mm_s", "Travel speed", "mm/s"),
        ("retract_length_mm", "Retraction", "mm"),
        ("retract_speed_mm_s", "Retraction speed", "mm/s"),
        ("points_per_circle", "Points per circle", "16-80"),
        ("max_centers", "Maximum number of centers", "Count"),
        ("excluded_layers", "Skip layers", "layers"),
        ("region_exceptions", "Region exceptions", "hidden"),
        ("z_min_mm", "Minimum Z", "mm"),
        ("z_max_mm", "Maximum Z", "mm"),
    ]
    def escape(value):
        return (str(value).replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))
    names = {target if isinstance(target, str) else target[1]: "wave_overhang_" + source
             for source, (target, _) in WAVE_IMPORT.items()}
    quick = {"arc_speed_mm_s", "arc_spacing_nozzle_ratio", "wall_overlap_mm",
             "wave_speed_mm_s", "wave_line_spacing_mm", "wave_flow_mm3_per_mm"}
    groups = {name: [] for name in ("arc_quick", "wave_quick", "anchor_quick", "cooling_quick", "rim", "arc", "wave", "floor", "shared", "motion", "cooling", "limits")}
    section = "arc"
    for key, label, unit in fields:
        if key is None:
            section = {"Arc mode": "arc", "Wave mode": "wave", "Wave floor (layers above the waves)": "floor", "Both modes": "shared"}[label]
            continue
        unit = unit.replace("mm3", "mm³").replace("mm2", "mm²")
        if unit == "hidden":
            groups["limits"].append(f'<input type="hidden" id="{key}">')
            continue
        if unit == "layers":
            control = f'<input id="{key}" type="text" placeholder="3, 10-12" aria-describedby="help-{key}">'
        elif unit == "bool":
            control = f'<input id="{key}" type="checkbox" aria-describedby="help-{key}">'
        elif unit == "name":
            control = f'<input id="{key}" type="text" maxlength="64" pattern="[A-Za-z0-9_]*" aria-describedby="help-{key}">'
        elif unit == "select":
            options = "".join(f'<option value="{c}">{c.capitalize()}</option>' for c in CHOICES[key])
            control = f'<select id="{key}" aria-describedby="help-{key}">{options}</select>'
        else:
            step = "1" if isinstance(DEFAULTS[key], int) or unit in ("%", "°C") else "0.05" if unit in ("mm", "Factor", "mm³/mm") else "0.1"
            maximum = ' max="100"' if key in ("arc_part_percent", "arc_aux_percent") else ""
            control = f'<div class="number-control"><input id="{key}" name="{key}" type="number" step="{step}" min="0"{maximum} required aria-describedby="help-{key}"><span>{unit}</span></div>'
        hint = HELP.get(key, "")
        if key == "excluded_layers":
            hint = "Keep Orca’s original bridge paths on these layers. Enter layer numbers or ranges, for example 3, 10-12."
        elif key == "arc_speed_mm_s":
            hint = "Upper speed limit. Short arcs can print more slowly to allow cooling."
        elif key == "arc_spacing_nozzle_ratio":
            hint = "Distance between paths as a nozzle factor. 0.5 with a 0.4 mm nozzle means 0.2 mm spacing."
        elif key == "wall_overlap_mm":
            hint = "Extend anchoring into inner walls. In Arc mode, exposed walls, including hole walls, stay protected even at large values. 0 adds no overlap."
        elif key == "arc_anchor_rings":
            hint = "Anchor rings give the arcs a starting point on a supported rim. This can reduce visible marks on the outer wall. Use 0 to turn rings off. Open edges use regular arc anchors."
        elif key == "arc_klipper_aux_name":
            hint = "For a Klipper fan_generic, enter its configured name to use SET_FAN_SPEED instead of a numbered channel. Leave empty for M106."
        elif key == "arc_aux_channel":
            hint = "Auto uses P2 on Bambu or when P2 is present in the slice. Select the numbered M106 channel assigned to your auxiliary fan on other printers."
        elif key == "arc_full_cooling":
            hint = "Apply the Overview percentages on Arc layers and the next two layers for this tool. Editing either percentage enables this setting."
        row = (f'<div class="field" data-field="{key}"><label for="{key}">{escape(label)}</label>{control}'
               f'<p class="field-help" id="help-{key}">{escape(hint)}</p></div>')
        group = section
        if key == "arc_anchor_rings":
            group = "rim"
        elif key in ("arc_part_percent", "arc_aux_percent"):
            group = "cooling_quick"
        elif key == "wall_overlap_mm":
            group = "anchor_quick"
        elif key in quick:
            group = section + "_quick"
        elif section in ("wave", "floor") and ("fan_" in key or "temperature" in key or "min_time" in key or "min_layer_time" in key):
            group = "cooling"
        elif key in ("wave_end_retract_mm", "wave_travel_speed_mm_s"):
            group = "motion"
        elif key in ("wave_min_width_mm", "wave_min_new_area_mm2", "wave_min_length_mm", "wave_max_iterations"):
            group = "limits"
        elif key in ("arc_full_cooling", "arc_aux_channel", "arc_klipper_aux_name",
                     "initial_fan_percent", "support_fan_percent", "support_fan_override", "path_cooling_s"):
            group = "cooling"
        elif key in ("wipe_mm", "connected_travel_mm", "travel_speed_mm_s", "retract_length_mm",
                     "retract_speed_mm_s", "z_hop_mm", "support_acceleration_mm_s2"):
            group = "motion"
        elif key in ("excluded_layers", "minimum_area_mm2", "minimum_overhang_length_mm", "minimum_coverage_percent",
                     "z_min_mm", "z_max_mm", "points_per_circle", "max_centers", "max_edge_gap_mm"):
            group = "limits"
        if section in ("arc", "wave", "floor") and group in ("cooling", "motion", "limits"):
            row = row.replace('class="field"', f'class="field" data-mode="{"arc" if section == "arc" else "wave"}"', 1)
        groups[group].append(row)
    # Retain the legacy ratio setting in the expert controls as well: no saved
    # configuration key silently disappears when the UI is simplified.
    groups["wave"].append('<div class="field" data-field="wave_spacing_nozzle_ratio"><label for="wave_spacing_nozzle_ratio">Fallback spacing / nozzle</label><div class="number-control"><input id="wave_spacing_nozzle_ratio" type="number" min="0.1" max="1.5" step="0.05"><span>factor</span></div><p class="field-help">Used only when Wave line spacing is 0.</p></div>')
    page = UI_TEMPLATE
    for name, rows in groups.items():
        page = page.replace("__" + name.upper() + "__", "".join(rows))
    bridge = r"""
let saving = null;
const settingsBridge = {
  getConfig:()=>window.orca.getConfig(),
  saveConfig:values=>{
    const context=window.orca.getContext ? window.orca.getContext() : {};
    if(context.readOnly) return Promise.reject(new Error('This preset is read-only.'));
    if(saving) return Promise.reject(new Error('A save is already in progress.'));
    return new Promise((resolve,reject)=>{
      if(typeof window.orca.onConfig!=='function'){
        reject(new Error('Orca save acknowledgement is unavailable. Please update Orca 2.5.'));
        return;
      }
      const timer=setTimeout(()=>{saving=null;reject(new Error('No save acknowledgement from Orca. The preset may be unchanged or the host encountered an error.'));},8000);
      saving={values,resolve,reject,timer};
      window.orca.saveConfig(values);
    });
  }
};
if(typeof window.orca.onConfig==='function') window.orca.onConfig(config=>{
  if(!saving) return;
  const actual=typeof config==='string'?JSON.parse(config):config;
  if(Object.keys(saving.values).every(key=>actual[key]===saving.values[key])){
    const pending=saving;saving=null;clearTimeout(pending.timer);pending.resolve(true);
  }
});
"""

    if as_tab:
        bridge = r"""
const pending = new Map();
let requestNumber = 0, hostConfig = null, hostContext = null;
window.orca.onMessage(message=>{
  const request=pending.get(message.request_id);
  if(!request) return;
  clearTimeout(request.timer);
  pending.delete(message.request_id);
  if(message.ok) request.resolve(message); else request.reject(new Error(message.error||'Plugin request failed.'));
});
function requestSettings(action,config){
  return new Promise((resolve,reject)=>{
    const request_id=++requestNumber;
    const timer=setTimeout(()=>{pending.delete(request_id);reject(new Error('No response. Enable the plugin and reload it.'));},['retry_preview','rebuild_preview'].includes(action)?300000:15000);
    pending.set(request_id,{resolve,reject,timer});
    try{window.orca.postMessage({action,request_id,config,...(action==='save'?{base_config:hostConfig,config_context:hostContext}:{})});}
    catch(error){clearTimeout(timer);pending.delete(request_id);reject(error);}
  });
}
const settingsBridge = {
  getConfig:async()=>{
    const response=await requestSettings('read');
    hostConfig=response.config;hostContext=response.config_context;
    settingsBridge.canSync=response.can_sync;
    const report=response.last_report;
    canRebuild=!!response.can_rebuild;
    previewRevision=response.revision;
    renderReport(report);
    renderSliceState(response.state);
    return response.config;
  },
  getPreview:()=>requestSettings('preview',{revision:previewRevision}),
  rebuildPreview:()=>requestSettings('rebuild_preview',{revision:previewRevision}),
  retryPreview:()=>requestSettings('retry_preview',{revision:previewRevision}),
  getRegion:(id,revision)=>requestSettings('region',{id,revision}),
  saveConfig:async config=>{
    const response=await requestSettings('save',config);
    hostConfig=response.config;hostContext=response.config_context;
    return response;
  },
  acceptConfig:response=>{hostConfig=response.config;hostContext=response.config_context;settingsBridge.canSync=response.can_sync;}

};
"""
    context = ("Settings are shared with the active process preset. Applied changes require a new slice in Orca."
               if as_tab else "Settings belong to this Orca plugin configuration. Save your process preset after editing.")
    return (page.replace("__DEFAULTS__", json.dumps(DEFAULTS)).replace("__IMPORT__", json.dumps(WAVE_IMPORT))
            .replace("__ALIASES__", json.dumps(WAVE_MARKER_ALIASES)).replace("__VERSION__", VERSION)
            .replace("__CONTEXT__", context).replace("__BRIDGE__", bridge)
            .replace("__PREVIEW_ATTRIBUTES__", "" if as_tab else "hidden"))



# The engine can be tested from a normal Python interpreter; Orca registers it here.
try:
    import orca
except ModuleNotFoundError as error:
    if error.name != "orca":
        raise
    orca = None

_pipeline_capability = None
_last_report = None
_preview_revision = 0
_preview_state = "waiting"
_preview_generation = 0


def publish_preview(report, state="ready"):
    global _last_report, _preview_revision, _preview_state
    _last_report = report
    _preview_state = state
    _preview_revision += 1


def preview_file(path, config, resolved=None, cancelled=lambda: False, cache=None):
    """Calculate support from Orca's completed slice without modifying its file."""
    original = Path(path).read_bytes()
    if original[:2] == b"PK" or b"\0" in original[:1024]:
        raise UnsupportedGCode("The slice preview requires text G-code.")
    text = (original[3:] if original.startswith(b"\xef\xbb\xbf") else original).decode("utf-8")
    if MARKER in text:
        return None  # A later host event must not replace a processed preview with an empty one.
    _, report = process_text(text, config, resolved, cancelled)
    if cache is not None and len(original) <= 64 * 1024 * 1024 and not cancelled():
        cache(text, resolved)
    return report


def request_preview_permissions():
    """Declare read-only access to Orca's model cache before worker callbacks run."""
    request = getattr(orca, "request_permissions", None)
    if callable(request):
        # Model::get_backup_path keeps slices in <temporary_dir>/orcaslicer_model.
        # Custom/restored paths use the explicit per-file retry from the page instead.
        root = Path(tempfile.gettempdir()).resolve() / "orcaslicer_model"
        request(fs_read=[root.as_posix() + "/*"])


def page_preset_context():
    """Read host-owned profile identity on the page callback/UI thread only."""
    host = getattr(orca, "host", None)
    editor = getattr(getattr(getattr(host, "preset", None), "process", None), "update", None)
    if not callable(editor) or not callable(getattr(host, "preset_bundle", None)):
        return None
    bundle = host.preset_bundle()
    preset = bundle.current_process_preset()
    if "print_plugin_config_overrides" not in preset.config_keys():
        return None
    return {"process": preset.name, "printer": bundle.current_printer_preset().name,
            "pipeline": preset.config_value("slicing_pipeline_plugin")}


def pipeline_names(value):
    """Decode Orca's ConfigOptionStrings without substring matching."""
    if not isinstance(value, str):
        return []
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|[^;]+', value)
    return [json.loads(token.strip()) if token.strip().startswith('"') else token.strip()
            for token in tokens if token.strip()]


def process_pipeline_selected(capability):
    """Copy the selection from the host; never retain its preset views."""
    bundle = getattr(getattr(orca, "host", None), "preset_bundle", None)
    if not callable(bundle):
        return False  # No evidence this global lifecycle event belongs to us.
    try:
        value = bundle().current_process_preset().config_value("slicing_pipeline_plugin")
        return capability.get_name() in pipeline_names(value)
    except Exception:
        return False


def save_page_preset(capability, requested, expected_context=None, expected_config=None):
    """Use Orca's setting-change path: sidebar refresh, preset dirty, slice invalidation."""
    context = page_preset_context()
    if context is None:
        raise RuntimeError("This Orca build cannot edit process settings from a plugin tab. Use the sidebar's Plugin Configuration, or update Orca. No global defaults were changed.")
    if expected_context is not None and context != expected_context:
        raise ValueError("The active process or printer changed. Reload settings before applying edits.")
    effective = configuration(json.loads(capability.get_config() or "{}"))
    if expected_config is not None and effective != expected_config:
        raise ValueError("Settings changed in the sidebar. Reload settings before applying edits.")
    # The selection is a ConfigOptionStrings value, not a substring match.
    if capability.get_name() not in pipeline_names(context["pipeline"]):
        raise ValueError("Select Arc Overhang in the process slicing pipeline first.")
    host = orca.host
    preset = host.preset_bundle().current_process_preset()
    # ConfigOptionString exposes C-style escaped text through config_value().
    raw = preset.config_value("print_plugin_config_overrides") or ""
    decoded = re.sub(r'\\(.)', lambda m: {"n": "\n", "r": "\r"}.get(m[1], m[1]), raw)
    entries = json.loads(decoded) if decoded else []
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError("The process contains invalid plugin settings; nothing was changed.")
    # plugin.storage() is scoped by Orca to the calling plugin; its final folder is the runtime key.
    plugin_key = Path(host.plugin.storage()).name
    if not plugin_key:
        raise ValueError("Orca did not provide this plugin's identity.")
    entry = {"plugin_key": plugin_key, "capability": capability.get_name(),
             "capability_type": "slicing-pipeline", "plugin_version": VERSION, "cap_config": requested}
    entries = [item for item in entries if not (item.get("plugin_key") == plugin_key and
               item.get("capability") == capability.get_name() and item.get("capability_type", "") in ("", "slicing-pipeline"))]
    entries.append(entry)
    raw = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
    escaped = raw.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n")
    host.preset.process.update("print_plugin_config_overrides", escaped)
    capability.invalidate_preview()
    if configuration(json.loads(capability.get_config() or "{}")) != requested:
        raise RuntimeError("Orca did not activate these process settings. Check Plugin Configuration in the sidebar before slicing.")


if orca is not None:
    class ArcOverhangCapability(orca.slicing.SlicingPipelineCapabilityBase):
        def get_name(self):
            return "Arc Overhang"
        def on_load(self):
            global _pipeline_capability
            _pipeline_capability = self
        def on_unload(self):
            global _pipeline_capability
            if _pipeline_capability is self:
                _pipeline_capability = None
            self._pending_preview = None
            self._cached_slice = None
        def get_default_config(self):
            return dict(DEFAULTS)
        def has_config_ui(self):
            return True
        def get_config_ui(self):
            return config_page()
        def invalidate_preview(self):
            global _preview_generation
            _preview_generation += 1
            self._pending_preview = None
            publish_preview(None, "stale")

        _cached_slice = None

        def cache_slice(self, text, resolved):
            self._cached_slice = (text, resolved)

        def rebuild_preview(self, revision, effective):
            if revision != _preview_revision or not self._cached_slice or _preview_state != "stale":
                raise ValueError("The source slice has changed. Slice the plate again.")
            generation = _preview_generation
            text, resolved = self._cached_slice
            _, report = process_text(text, effective, resolved, lambda: generation != _preview_generation)
            if generation == _preview_generation:
                publish_preview(report, "cached")

        def disable_preview(self):
            global _preview_generation
            _preview_generation += 1
            self._pending_preview = None
            self._slice_resolved = None
            self._cached_slice = None
            if _preview_state != "disabled" or _last_report is not None:
                publish_preview(None, "disabled")

        def calculate_preview(self, path, cfg, generation, resolved):
            if not cfg["enabled"] or not process_pipeline_selected(self):
                self.disable_preview()
                return
            self._pending_preview = None
            try:
                publish_preview(None, "calculating")
                report = preview_file(path, cfg, resolved, lambda: generation != _preview_generation, self.cache_slice)
                if generation == _preview_generation:
                    publish_preview(report, "ready" if report is not None else "unavailable")
            except Cancelled:
                pass
            except PermissionError:
                if generation == _preview_generation:
                    self._pending_preview = (path, cfg, generation, resolved)
                    publish_preview({"error": "Reading Orca's slice file was not allowed. Click Allow access / retry preview, then approve Orca's file-read request. If requests were previously denied, review this plugin's read permissions in Orca's Plugins dialog."}, "permission")
            except Exception as error:
                if generation == _preview_generation:
                    publish_preview({"error": str(error)}, "failed")

        def retry_preview(self, revision):
            if not configuration(json.loads(self.get_config() or "{}"))["enabled"] or not process_pipeline_selected(self):
                self.disable_preview()
                raise ValueError("Select and enable Arc Overhang in the process slicing pipeline before retrying.")
            pending = getattr(self, "_pending_preview", None)
            if revision != _preview_revision or pending is None:
                raise ValueError("The preview changed. Refresh it before retrying.")
            path, cfg, generation, resolved = pending
            if generation != _preview_generation or cfg != configuration(json.loads(self.get_config() or "{}")):
                self.invalidate_preview()
                raise ValueError("The slice or settings changed. Slice the model again.")
            # This explicit page callback runs on Orca's UI thread. The normal read
            # audit hook can now show its modal prompt; no grants are changed here.
            self.calculate_preview(path, cfg, generation, resolved)

        def on_lifecycle_event(self, event, ctx):
            global _preview_generation
            events = getattr(orca, "LifecycleEvent", None)
            if events is None:
                return
            def is_event(name):
                return event == getattr(events, name, None)
            if not process_pipeline_selected(self):
                self.disable_preview()
                return
            try:
                raw = json.loads(self.get_config() or "{}")
                enabled = raw.get("enabled", True)
            except Exception as error:
                publish_preview({"error": str(error)}, "failed")
                return
            if not enabled:
                self.disable_preview()
                return
            if is_event("SliceStarted"):
                _preview_generation += 1
                self._pending_preview = None
                self._slice_resolved = None
                self._cached_slice = None
                publish_preview(None, "slicing")
                return
            if any(is_event(name) for name in ("NewProject", "ProjectOpened", "ProjectClosed",
                    "ObjectAdded", "ObjectDeleted", "ObjectTransformed", "ObjectChanged",
                    "PlateSelected", "PlateDeleted", "PresetSelected", "PresetSaved")):
                _preview_generation += 1
                self._pending_preview = None
                self._cached_slice = None
                publish_preview(None, "stale")
                return
            codes = getattr(orca, "LifecycleEvtCode", None)
            success = codes is not None and ctx.code == codes.Ok
            if is_event("SlicingJobComplete") and not success:
                _preview_generation += 1
                self._pending_preview = None
                self._cached_slice = None
                publish_preview(None, "cancelled")
                return
            if not is_event("GCodeExportFinished"):
                return
            self._cached_slice = None
            self._pending_preview = None
            if not success:
                publish_preview(None, "failed")
                return
            # Orca closes and renames the internal slice file before this event.
            # Its msg is the output path for successful GCodeExportFinished events.
            path = getattr(ctx, "msg", "")
            if not isinstance(path, str) or not path or "\n" in path:
                publish_preview(None, "unavailable")
                return
            generation = _preview_generation
            try:
                cfg = configuration(json.loads(self.get_config() or "{}"))
                if not cfg["enabled"]:
                    publish_preview(None, "disabled")
                    return
                self.calculate_preview(path, cfg, generation, getattr(self, "_slice_resolved", None))
            except Cancelled:
                pass
            except Exception as error:
                if generation == _preview_generation:
                    publish_preview({"error": str(error)}, "failed")

        def execute(self, ctx):
            global _last_report
            # The host invokes execute only for a selected pipeline. A disabled
            # capability must still return before process_file opens the G-code.
            try:
                raw = json.loads(self.get_config() or "{}")
                if isinstance(raw, dict) and raw.get("enabled") is False:
                    self.disable_preview()
                    return orca.ExecutionResult.skipped("Arc Overhang is disabled; G-code unchanged.")
                cfg = configuration(raw)
            except Exception as error:
                return orca.ExecutionResult.failure(orca.PluginResult.FatalError, "Arc Overhang: " + str(error))
            if ctx.step != orca.slicing.Step.psGCodePostProcess:
                if hasattr(ctx, "config_value"):
                    self._slice_resolved = {key: ctx.config_value(key) for key in CONFIG_KEYS}
                return orca.ExecutionResult.skipped("Arc Overhang runs at psGCodePostProcess.")
            try:
                resolved = {key: ctx.config_value(key) for key in CONFIG_KEYS}
                self._cached_slice = None
                report = process_file(ctx.gcode_path, cfg, resolved, ctx.cancelled)
                self._pending_preview = None
                publish_preview(dict(report))
                message = f"Arc Overhang: {report['replaced_features']} features, {report['generated_arcs']} arcs, {report['skipped_features']} skipped."
                print(message)
                return orca.ExecutionResult.success(message, json.dumps({k: v for k, v in report.items() if k != "preview"}))
            except Cancelled:
                return orca.ExecutionResult.skipped("Arc Overhang cancelled; G-code unchanged.")
            except Exception as error:
                publish_preview({"error":str(error)}, "failed")
                return orca.ExecutionResult.failure(orca.PluginResult.FatalError, "Arc Overhang: " + str(error))


    class ArcOverhangPage(orca.pages.PagesPluginCapabilityBase):
        def get_name(self):
            return "Arc Overhang"
        def get_ui(self):
            return config_page(as_tab=True)
        def on_message(self, data):
            if not isinstance(data, dict):
                return
            request_id = data.get("request_id")
            if not isinstance(request_id, int) or isinstance(request_id, bool):
                return
            try:
                capability = _pipeline_capability
                if capability is None:
                    raise RuntimeError("Arc Overhang processing is not loaded. Enable both plugin capabilities.")
                action = data.get("action")
                if action not in ("read", "save", "preview", "region", "retry_preview", "rebuild_preview"):
                    raise ValueError("Unknown request.")
                effective = configuration(json.loads(capability.get_config() or "{}"))
                previous = getattr(self, "_observed_config", None)
                snapshot = (_last_report or {}).get("preview", {}).get("settings")
                if (previous is not None and previous != effective) or (snapshot is not None and configuration(snapshot) != effective):
                    capability.invalidate_preview()
                self._observed_config = effective
                context = page_preset_context()
                if hasattr(self, "_observed_context") and self._observed_context != context:
                    capability._cached_slice = None
                    capability.invalidate_preview()
                self._observed_context = context
                if not effective["enabled"] or not process_pipeline_selected(capability):
                    capability.disable_preview()
                if action == "rebuild_preview":
                    capability.rebuild_preview((data.get("config") or {}).get("revision"), effective)
                if action == "retry_preview":
                    query = data.get("config") or {}
                    capability.retry_preview(query.get("revision"))
                if action == "region":
                    query = data.get("config") or {}
                    if query.get("revision") != _preview_revision:
                        raise ValueError("The slice changed. Loading the new preview.")
                    region_id = query.get("id")
                    regions = (_last_report or {}).get("preview", {}).get("layers", [])
                    region = next((item for item in regions if item["id"] == region_id), None)
                    if region is None:
                        raise ValueError("The selected overhang is no longer available.")
                    self.post_message({"request_id": request_id, "ok": True, "revision": _preview_revision, "region": {**region, "context": (_last_report or {}).get("preview", {}).get("contexts", {}).get(str(region["layer"]))}})
                    return
                if action == "preview":
                    previous = data.get("config") or {}
                    revision = _preview_revision
                    response = {"request_id": request_id, "ok": True, "revision": revision,
                                "state": _preview_state, "changed": previous.get("revision") != revision,
                                "config": effective, "config_context": context, "can_sync": context is not None, "can_rebuild": capability._cached_slice is not None}
                    if response["changed"]:
                        response["last_report"] = preview_catalog(_last_report)
                    self.post_message(response)
                    return
                if action == "save":
                    requested = configuration(data.get("config"))
                    if not isinstance(data.get("config"), dict):
                        raise ValueError("Settings must be a JSON object.")
                    save_page_preset(capability, requested, data.get("config_context"), data.get("base_config"))
                    self._observed_config = requested
                effective = configuration(json.loads(capability.get_config() or "{}"))
                response = {"request_id":request_id, "ok":True, "config":effective, "last_report":preview_catalog(_last_report), "revision":_preview_revision, "state":_preview_state, "config_context": context, "can_sync": context is not None, "can_rebuild": capability._cached_slice is not None}
                if action == "save":
                    response["preset_override_active"] = effective != requested
                self.post_message(response)
            except Exception as error:
                self.post_message({"request_id":request_id, "ok":False, "error":str(error)})

    @orca.plugin
    class ArcOverhangPlugin(orca.base):
        def register_capabilities(self):
            request_preview_permissions()
            orca.register_capability(ArcOverhangCapability)
            orca.register_capability(ArcOverhangPage)

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Arc Overhang for OrcaSlicer 2.5")
    parser.add_argument("gcode")
    parser.add_argument("--config", help="JSON configuration file")
    args = parser.parse_args()
    settings = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else None
    print(json.dumps(process_file(args.gcode, settings), indent=2))
