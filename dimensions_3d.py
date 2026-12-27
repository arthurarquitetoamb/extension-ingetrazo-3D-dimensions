# SPDX-License-Identifier: GPL-3.0-or-later
"""Create exportable 3D measurements from selected IngeTrazo geometry."""

from __future__ import annotations

import copy
import json
import logging
import math

from PySide6.QtGui import QColor, QMatrix4x4, QVector3D
try:
    from PySide6.QtCore import QTimer
except Exception:  # pragma: no cover - host provides it
    QTimer = None
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QColorDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)
try:
    from PySide6.QtWidgets import QFileDialog
except Exception:  # pragma: no cover - host provides it
    QFileDialog = None
try:
    from PySide6.QtWidgets import QPlainTextEdit
except Exception:  # pragma: no cover - host provides it
    QPlainTextEdit = QLineEdit

from core.group import Group
from core.history import Command
from core.layers import DEFAULT_LAYER, active_layer
from core.mesh import Edge, Face, Mesh
try:
    from tools.base import Tool, ToolContext
except Exception:  # pragma: no cover - host provides it
    try:
        from tools.base import Tool
    except Exception:
        class Tool:  # type: ignore[no-redef]
            pass
    ToolContext = object  # type: ignore[assignment]

KEY = "dimensions_3d"
COLOR = (0.05, 0.38, 0.95)
log = logging.getLogger("ingetrazo.plugins.dimensions_3d")
_LIVE_LINKS: dict[str, list[dict]] = {}
PATTERNS = (
    ("None", "none"),
    ("Rectangle", "rectangle"),
    ("Rounded rectangle", "rounded_rectangle"),
    ("Ellipse", "ellipse"),
    ("Open arrow", "open_arrow"),
    ("Closed arrow", "closed_arrow"),
    ("Open dot", "open_dot"),
    ("Closed dot", "closed_dot"),
    ("Bracket", "bracket"),
    ("Brace", "brace"),
    ("Parenthesis", "parenthesis"),
    ("Bar", "bar"),
)
_PATTERN_VALUES = {value for _label, value in PATTERNS}
# Baseline under the measure text. "none" is the historical
# drawing: the text floats above the dimension line with no
# baseline under it. "complete" seats the text above a continuous
# dimension line passing under its projection; "interrupted"
# seats the text the same way but breaks the line under the
# projection of the text, with a small clearance on each side.
BASELINES = (
    ("None (current)", "none"),
    ("Complete", "complete"),
    ("Interrupted under text", "interrupted"),
)
_BASELINE_VALUES = {value for _label, value in BASELINES}
# CAD text justification: the nine attachment points of a
# multiline text block (top/middle/bottom by left/center/
# right, as in CAD MTEXT), plus full justification, where
# every line but the last is stretched to the block width by
# distributing the extra space between its words. The
# historical drawing is middle-left: lines flush left, block
# centred vertically on its anchor, so it is the default and
# old groups without the setting keep their exact drawing.
JUSTIFICATIONS = (
    ("Top left (TL)", "top_left"),
    ("Top center (TC)", "top_center"),
    ("Top right (TR)", "top_right"),
    ("Middle left (ML)", "middle_left"),
    ("Middle center (MC)", "middle_center"),
    ("Middle right (MR)", "middle_right"),
    ("Bottom left (BL)", "bottom_left"),
    ("Bottom center (BC)", "bottom_center"),
    ("Bottom right (BR)", "bottom_right"),
    ("Justify (full)", "justify"),
)
_JUSTIFICATION_VALUES = {value for _label, value in JUSTIFICATIONS}
_JUSTIFICATION_ALIASES = {
    "tl": "top_left", "tc": "top_center", "tr": "top_right",
    "ml": "middle_left", "mc": "middle_center", "mr": "middle_right",
    "bl": "bottom_left", "bc": "bottom_center", "br": "bottom_right",
    "left": "middle_left", "center": "middle_center",
    "centre": "middle_center", "middle": "middle_center",
    "right": "middle_right", "full": "justify",
    "justified": "justify",
}


def _justification_value(value, fallback="middle_left") -> str:
    value = str(value or fallback).strip().lower().replace("-", "_").replace(" ", "_")
    value = _JUSTIFICATION_ALIASES.get(value, value)
    return value if value in _JUSTIFICATION_VALUES else fallback


DEFAULT_ARROW_ANGLE = 18.2
# Bracket, brace, parenthesis and bar embrace the leader text.
# They can form the historical start-and-end pair around the
# text, or show only the start (opening) symbol before it.
EMBRACE_MODES = (
    ("Start and end (pair)", "pair"),
    ("Start only", "start_only"),
)
_EMBRACE_MODE_VALUES = {value for _label, value in EMBRACE_MODES}


def _embrace_mode_value(value, fallback="pair") -> str:
    value = str(value or fallback).strip().lower().replace(
        "-", "_").replace(" ", "_")
    aliases = {"both": "pair", "start_and_end": "pair",
               "opening_only": "start_only", "single": "start_only"}
    value = aliases.get(value, value)
    return value if value in _EMBRACE_MODE_VALUES else fallback


# Where the leader end terminates on the text box: the eight
# perimeter points of the box, top/middle/bottom by left/
# center/right with no centre point. The box is the occupied
# box of the end pattern: the frame or embrace extremes for
# those patterns, the measured text block otherwise, with
# the underline extending the bottom side when it is drawn.
# Middle left is the panel default: on the usual approach
# from the left it is exactly where the leader already
# terminated. A group or style saved before this control
# existed carries no value, and that absence keeps the
# historical drawing exactly (approach-side middle, dot
# criterion included) until Update or Convert applies the
# panel value explicitly.
END_ANCHORS = (
    ("Top left", "top_left"),
    ("Top center", "top_center"),
    ("Top right", "top_right"),
    ("Middle left", "middle_left"),
    ("Middle right", "middle_right"),
    ("Bottom left", "bottom_left"),
    ("Bottom center", "bottom_center"),
    ("Bottom right", "bottom_right"),
)
_END_ANCHOR_VALUES = {value for _label, value in END_ANCHORS}
_END_ANCHOR_ALIASES = {
    "tl": "top_left", "tc": "top_center", "tr": "top_right",
    "ml": "middle_left", "mr": "middle_right",
    "bl": "bottom_left", "bc": "bottom_center",
    "br": "bottom_right",
}


def _end_anchor_value(value):
    """Valid end anchor, or None for absent/invalid (legacy)."""
    if value is None:
        return None
    value = str(value).strip().lower().replace(
        "-", "_").replace(" ", "_")
    value = _END_ANCHOR_ALIASES.get(value, value)
    return value if value in _END_ANCHOR_VALUES else None


def _end_anchor(options):
    return _end_anchor_value(
        (options or {}).get("leader_end_anchor"))


def _arrow_angle_value(value, fallback=DEFAULT_ARROW_ANGLE) -> float:
    """Full arrow opening angle in degrees, safely bounded."""
    try:
        angle = float(value)
    except (TypeError, ValueError):
        angle = float(fallback)
    if not math.isfinite(angle):
        angle = float(fallback)
    return min(max(angle, 1.0), 90.0)


def _justification_parts(value):
    """(vertical, horizontal) factors of an attachment point.

    Vertical: 1 top, 0 middle, -1 bottom. Horizontal: -1
    left, 0 center, 1 right. Full justification attaches
    middle-left and stretches its lines instead.
    """
    value = _justification_value(value)
    if value == "justify":
        return 0, -1
    vertical_name, horizontal_name = value.split("_", 1)
    vertical = {"top": 1, "middle": 0, "bottom": -1}[vertical_name]
    horizontal = {"left": -1, "center": 0, "right": 1}[horizontal_name]
    return vertical, horizontal


def _justification_delta(reading, side, width, height, value):
    """Shift from the historical middle-left block placement.

    The nominal placement puts the block centre where the
    middle-left attachment point is one half width to the
    left of it. Keeping that attachment point fixed, another
    mode moves the whole block so its own attachment point
    lands on the same anchor: top modes hang the block below
    the anchor, bottom modes raise it, right modes put it to
    the left of the anchor. Middle-left shifts by zero.
    """
    vertical, horizontal = _justification_parts(value)
    return (reading * (-(horizontal + 1) * width * 0.5)
            - side * (vertical * height * 0.5))
# The style plane: the annotation plane chosen in the style.
# XY is the horizontal plane (normal Z), XZ the frontal plane
# (normal Y) and YZ the side plane (normal X). Each maps to
# the matching named view basis used by the builders, so a
# dimension, leader or callout created from the style lies in
# that plane, text included.
PLANES = (
    ("XY", "xy"),
    ("XZ", "xz"),
    ("YZ", "yz"),
)
_PLANE_VALUES = {value for _label, value in PLANES}
_PLANE_VIEWS = {"xy": "top", "xz": "front", "yz": "right"}
_VIEW_PLANES = {
    "top": "xy", "bottom": "xy",
    "front": "xz", "back": "xz",
    "right": "yz", "left": "yz",
    "camera": "xy",
}


def _clean_plane(value, view=None) -> str:
    """Valid style plane, deriving it from a legacy view."""
    plane = str(value or "").strip().lower()
    if plane in _PLANE_VALUES:
        return plane
    return _VIEW_PLANES.get(str(view or "").strip().lower(), "xy")


def _view_for_plane(plane) -> str:
    """Named view basis lying in the given style plane."""
    return _PLANE_VIEWS[_clean_plane(plane)]
# A 2D dimension may carry no usable font name at all: the panel used
# to pass an empty family, which the native text builder reports as
# "the system default font" and turns into no geometry. Never depend
# on the original 2D font for converted annotations; start from a
# font that ships with Windows and fall back if it yields nothing.
SAFE_TEXT_FONTS = (
    "Segoe UI",
    "Arial",
    "Calibri",
    "Tahoma",
    "Verdana",
    "DejaVu Sans",
    "Liberation Sans",
)
_IGNORED_FONT_NAMES = {
    "",
    "default",
    "system default",
    "the system default font",
    "ms shell dlg",
    "ms shell dlg 2",
}


def _font_candidates(requested) -> list[str]:
    """Usable font families to try, safest first after any choice.

    Empty and system-default names are ignored rather than passed to
    the native builder, where they produce no 3D text geometry.
    """
    name = str(requested or "").strip().strip('"').strip("'").strip()
    candidates = []
    if name.lower() not in _IGNORED_FONT_NAMES:
        candidates.append(name)
    for safe in SAFE_TEXT_FONTS:
        if safe.lower() not in {item.lower() for item in candidates}:
            candidates.append(safe)
    return candidates


def _preferred_font(requested) -> str:
    """First usable family for a request, never empty/default."""
    return _font_candidates(requested)[0]


def _copy_point(point) -> QVector3D:
    return QVector3D(point)


def _clean_multiline_text(text) -> str:
    """Leader text with its line breaks kept, outer blanks removed."""
    lines = str(text or "").replace("\r\n", "\n").replace(
        "\r", "\n").split("\n")
    lines = [line.rstrip() for line in lines]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines).strip()


def _text_lines(text) -> list[str]:
    cleaned = _clean_multiline_text(text)
    return cleaned.split("\n") if cleaned else []


def _point_data(point) -> list[float]:
    return [float(point.x()), float(point.y()), float(point.z())]


def _stored_points(value) -> list[QVector3D]:
    points = []
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) == 3:
                try:
                    points.append(QVector3D(
                        float(item[0]), float(item[1]), float(item[2])))
                except (TypeError, ValueError):
                    continue
    return points


def _stored_vector(value) -> QVector3D:
    points = _stored_points([value])
    return points[0] if points else QVector3D(0.0, 0.0, 0.0)


def _stored_segments(value):
    segments = []
    if isinstance(value, (list, tuple)):
        for item in value:
            points = _stored_points(item)
            if len(points) == 2:
                segments.append((points[0], points[1]))
    return segments


def _unit(vector: QVector3D) -> QVector3D:
    length = vector.length()
    if length <= 1e-12:
        raise ValueError("A zero-length direction cannot define a measurement.")
    return vector / length


def _plane_frame(axis, side_hint, normal):
    """Orthonormal symbol frame lying in the annotation plane.

    ``normal`` is authoritative: it is the plane of the text
    arrow, so the origin arrow must use exactly that plane too.
    A leader segment leaving the annotation plane (an origin on
    a curved object, a moved vertex) must not roll the origin
    arrow around the leader direction. Project the axis into
    the plane and derive the width across it inside the plane;
    only the depth leaves the plane, along ``normal``.
    """
    normal = _unit(normal)
    projected = axis - normal * QVector3D.dotProduct(axis, normal)
    if projected.length() <= 1e-9:
        # Axis along the plane normal: fall back to the side
        # hint projected into the plane, then to any in-plane
        # direction, so the symbol still lies flat.
        projected = side_hint - normal * QVector3D.dotProduct(
            side_hint, normal)
    if projected.length() <= 1e-9:
        for candidate in (QVector3D(1.0, 0.0, 0.0),
                          QVector3D(0.0, 1.0, 0.0),
                          QVector3D(0.0, 0.0, 1.0)):
            projected = candidate - normal * QVector3D.dotProduct(
                candidate, normal)
            if projected.length() > 1e-9:
                break
    axis = _unit(projected)
    side = side_hint - normal * QVector3D.dotProduct(side_hint, normal)
    side = side - axis * QVector3D.dotProduct(side, axis)
    if side.length() <= 1e-9:
        side = QVector3D.crossProduct(normal, axis)
    side = _unit(side)
    return axis, side, normal


def _arrow_frame(axis, side_hint, normal, normal_to_plane):
    """Frame for one arrow, normal to the reference plane or not.

    Normal to the reference plane: the arrow lies flat in
    that plane, width across it inside the plane and depth
    along the plane normal -- how the text arrow has always
    drawn. Not normal: the arrow follows its actual leader
    segment or approach in space, so its base stays on that
    segment even when the segment leaves the reference
    plane; only its width is kept perpendicular to the
    plane normal, and its depth is then no longer the plane
    normal. Start and end arrows choose independently.
    """
    if normal_to_plane:
        return _plane_frame(axis, side_hint, normal)
    axis = _unit(axis)
    normal = _unit(normal)
    side = QVector3D.crossProduct(normal, axis)
    if side.length() <= 1e-9:
        side = side_hint - axis * QVector3D.dotProduct(side_hint, axis)
    if side.length() <= 1e-9:
        for candidate in (QVector3D(1.0, 0.0, 0.0),
                          QVector3D(0.0, 1.0, 0.0),
                          QVector3D(0.0, 0.0, 1.0)):
            side = candidate - axis * QVector3D.dotProduct(
                candidate, axis)
            if side.length() > 1e-9:
                break
    side = _unit(side)
    depth = _unit(QVector3D.crossProduct(axis, side))
    return axis, side, depth


def _point(matrix: QMatrix4x4, value) -> QVector3D:
    return matrix.map(_copy_point(value))


def _identity() -> QMatrix4x4:
    return QMatrix4x4()


def _walk_group(group: Group, path=(), matrix=None):
    matrix = QMatrix4x4(matrix) if matrix is not None else _identity()
    if group.xform is not None:
        matrix = matrix * group.xform
    current_path = (*path, group.uid)
    yield group, current_path, matrix
    for child in group.children or ():
        yield from _walk_group(child, current_path, matrix)


def _mesh_locations(scene) -> list[dict]:
    locations = []
    seen = set()
    edit_group = getattr(scene, "edit_group", None)
    for root_name in ("loose", "scene"):
        mesh = getattr(scene, "loose_mesh" if root_name == "loose" else "mesh", None)
        if root_name == "scene" and edit_group is not None \
                and mesh is getattr(edit_group, "mesh", None):
            continue
        if mesh is not None and id(mesh) not in seen:
            seen.add(id(mesh))
            locations.append({
                "mesh": mesh,
                "root": root_name,
                "path": [],
                "matrix": _identity(),
            })
    for group in scene.groups:
        for placed, path, matrix in _walk_group(group):
            locations.append({
                "mesh": placed.mesh,
                "root": "groups",
                "path": list(path),
                "matrix": matrix,
            })
    return locations


def _group_locations(scene):
    def walk(container, parent_path=()):
        for index, group in enumerate(list(container)):
            path = (*parent_path, group.uid)
            yield group, container, index, list(path)
            yield from walk(group.children or [], path)

    yield from walk(scene.groups)


def _find_group_path(scene, path: list[str]):
    container = scene.groups
    groups = []
    matrix = _identity()
    found = None
    for uid in path:
        found = next((group for group in container if group.uid == uid), None)
        if found is None:
            raise ValueError("A source group for a 3D measurement no longer exists.")
        groups.append(found)
        if found.xform is not None:
            matrix = matrix * found.xform
        container = found.children or []
    if found is None:
        raise ValueError("A 3D measurement has no source group.")
    return found, groups, matrix


def _reference_for_item(scene, kind: str, item) -> dict:
    matches = []
    for location in _mesh_locations(scene):
        values = location["mesh"].edges if kind == "edge" else location["mesh"].faces
        try:
            index = values.index(item)
        except ValueError:
            continue
        matches.append((location, index))
    if len(matches) != 1:
        if not matches:
            raise ValueError("Could not locate selected geometry in the document.")
        raise ValueError(
            "The selected geometry belongs to multiple component placements. "
            "Edit or make the component unique before measuring it."
        )
    location, index = matches[0]
    mesh = location["mesh"]
    reference = {
        "kind": kind,
        "root": location["root"],
        "path": location["path"],
        "index": index,
        "topology": {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "faces": len(mesh.faces),
        },
    }
    if kind == "face":
        reference["loop_size"] = len(item.loop)
        reference["hole_count"] = len(item.hole_loops)
    return reference


def _resolve_reference(scene, reference: dict, live=None) -> dict:
    kind = reference.get("kind")
    if kind == "solid":
        group, groups, matrix = _find_group_path(scene, reference.get("path", []))
        return {
            "reference": reference,
            "item": group,
            "groups": groups,
            "matrix": matrix,
            "live": live,
        }

    if kind not in {"edge", "face"}:
        raise ValueError("A 3D measurement contains an unknown source type.")
    path = reference.get("path", [])
    if path:
        _group, groups, matrix = _find_group_path(scene, path)
        mesh = groups[-1].mesh
    else:
        groups = []
        matrix = _identity()
        root_name = reference.get("root", "scene")
        mesh = getattr(scene, "loose_mesh" if root_name == "loose" else "mesh", None)
        if mesh is None:
            raise ValueError("The source mesh for a 3D measurement no longer exists.")

    collection = mesh.edges if kind == "edge" else mesh.faces
    item = None
    if live is not None and live.get("mesh") is mesh:
        candidate = live.get("item")
        if candidate in collection:
            item = candidate
        elif candidate is not None:
            raise ValueError(
                "The measured edge or face was replaced by a geometry edit. "
                "Recreate its 3D measurement from the current selection."
            )
    if item is None:
        topology = reference.get("topology")
        current_topology = {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "faces": len(mesh.faces),
        }
        if topology is not None and topology != current_topology:
            raise ValueError(
                "The source mesh topology has changed since this measurement "
                "was saved. Recreate the 3D measurement from the current selection."
            )
        index = reference.get("index")
        if not isinstance(index, int) or index < 0 or index >= len(collection):
            raise ValueError(
                "A measured edge or face no longer exists. Recreate its 3D measurement."
            )
        item = collection[index]
        if kind == "face" and (
            len(item.loop) != reference.get("loop_size")
            or len(item.hole_loops) != reference.get("hole_count")
        ):
            raise ValueError(
                "The measured face topology changed. Recreate its 3D measurement."
            )
    return {
        "reference": reference,
        "item": item,
        "mesh": mesh,
        "groups": groups,
        "matrix": matrix,
        "live": live,
    }


def _selected_sources(scene) -> tuple[str, list[dict]]:
    selection = list(scene.selection)
    if not selection:
        raise ValueError("Select edges, faces, or solid groups first.")

    if all(isinstance(item, Edge) for item in selection):
        kind = "edge"
    elif all(isinstance(item, Face) for item in selection):
        kind = "face"
    elif all(isinstance(item, Group) for item in selection):
        kind = "solid"
    else:
        raise ValueError(
            "Select only edges, only faces, or only solid groups at a time."
        )

    sources = []
    seen = set()
    for item in selection:
        if id(item) in seen:
            continue
        seen.add(id(item))
        if kind == "solid":
            matches = [
                (group, path)
                for group, _container, _index, path in _group_locations(scene)
                if group is item
            ]
            if len(matches) != 1:
                raise ValueError("Could not locate a selected group in the document.")
            _group, path = matches[0]
            reference = {"kind": "solid", "path": path}
            live = {"item": item}
        else:
            reference = _reference_for_item(scene, kind, item)
            live = {
                "item": item,
                "mesh": next(
                    location["mesh"]
                    for location in _mesh_locations(scene)
                    if location["path"] == reference["path"]
                    and location["root"] == reference["root"]
                    and item in (
                        location["mesh"].edges
                        if kind == "edge"
                        else location["mesh"].faces
                    )
                ),
            }
        sources.append({"reference": reference, "live": live})
    return kind, sources


def _world_triangles(face: Face, matrix: QMatrix4x4):
    return [
        tuple(_point(matrix, point) for point in triangle)
        for triangle in face.triangulate()
    ]


def _world_face_geometry(
    face: Face, matrix: QMatrix4x4
) -> tuple[float, QVector3D, QVector3D] | None:
    area = 0.0
    weighted_center = QVector3D()
    normal_sum = QVector3D()
    for a, b, c in _world_triangles(face, matrix):
        triangle_normal = QVector3D.crossProduct(b - a, c - a)
        triangle_area = triangle_normal.length() * 0.5
        area += triangle_area
        weighted_center += (a + b + c) * (triangle_area / 3.0)
        normal_sum += triangle_normal * 0.5
    if area <= 1e-12 or normal_sum.length() <= 1e-12:
        return None
    return area, weighted_center / area, _unit(normal_sum)


def _face_measure(source: dict) -> tuple[float, QVector3D]:
    geometry = _world_face_geometry(source["item"], source["matrix"])
    if geometry is None:
        raise ValueError("A selected face has zero area.")
    area, center, _normal = geometry
    return area, center


def _visible_face_center(
    faces: list[dict],
    view_basis: tuple[QVector3D, QVector3D, QVector3D],
) -> QVector3D:
    if not faces:
        raise ValueError("No solid face is available for the volume leader line.")
    normal = view_basis[2]
    return max(
        faces,
        key=lambda face: (
            abs(QVector3D.dotProduct(face["normal"], normal)),
            QVector3D.dotProduct(face["center"], normal),
        ),
    )["center"]


def _mesh_world_volume(mesh: Mesh, matrix: QMatrix4x4) -> float | None:
    boundary = [face for face in mesh.faces if not face.interior]
    if not boundary:
        return None
    for edge in mesh.edges:
        incident = [face for face in edge.faces if not face.interior]
        if incident and len(incident) != 2:
            return None

    pending = set(boundary)
    total = 0.0
    while pending:
        seed = pending.pop()
        component = [seed]
        stack = [seed]
        while stack:
            face = stack.pop()
            loops = (face.loop, *face.hole_loops)
            for vertex in (vertex for loop in loops for vertex in loop):
                for edge in vertex.edges:
                    for neighbor in edge.faces:
                        if neighbor in pending and not neighbor.interior:
                            pending.remove(neighbor)
                            component.append(neighbor)
                            stack.append(neighbor)
        origin = _point(matrix, component[0].vertices[0])
        signed = 0.0
        for face in component:
            for a, b, c in _world_triangles(face, matrix):
                a, b, c = a - origin, b - origin, c - origin
                signed += QVector3D.dotProduct(
                    a, QVector3D.crossProduct(b, c)
                ) / 6.0
        total += abs(signed)
    return total


def _solid_measure(
    source: dict,
) -> tuple[float, QVector3D, list[dict]]:
    root = source["item"]
    base_path = source["groups"]
    total_volume = 0.0
    points = []
    visible_faces = []

    def visit(group: Group, parent_matrix: QMatrix4x4):
        matrix = QMatrix4x4(parent_matrix)
        if group.xform is not None:
            matrix = matrix * group.xform
        if group.mesh.faces and group.mesh.edges:
            volume = _mesh_world_volume(group.mesh, matrix)
            if volume is not None and volume > 1e-12:
                points.extend(_point(matrix, vertex.position)
                              for vertex in group.mesh.vertices)
                for face in group.mesh.faces:
                    if face.interior:
                        continue
                    geometry = _world_face_geometry(face, matrix)
                    if geometry is not None:
                        area, center, normal = geometry
                        visible_faces.append(
                            {"area": area, "center": center, "normal": normal}
                        )
                yield volume
        for child in group.children or ():
            yield from visit(child, matrix)

    parent_matrix = _identity()
    for group in base_path[:-1]:
        if group.xform is not None:
            parent_matrix = parent_matrix * group.xform
    total_volume = sum(visit(root, parent_matrix))
    if total_volume <= 1e-12 or not points:
        raise ValueError(
            f"Group '{root.name}' contains no closed solid mesh to measure."
        )
    center = sum(points, QVector3D()) / len(points)
    return total_volume, center, visible_faces


def _edge_reference_center(source: dict) -> QVector3D | None:
    """Centroid of the object/face an edge belongs to.

    The offset sign is read against this center, never against
    the view up direction alone: a positive offset must leave
    the object on every edge, including the upper edges of a
    hexagon, where view-up displacement points at the centroid.
    A single incident face contributes its own centroid; a
    solid edge uses the connected component centroid; loose
    linework uses the centroid of its connected edges. An
    isolated edge has no object, so it returns None and the
    caller keeps the historical side.
    """
    item = source["item"]
    matrix = source["matrix"]
    mesh = source.get("mesh")

    def key(point):
        return (round(point.x(), 9), round(point.y(), 9),
                round(point.z(), 9))

    def vertex_point(vertex):
        return _point(matrix, getattr(vertex, "position", vertex))

    try:
        incident = [
            face for face in (getattr(item, "faces", None) or ())
            if not getattr(face, "interior", False)
        ]
        if len(incident) == 1:
            geometry = _world_face_geometry(incident[0], matrix)
            if geometry is not None:
                return geometry[1]
        if incident:
            visited = set()
            stack = list(incident)
            points = {}
            while stack:
                face = stack.pop()
                if id(face) in visited:
                    continue
                visited.add(id(face))
                for vertex in getattr(face, "loop", ()) or ():
                    point = vertex_point(vertex)
                    points[key(point)] = point
                    for edge in getattr(vertex, "edges", None) or ():
                        for neighbor in (
                                getattr(edge, "faces", None) or ()):
                            if id(neighbor) not in visited and not getattr(
                                    neighbor, "interior", False):
                                stack.append(neighbor)
            if len(points) >= 3:
                return sum(points.values(), QVector3D()) / len(points)
        edges = list(getattr(mesh, "edges", None) or ())
        if edges and item in edges:
            visited = set()
            stack = [item]
            points = {}
            while stack:
                edge = stack.pop()
                if id(edge) in visited:
                    continue
                visited.add(id(edge))
                ends = [_point(matrix, edge.a), _point(matrix, edge.b)]
                for point in ends:
                    points[key(point)] = point
                end_keys = {key(point) for point in ends}
                for other in edges:
                    if id(other) in visited:
                        continue
                    other_keys = {
                        key(_point(matrix, other.a)),
                        key(_point(matrix, other.b)),
                    }
                    if end_keys & other_keys:
                        stack.append(other)
            if len(points) >= 3:
                return sum(points.values(), QVector3D()) / len(points)
        vertices = list(getattr(mesh, "vertices", None) or ())
        if len(vertices) >= 3:
            points = [vertex_point(vertex) for vertex in vertices]
            return sum(points, QVector3D()) / len(points)
    except Exception:
        return None
    return None


def _measure(source: dict, kind: str) -> dict:
    item = source["item"]
    matrix = source["matrix"]
    if kind == "edge":
        a = _point(matrix, item.a)
        b = _point(matrix, item.b)
        value = (b - a).length()
        if value <= 1e-12:
            raise ValueError("A selected edge has zero length.")
        return {
            "value": value,
            "center": (a + b) * 0.5,
            "a": a,
            "b": b,
            "reference_center": _edge_reference_center(source),
        }
    if kind == "face":
        value, center = _face_measure(source)
        return {"value": value, "center": center}
    value, center, visible_faces = _solid_measure(source)
    return {
        "value": value,
        "center": center,
        "visible_faces": visible_faces,
    }


def _group_world_geometry(source: dict) -> tuple[list[QVector3D], list[dict]]:
    root = source["item"]
    groups = source["groups"]
    points = []
    faces = []

    def visit(group: Group, parent_matrix: QMatrix4x4) -> None:
        matrix = QMatrix4x4(parent_matrix)
        if group.xform is not None:
            matrix = matrix * group.xform
        points.extend(
            _point(matrix, vertex.position) for vertex in group.mesh.vertices
        )
        for face in group.mesh.faces:
            if face.interior:
                continue
            geometry = _world_face_geometry(face, matrix)
            if geometry is not None:
                area, center, normal = geometry
                faces.append({"area": area, "center": center, "normal": normal})
        for child in group.children or ():
            visit(child, matrix)

    parent_matrix = _identity()
    for group in groups[:-1]:
        if group.xform is not None:
            parent_matrix = parent_matrix * group.xform
    visit(root, parent_matrix)
    if not points:
        raise ValueError(f"Group '{root.name}' contains no geometry to annotate.")
    return points, faces


def _outside_label_position(
    points: list[QVector3D],
    view_basis: tuple[QVector3D, QVector3D, QVector3D],
    offset: float,
    text_height: float,
    extrusion: float,
    reference_anchor: QVector3D | None = None,
    legacy: bool = False,
) -> tuple[QVector3D, QVector3D]:
    """Label position for a callout, by the offset sign convention.

    A positive offset puts the label outside the object, past its
    lower edge in the view; a negative offset puts it inside the
    object, above that same edge by the offset magnitude. This is
    the opposite displacement of the earlier convention, matching
    the edge dimension, point label and solid leader below.

    The offset displacement lies inside the reference plane: the
    label keeps the reference anchor depth along the plane normal
    and moves only along the plane up axis. It never gains a
    differentiated height out of that plane. The legacy form is
    retained only to recognize an untouched stored callout end
    created with the old front-depth plus normal-clearance lift.
    """
    _right, up, normal = view_basis
    anchor = min(
        points,
        key=lambda point: QVector3D.dotProduct(point, up),
    )
    clearance = max(abs(offset), text_height * 0.25, extrusion)
    if legacy:
        front_depth = max(
            QVector3D.dotProduct(point, normal) for point in points)
        anchor_on_front = anchor + normal * (
            front_depth - QVector3D.dotProduct(anchor, normal)
        )
        text_base = anchor_on_front + normal * clearance
        plane_anchor = anchor_on_front
    else:
        plane_anchor = (
            reference_anchor if reference_anchor is not None else anchor)
        # Preserve the historical in-plane coordinates of the
        # bounds anchor, projected along the normal into the
        # reference plane through the reference anchor.
        text_base = anchor + normal * QVector3D.dotProduct(
            plane_anchor - anchor, normal)
    if offset >= 0.0:
        # Outside: below the lower edge, clear of the object.
        text_base -= up * (clearance + text_height)
    else:
        # Inside: above the lower edge by the offset magnitude,
        # so the text sits over the object instead of outside it.
        text_base += up * abs(offset)
    return plane_anchor, text_base


def _set_face_color(face, color: tuple[float, float, float] | None) -> None:
    if color is None:
        face.attrs.pop("color", None)
    else:
        face.attrs["color"] = list(color)
    face.attrs["back"] = True


def _clean_rgb(raw, fallback=(1.0, 1.0, 1.0)):
    """Normalize a stored/picked RGB color to floats in 0..1.

    Accepts 0..1 or 0..255 triples, a #rrggbb string, or a
    QColor-like object, so a color chosen in the picker is
    recognized however it was stored in the group or style.
    """
    try:
        if raw is None:
            return tuple(fallback)
        if isinstance(raw, str):
            text = raw.strip().lstrip("#")
            if len(text) == 6:
                return tuple(
                    int(text[i:i + 2], 16) / 255.0
                    for i in (0, 2, 4))
            parts = [float(part) for part in
                     text.replace(";", ",").split(",") if part.strip()]
            raw = parts
        elif all(hasattr(raw, name) for name in
                 ("redF", "greenF", "blueF")):
            raw = (raw.redF(), raw.greenF(), raw.blueF())
        values = [float(channel) for channel in list(raw)[:3]]
        if len(values) != 3:
            return tuple(fallback)
        if any(channel > 1.0 for channel in values):
            values = [channel / 255.0 for channel in values]
        return tuple(max(0.0, min(1.0, channel))
                     for channel in values)
    except Exception:
        return tuple(fallback)


def _add_face(mesh: Mesh, points,
              color: tuple[float, float, float] | None) -> None:
    face = mesh.add_face(points)
    _set_face_color(face, color)


def _add_box_beam(mesh: Mesh, start: QVector3D, end: QVector3D,
                  width: float,
                  color: tuple[float, float, float] | None,
                  height: float | None = None,
                  side_hint: QVector3D | None = None,
                  normal_hint: QVector3D | None = None) -> None:
    """Add an exportable rectangular beam.

    Width is measured in the annotation plane and height is the
    solid depth normal to that plane, so a converted line remains
    visible and measurable in a 3D viewer instead of being a
    zero-thickness edge.
    """
    axis_vector = end - start
    depth = width if height is None else height
    if axis_vector.length() <= 1e-9 or width <= 0.0 or depth <= 0.0:
        return
    axis = _unit(axis_vector)
    side_vector = None
    if side_hint is not None:
        candidate = side_hint - axis * QVector3D.dotProduct(side_hint, axis)
        if candidate.length() > 1e-8:
            side_vector = candidate
    if side_vector is None and normal_hint is not None:
        candidate = QVector3D.crossProduct(normal_hint, axis)
        if candidate.length() > 1e-8:
            side_vector = candidate
    if side_vector is None:
        up = QVector3D(0.0, 0.0, 1.0)
        side_vector = up - axis * QVector3D.dotProduct(up, axis)
        if side_vector.length() <= 1e-8:
            up = QVector3D(0.0, 1.0, 0.0)
            side_vector = up - axis * QVector3D.dotProduct(up, axis)
    side = _unit(side_vector)
    normal = _unit(QVector3D.crossProduct(axis, side))
    if normal_hint is not None and QVector3D.dotProduct(normal, normal_hint) < 0:
        side = -side
        normal = -normal
    half_side = side * (width * 0.5)
    half_depth = normal * (depth * 0.5)
    center = (start + end) * 0.5
    half_length = axis_vector * 0.5
    points = [
        center - half_length - half_side - half_depth,
        center + half_length - half_side - half_depth,
        center + half_length + half_side - half_depth,
        center - half_length + half_side - half_depth,
        center - half_length - half_side + half_depth,
        center + half_length - half_side + half_depth,
        center + half_length + half_side + half_depth,
        center - half_length + half_side + half_depth,
    ]
    for loop in (
        (4, 5, 6, 7),
        (0, 3, 2, 1),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ):
        _add_face(mesh, [points[index] for index in loop], color)


def _callout_curve_points(
    start: QVector3D,
    end: QVector3D,
    style: str,
    view_basis: tuple[QVector3D, QVector3D, QVector3D],
    text_height: float,
) -> list[QVector3D]:
    delta = end - start
    length = delta.length()
    if length <= 1e-9 or style == "straight":
        return [start, end]

    right, up, normal = view_basis
    screen_delta = (
        right * QVector3D.dotProduct(delta, right)
        + up * QVector3D.dotProduct(delta, up)
    )
    if screen_delta.length() <= 1e-9:
        perpendicular = right
    else:
        perpendicular = _unit(
            QVector3D.crossProduct(normal, screen_delta)
        )
    bulge = min(length * 0.25, max(text_height * 1.5, length * 0.1))

    if style == "oblique":
        knee = start + delta * 0.65 + perpendicular * bulge
        return [start, knee, end]

    sign = -1.0 if style in {"concave", "concave-convex"} else 1.0
    steps = 20
    points = []
    if style in {"convex", "concave"}:
        control = (start + end) * 0.5 + perpendicular * (sign * bulge)
        for index in range(steps + 1):
            t = index / steps
            inverse = 1.0 - t
            points.append(
                start * (inverse * inverse)
                + control * (2.0 * inverse * t)
                + end * (t * t)
            )
        return points

    first_control = start + delta * (1.0 / 3.0) \
        + perpendicular * (sign * bulge)
    second_control = start + delta * (2.0 / 3.0) \
        - perpendicular * (sign * bulge)
    for index in range(steps + 1):
        t = index / steps
        inverse = 1.0 - t
        points.append(
            start * (inverse ** 3)
            + first_control * (3.0 * inverse * inverse * t)
            + second_control * (3.0 * inverse * t * t)
            + end * (t ** 3)
        )
    return points


def _add_callout_line(
    mesh: Mesh,
    start: QVector3D,
    end: QVector3D,
    style: str,
    view_basis: tuple[QVector3D, QVector3D, QVector3D],
    text_height: float,
    line_width: float,
    color: tuple[float, float, float] | None,
    line_height: float | None = None,
) -> None:
    points = _callout_curve_points(
        start, end, style, view_basis, text_height
    )
    for first, second in zip(points, points[1:]):
        _add_box_beam(mesh, first, second, line_width, color,
                      line_height, view_basis[1], view_basis[2])


def _add_arrow(mesh: Mesh, tip: QVector3D, direction: QVector3D,
               side: QVector3D, normal: QVector3D, size: float,
               style: str, line_width: float,
               color: tuple[float, float, float] | None,
               arrow_angle: float = DEFAULT_ARROW_ANGLE) -> None:
    if size <= 1e-9:
        return
    if style == "point":
        radius = size * 0.18
        top = tip + normal * radius
        bottom = tip - normal * radius
        left = tip + side * radius
        right = tip - side * radius
        front = tip + direction * radius
        back = tip - direction * radius
        for loop in (
            (top, front, left), (top, right, front),
            (top, back, right), (top, left, back),
            (bottom, left, front), (bottom, front, right),
            (bottom, right, back), (bottom, back, left),
        ):
            _add_face(mesh, list(loop), color)
        return
    if style == "oblique":
        slash = _unit(direction + side)
        half_length = size * 0.35
        _add_box_beam(
            mesh, tip - slash * half_length, tip + slash * half_length,
            line_width, color,
        )
        return
    base = tip + direction * size
    half = side * (size * math.tan(
        math.radians(_arrow_angle_value(arrow_angle) * 0.5)))
    if style == "open":
        _add_box_beam(mesh, tip, base + half, line_width, color)
        _add_box_beam(mesh, tip, base - half, line_width, color)
        return
    depth = normal * (size * 0.08)
    front_tip = tip + depth
    front_left = base + half + depth
    front_right = base - half + depth
    back_tip = tip - depth
    back_left = base + half - depth
    back_right = base - half - depth
    for loop in (
        (front_tip, front_left, front_right),
        (back_tip, back_right, back_left),
        (front_tip, back_tip, back_left, front_left),
        (front_left, back_left, back_right, front_right),
        (front_right, back_right, back_tip, front_tip),
    ):
        _add_face(mesh, list(loop), color)


def _pattern_value(value, fallback="none") -> str:
    value = str(value or fallback)
    aliases = {
        "open": "open_arrow", "closed": "closed_arrow",
        "point": "closed_dot", "dot": "closed_dot",
        "circle": "ellipse", "rect": "rectangle",
        "rounded": "rounded_rectangle", "fillet": "rounded_rectangle",
        "slash": "bar", "vertical_bar": "bar",
    }
    value = aliases.get(value, value)
    return value if value in _PATTERN_VALUES else fallback


def _baseline_value(value, fallback="none") -> str:
    value = str(value or fallback).strip().lower()
    return value if value in _BASELINE_VALUES else fallback


BASELINE_TEXT_CLEARANCE_RATIO = 0.12


def _text_block_height(label, height):
    lines = _text_lines(label)
    if not lines:
        return float(height)
    return float(height) + (len(lines) - 1) * float(height) * 1.25


def _seated_text_center(midpoint, up_ref, glyph_up, height,
                        line_width, label="",
                        justification="middle_left",
                        extra_clearance=0.0):
    """Nominal centre with the whole text block above the baseline.

    The returned point is the nominal centre consumed by
    _add_justified_text, not the final block centre: the CAD
    justification shift is undone here so every justification
    mode leaves the actual block bottom the same clearance
    above the top edge of the baseline beam. Seating only the
    nominal centre on the line put half the block below it,
    which is why the complete baseline crossed the text.
    """
    block_height = _text_block_height(label, height)
    vertical, _horizontal = _justification_parts(justification)
    clearance = (float(height) * BASELINE_TEXT_CLEARANCE_RATIO
                 + max(0.0, float(extra_clearance or 0.0)))
    lift = (float(line_width) * 0.5 + clearance
            + block_height * 0.5
            + QVector3D.dotProduct(glyph_up, up_ref)
            * vertical * block_height * 0.5)
    return midpoint + up_ref * lift


def _add_baseline_beams(mesh, a, b, direction, side, normal, mode,
                        label_width, height, line_width, line_height,
                        color, gap_center=None):
    """Dimension-line beams for a baseline mode.

    Complete draws one beam from a to b, passing under the
    projection of the measure text. Interrupted (and the
    historical none drawing) stop the beams at the projection
    of the text plus a clearance on each side.
    """
    if mode == "complete":
        _add_box_beam(mesh, a, b, line_width, color,
                      line_height, side, normal)
        return
    span = (b - a).length()
    gap = label_width * 0.5 + height * 0.12
    gap = min(gap, span * 0.48)
    midpoint = gap_center if gap_center is not None else (a + b) * 0.5
    _add_box_beam(mesh, a, midpoint - direction * gap, line_width,
                  color, line_height, side, normal)
    _add_box_beam(mesh, midpoint + direction * gap, b, line_width,
                  color, line_height, side, normal)


def _add_prism(mesh, points, normal, depth, color, holes=None):
    """Extrude a planar polygon (optionally with holes) into a solid."""
    if len(points) < 3 or depth <= 0:
        return
    normal = _unit(normal)
    half = normal * (depth * 0.5)
    front = [point + half for point in points]
    back = [point - half for point in points]
    front_holes = [[point + half for point in hole] for hole in (holes or [])]
    back_holes = [[point - half for point in hole] for hole in (holes or [])]
    face = mesh.add_face(front, hole_loops=front_holes or None)
    _set_face_color(face, color)
    face = mesh.add_face(list(reversed(back)),
                         hole_loops=[list(reversed(hole)) for hole in back_holes] or None)
    _set_face_color(face, color)
    loops = [(front, back)] + list(zip(front_holes, back_holes))
    for front_loop, back_loop in loops:
        for index, point in enumerate(front_loop):
            nxt = (index + 1) % len(front_loop)
            _add_face(mesh, [back_loop[index], back_loop[nxt],
                             front_loop[nxt], front_loop[index]], color)


FRAME_PATTERNS = {"rectangle", "rounded_rectangle", "ellipse"}
EMBRACE_PATTERNS = {"brace", "bracket", "parenthesis", "bar"}


def _symbol_layout(pattern, text_width, text_height,
                   margin_ratio=0.60, symbol_scale=1.0,
                   text_block_height=None, frame_line_width=None,
                   arrow_angle=DEFAULT_ARROW_ANGLE,
                   embrace_mode="pair"):
    """Size a symbol from the measured text box it must fit.

    Frames contain the text: height is text height plus two margins,
    width is measured text width plus two margins (the ellipse is
    widened so the text fits its inner chord). Embrace symbols pair
    around the text at that same box height, or show only the start
    symbol before it. Arrows and dots contain
    nothing and scale from text height alone. Symbol scale multiplies
    the symbol, never the text.
    """
    pattern = _pattern_value(pattern)
    height = max(float(text_height), 1e-9)
    # Symbol scale grows the margin and the glyph, never the text
    # itself, so a frame or embrace can never shrink below the
    # measured text it has to contain.
    margin = max(0.0, float(margin_ratio)) * height
    scale = min(max(float(symbol_scale), 0.05), 10.0)
    margin *= scale
    # Frame stroke is outside the clearance: the box grows by
    # the stroke on every side, so a thicker frame line never
    # eats the gap and the text never touches the frame.
    frame_stroke = max(0.0, float(frame_line_width or 0.0))
    # A multiline leader text is one measured block: frames and
    # embrace pairs grow to the whole block height, while arrows
    # and dots keep scaling from the single text height.
    content_height = max(height, float(text_block_height or height))
    box_height = content_height + 2.0 * (margin + frame_stroke)
    layout = {"pattern": pattern, "margin": margin, "scale": scale,
              "box_height": box_height,
              "content_height": content_height,
              "width": 0.0, "height": box_height,
              "glyph_width": 0.0, "radius": 0.0, "total_width": 0.0,
              "frame_stroke": frame_stroke, "clearance": margin}
    if pattern == "rectangle" or pattern == "rounded_rectangle":
        width = max(float(text_width), height * 0.8) + 2.0 * (margin + frame_stroke)
        layout.update(width=width, total_width=width,
                      radius=min(box_height * 0.30, width * 0.5)
                      if pattern == "rounded_rectangle" else 0.0)
    elif pattern == "ellipse":
        # Half-chord at cap height (about 0.7 of text height, the
        # glyphs do not fill the corners of the text box) must clear
        # half the text plus margin. Using the full text height here
        # made the ellipse explode in width as margin approached 0.
        ratio = min((content_height * 0.35)
                    / max(box_height * 0.5, 1e-9), 0.999)
        chord_half = (max(float(text_width), 0.0) * 0.5 + margin + frame_stroke) / math.sqrt(
            max(1.0 - ratio * ratio, 1e-9))
        width = max(1.4 * float(text_width) + 2.0 * (margin + frame_stroke),
                    2.0 * chord_half, height)
        layout.update(width=width, total_width=width)
    elif pattern in EMBRACE_PATTERNS:
        glyph = height * scale * (0.28 if pattern in {"bracket", "bar"}
                                  else 0.42)
        mode = _embrace_mode_value(embrace_mode)
        clearance = margin + frame_stroke
        # Start only still keeps the same clearance after the
        # text as the pair keeps before the closing glyph, so
        # the text (and its fill) never ends flush with the
        # occupied width and overflows it.
        total = (glyph + float(text_width) + 2.0 * clearance
                 if mode == "start_only" else
                 2.0 * glyph + float(text_width) + 2.0 * clearance)
        layout.update(glyph_width=glyph, width=glyph,
                      total_width=total, embrace_mode=mode,
                      clearance=clearance)
    elif pattern in {"open_arrow", "closed_arrow"}:
        # Length stays 2.5 text heights; the full opening
        # angle sets the base width. At the historical
        # 18.2 degrees this is the previous 0.8-height width.
        length = 2.5 * height * scale
        opening = _arrow_angle_value(arrow_angle)
        layout.update(
            width=length,
            height=2.0 * length * math.tan(
                math.radians(opening * 0.5)),
            total_width=length, arrow_angle=opening)
    elif pattern in {"open_dot", "closed_dot"}:
        diameter = 0.6 * height * scale
        layout.update(width=diameter, height=diameter,
                      total_width=diameter)
    return layout


def _frame_loop(center, axis, side, width, height, pattern, radius):
    if pattern == "ellipse":
        return [center + axis * (math.cos(i * 2 * math.pi / 36) * width * 0.5)
                + side * (math.sin(i * 2 * math.pi / 36) * height * 0.5)
                for i in range(36)]
    if pattern == "rounded_rectangle" and radius > 1e-9:
        points = []
        for cx, cy, start in ((width/2-radius, height/2-radius, 0),
                              (-width/2+radius, height/2-radius, 90),
                              (-width/2+radius, -height/2+radius, 180),
                              (width/2-radius, -height/2+radius, 270)):
            for step in range(7):
                angle = math.radians(start + step * 15)
                points.append(center + axis * (cx + math.cos(angle) * radius)
                              + side * (cy + math.sin(angle) * radius))
        return points
    return [center + axis * (width * 0.5) + side * (height * 0.5),
            center - axis * (width * 0.5) + side * (height * 0.5),
            center - axis * (width * 0.5) - side * (height * 0.5),
            center + axis * (width * 0.5) - side * (height * 0.5)]



def _embrace_glyph_points(pattern, glyph, height, sign):
    """Centreline points of an embrace glyph, top to bottom.

    Coordinates are relative to the glyph centre: x along the
    reading axis, y along the side axis. The same points draw
    the glyph and clip its frame fill, so the fill edge is the
    pattern shape itself, never a rectangle over it.
    """
    if pattern == "bar":
        return [(0.0, height * 0.5), (0.0, -height * 0.5)]
    if pattern == "bracket":
        # The spine is the boundary the fill is clipped by;
        # the arms run inward along the top and bottom edges.
        x = sign * glyph * 0.5
        return [(x, height * 0.5), (x, -height * 0.5)]
    if pattern == "parenthesis":
        points = []
        for index in range(17):
            angle = math.pi / 2 - index * math.pi / 16
            x = (sign * glyph * 0.5
                 - sign * glyph * (1.0 - math.cos(angle)))
            points.append((x, height * 0.5 * math.sin(angle)))
        return points
    # Brace: a smooth sampled curve, not a kinked polyline:
    # Catmull-Rom through denser controls keeps the ends
    # toward the text and the centre point on the outer side.
    controls = ((0.50, 1.00), (0.30, 0.95), (0.04, 0.80),
                (-0.06, 0.58), (-0.16, 0.34),
                (-0.36, 0.13), (-0.50, 0.00),
                (-0.36, -0.13), (-0.16, -0.34),
                (-0.06, -0.58), (0.04, -0.80),
                (0.30, -0.95), (0.50, -1.00))
    sampled = []
    extended = (controls[0],) + controls + (controls[-1],)
    for index in range(len(controls) - 1):
        p0, p1, p2, p3 = extended[index:index + 4]
        for step in range(5):
            t = step / 5.0
            t2, t3 = t * t, t * t * t
            along = 0.5 * (
                2.0 * p1[0]
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0]
                   + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0]
                   - 3.0 * p2[0] + p3[0]) * t3)
            across = 0.5 * (
                2.0 * p1[1]
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1]
                   + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1]
                   - 3.0 * p2[1] + p3[1]) * t3)
            sampled.append((along, across))
    sampled.append(controls[-1])
    return [(-sign * glyph * along, height * 0.5 * across)
            for along, across in sampled]



def _embrace_fill_loop(center, reading, side, pattern, layout,
                       text_width, text_block_height, clearance,
                       embrace_mode):
    """Fill outline clipped by the embrace pattern shape.

    The left edge (and the right edge of a pair) follows the
    glyph curve itself all the way to its ends; the top and
    bottom are the pattern extremes, and the open right side
    of start-only sits at least ``clearance`` away from the
    text block.
    """
    glyph = layout["glyph_width"]
    total = layout["total_width"]
    # The fill reaches the pattern extremes: its top and
    # bottom are the glyph ends themselves, never clipped
    # short of them, so no part of the brace, bracket,
    # parenthesis or bar is left outside the field. The
    # clearance is the minimum gap to the text; the layout
    # margin already guarantees at least that much.
    top = max(layout["box_height"] * 0.5,
              text_block_height * 0.5 + clearance)
    bottom = -top
    left_center = -total * 0.5 + glyph * 0.5
    left = [(left_center + x, y) for x, y in _embrace_glyph_points(
        pattern, glyph, top * 2.0, -1.0)]
    if embrace_mode == "start_only":
        # Text centre sits half a glyph right of block centre.
        right_x = glyph * 0.5 + text_width * 0.5 + clearance
        right = [(right_x, bottom), (right_x, top)]
    else:
        right_center = total * 0.5 - glyph * 0.5
        right = [(right_center + x, y)
                 for x, y in reversed(_embrace_glyph_points(
                     pattern, glyph, top * 2.0, 1.0))]
    return [center + reading * x + side * y
            for x, y in left + right]


def _add_centered_symbol(mesh, center, axis, side, normal, pattern,
                         layout, line_width, line_height, color,
                         sign=1.0, fill_color=None,
                         arrow_normal_plane=True,
                         fill_clearance=None, fill_text_width=None,
                         fill_text_height=None):
    """Draw one symbol centred at center; sign mirrors embrace glyphs."""
    pattern = _pattern_value(pattern)
    if pattern == "none":
        return
    # The supplied normal is the annotation plane -- the plane
    # of the text arrow. Never rebuild it from the segment: a
    # leader origin on a curved object turns its first segment
    # out of that plane, and rebuilding the frame from the
    # segment rolled the origin arrow around the leader
    # direction instead of keeping it flat with the text arrow.
    if pattern in {"open_arrow", "closed_arrow"}:
        axis, side, normal = _arrow_frame(
            axis, side, normal, arrow_normal_plane)
    else:
        axis, side, normal = _plane_frame(axis, side, normal)
    width = layout["width"]
    height = layout["height"]
    stroke = layout.get("frame_stroke") or max(
        line_width, min(width, height) * 0.08)
    depth = max(line_height, stroke)

    def beam(a, b):
        _add_box_beam(mesh, a, b, stroke, color, depth, side, normal)

    if pattern in FRAME_PATTERNS:
        outer = _frame_loop(center, axis, side, width, height,
                            pattern, layout["radius"])
        inner = _frame_loop(
            center, axis, side,
            max(width - 2 * stroke, width * 0.25),
            max(height - 2 * stroke, height * 0.25),
            pattern, max(layout["radius"] - stroke, 0.0))
        if fill_color is not None:
            # Filled background clipped by the frame shape: a
            # solid plate thinner than the frame depth, so
            # the text extrusion stays in front of it. With a
            # clearance, the plate keeps exactly that gap
            # around the text block, still inside the frame.
            # The plate reaches the inner extremes of the
            # frame on every side; the clearance is the
            # minimum gap to the text, guaranteed by the
            # layout margin, never a smaller plate floating
            # inside the frame.
            plate = inner
            _add_prism(mesh, plate, normal, depth * 0.6,
                       fill_color)
        _add_prism(mesh, outer, normal, depth, color, [inner])
        return
    if pattern in {"open_dot", "closed_dot"}:
        outer = _frame_loop(center, axis, side, width, height,
                            "ellipse", 0.0)
        holes = None
        if pattern == "open_dot":
            holes = [_frame_loop(center, axis, side,
                                 max(width - 2 * stroke, width * 0.3),
                                 max(height - 2 * stroke, height * 0.3),
                                 "ellipse", 0.0)]
        _add_prism(mesh, outer, normal, depth, color, holes)
        return
    if pattern in {"open_arrow", "closed_arrow"}:
        tip = center + axis * (width * 0.5)
        base = center - axis * (width * 0.5)
        half = side * (height * 0.5)
        if pattern == "open_arrow":
            beam(tip, base + half)
            beam(tip, base - half)
        else:
            _add_prism(mesh, [tip, base + half, base - half],
                       normal, depth, color)
        return
    glyph = layout["glyph_width"] or width
    if pattern == "bracket":
        outer_x = sign * glyph * 0.5
        inner_x = -sign * glyph * 0.5
        top = center + axis * outer_x + side * (height * 0.5)
        bottom = center + axis * outer_x - side * (height * 0.5)
        beam(bottom, top)
        beam(top, center + axis * inner_x + side * (height * 0.5))
        beam(bottom, center + axis * inner_x - side * (height * 0.5))
        return
    points = [center + axis * x + side * y
              for x, y in _embrace_glyph_points(
                  pattern, glyph, height, sign)]
    for a, b in zip(points, points[1:]):
        beam(a, b)

def _add_pattern(mesh, tip, inward, side, normal, pattern, size,
                 line_width, line_height, color,
                 margin_ratio=0.60, symbol_scale=1.0,
                 max_extent=None, frame_line_width=None,
                 arrow_normal_plane=False, fill_color=None,
                 arrow_angle=DEFAULT_ARROW_ANGLE):
    """Add one independent start/end pattern as solid geometry.

    ``tip`` is the exact line endpoint and ``size`` the text height
    the symbol is proportioned from. ``inward`` points into the line,
    so arrows touch the measured point and embrace glyphs open
    toward the line; the far end mirrors automatically.
    """
    pattern = _pattern_value(pattern)
    if pattern == "none" or size <= 1e-9:
        return
    # The base of the origin arrow must connect to the leader
    # line itself: its centre lies on the actual first
    # segment, not on the direction to the final vertex and
    # not on a projection of that segment into the annotation
    # plane (which lifted the base off a sloped line). Only
    # the width direction comes from the annotation plane, so
    # the arrow does not roll around the leader direction.
    actual_inward = _unit(inward)
    if pattern in {"open_arrow", "closed_arrow"}:
        inward, side, normal = _arrow_frame(
            inward, side, normal, arrow_normal_plane)
    else:
        inward, side, normal = _plane_frame(inward, side, normal)
    layout = _symbol_layout(
        pattern, 0.0, size, margin_ratio, symbol_scale,
        frame_line_width=frame_line_width,
        arrow_angle=arrow_angle)
    extent = layout["glyph_width"] if pattern in EMBRACE_PATTERNS \
        else layout["width"]
    if max_extent is not None and extent > max_extent > 0:
        shrink = max_extent / extent
        layout = _symbol_layout(
            pattern, 0.0, size * shrink, margin_ratio,
            symbol_scale, frame_line_width=frame_line_width,
            arrow_angle=arrow_angle)
        extent = layout["glyph_width"] if pattern in EMBRACE_PATTERNS \
            else layout["width"]
    if pattern in {"open_arrow", "closed_arrow"}:
        # Tip exactly on the origin. Not normal to the
        # reference plane, the base centre lies exactly on
        # the leader segment at the arrow length along it.
        # Normal to the plane, the base centre lies in that
        # plane along the projected segment instead.
        width = layout["width"]
        base = tip + inward * width
        half = side * (layout["height"] * 0.5)
        stroke = layout.get("frame_stroke") or max(
            line_width, min(width, layout["height"]) * 0.08)
        depth = max(line_height, stroke)
        if pattern == "open_arrow":
            _add_box_beam(mesh, tip, base + half, stroke, color,
                          depth, side, normal)
            _add_box_beam(mesh, tip, base - half, stroke, color,
                          depth, side, normal)
        else:
            _add_prism(mesh, [tip, base + half, base - half],
                       normal, depth, color)
        return
    center = tip + actual_inward * (extent * 0.5)
    _add_centered_symbol(mesh, center, inward, side, normal, pattern,
                         layout, line_width, line_height, color,
                         sign=-1.0, fill_color=fill_color)


def _add_multiline_text(mesh, label, center, reading, side, normal,
                        height, extrusion, font_family, color,
                        justification="middle_left"):
    """Add multiline text centred as one block, CAD-justified.

    Each line is measured and built separately, so the native
    text builder never has to understand a newline. Blank lines
    keep their line pitch. Lines align left, center or right
    inside the block width according to the justification
    mode; full justification stretches every line but the last
    to the block width by distributing the extra space between
    its words, as in CAD. The block itself stays centred on
    center here; the attachment-point shift of the mode is
    applied by the caller, so frames and embrace symbols can
    move with the block. Returns (block width, block height).
    """
    justification = _justification_value(justification)
    _vertical, horizontal = _justification_parts(justification)
    lines = _text_lines(label)
    if not lines:
        return 0.0, float(height)
    pitch = float(height) * 1.25
    block_height = float(height) + (len(lines) - 1) * pitch
    measured = []
    block_width = 0.0
    for line in lines:
        line_mesh = Mesh()
        width = 0.0
        if line.strip():
            width = _add_text(
                line_mesh, line, QVector3D(0.0, 0.0, 0.0), reading,
                side, normal, height, extrusion, font_family, color)
        measured.append((line_mesh, width))
        block_width = max(block_width, width)
    if justification == "justify":
        # Rebuild every line but the last word by word, with
        # the slack distributed between the words so both
        # edges of the line land on the block edges. A line
        # with a single word, and the last line, stay left.
        justified = []
        for index, line in enumerate(lines):
            words = line.split()
            if index == len(lines) - 1 or len(words) < 2:
                justified.append(measured[index])
                continue
            word_meshes = []
            words_width = 0.0
            for word in words:
                word_mesh = Mesh()
                word_width = _add_text(
                    word_mesh, word, QVector3D(0.0, 0.0, 0.0),
                    reading, side, normal, height, extrusion,
                    font_family, color)
                word_meshes.append((word_mesh, word_width))
                words_width += word_width
            gap = max(block_width - words_width, 0.0) / (len(words) - 1)
            line_mesh = Mesh()
            cursor = -block_width * 0.5
            for word_mesh, word_width in word_meshes:
                shift = reading * (cursor + word_width * 0.5)
                for face in word_mesh.faces:
                    outer = [point + shift for point in face.vertices]
                    holes = [[point + shift for point in hole]
                             for hole in face.holes]
                    result = line_mesh.add_face(
                        outer, hole_loops=holes or None)
                    _set_face_color(result, color)
                cursor += word_width + gap
            justified.append((line_mesh, block_width))
        measured = justified
    top_baseline = block_height * 0.5 - float(height)
    for index, (line_mesh, width) in enumerate(measured):
        # Line alignment inside the block width: left keeps
        # every left edge on one vertical, center centres each
        # line, right keeps every right edge on one vertical.
        # Full justification already stretched its lines to
        # the block width; its last line stays left.
        if justification == "justify" and index == len(measured) - 1:
            align = -1
        else:
            align = horizontal
        offset = (center
                  + reading * (align * (block_width - width) * 0.5)
                  + side * (top_baseline - index * pitch))
        for face in line_mesh.faces:
            outer = [point + offset for point in face.vertices]
            holes = [[point + offset for point in hole]
                     for hole in face.holes]
            result = mesh.add_face(outer, hole_loops=holes or None)
            _set_face_color(result, color)
    return block_width, block_height


def _add_justified_text(mesh, label, nominal_center, reading, side,
                        normal, height, extrusion, font_family,
                        color, justification="middle_left"):
    """Multiline text at its CAD attachment point.

    nominal_center is where the historical middle-left block
    centre sits; the chosen mode keeps its attachment point
    on the same anchor and shifts the block from there.
    Returns (block width, block height, actual centre).
    """
    text_mesh = Mesh()
    width, block_height = _add_multiline_text(
        text_mesh, label, QVector3D(0.0, 0.0, 0.0), reading, side,
        normal, height, extrusion, font_family, color, justification)
    actual_center = nominal_center + _justification_delta(
        reading, side, width, block_height, justification)
    for face in text_mesh.faces:
        outer = [point + actual_center for point in face.vertices]
        holes = [[point + actual_center for point in hole]
                 for hole in face.holes]
        result = mesh.add_face(outer, hole_loops=holes or None)
        _set_face_color(result, color)
    return width, block_height, actual_center


def _leader_arrow_direction(points, text_anchor, fallback):
    """Direction the end arrow must point after either move.

    The approach is measured from the vertex before the text
    end to the current text anchor. With no text offset this is
    exactly the last segment; moving only the text rotates the
    approach gradually around that vertex, and moving the
    origin of a two-vertex leader rotates it with the whole
    segment. The start arrow is oriented separately, from the
    moved origin toward the second vertex.
    """
    if len(points) >= 2:
        # Align with the actual final segment drawn: the
        # stretch from the last stored vertex to the moved
        # text anchor, or the last segment when unmoved.
        # Measuring from the vertex before that skewed the
        # arrow away from both line and text.
        # A two-vertex leader has no intermediate vertex: its
        # second stored point is the original text end, so the
        # moved text replaces that end instead of adding a
        # stretch segment and an intermediate angle there.
        approach = text_anchor - (
            points[0] if len(points) == 2 else points[-1])
        if approach.length() <= 1e-9:
            approach = points[-1] - points[-2]
        if approach.length() > 1e-9:
            return _unit(approach)
    return _unit(fallback)



LEADER_SHAPES = (
    ("Straight", "straight"),
    ("Sectionable lines", "sectionable_lines"),
    ("Tangential curve", "tangential_curve"),
    ("Hidden (arrows only)", "hidden"),
)
_LEADER_SHAPE_VALUES = {value for _label, value in LEADER_SHAPES}


def _leader_shape(value):
    """Valid leader shape, straight by default."""
    shape = str(value or "straight").strip().lower()
    return shape if shape in _LEADER_SHAPE_VALUES else "straight"


def _sectionable_segments(points, section_length=0.30,
                          section_gap=0.15):
    """Solid sections separated by gaps along a leader path.

    The stored vertices, arrows and text do not move: only
    the drawn leader line is divided into separate solid
    sections, measured by arc length across bends, with a
    clear gap between sections. A section crossing a bend
    is split at that vertex, so no section cuts the corner.
    """
    path = [point for point in points if point is not None]
    if len(path) < 2:
        return []
    length = max(float(section_length), 1e-6)
    gap = max(float(section_gap), 0.0)
    pieces = []
    remaining = length
    in_gap = False
    for first, second in zip(path, path[1:]):
        segment = second - first
        total = segment.length()
        if total <= 1e-9:
            continue
        direction = segment / total
        travelled = 0.0
        while travelled < total - 1e-9:
            take = min(remaining, total - travelled)
            start = first + direction * travelled
            end = first + direction * (travelled + take)
            if not in_gap and take > 1e-9:
                pieces.append((start, end))
            travelled += take
            remaining -= take
            if remaining <= 1e-9:
                in_gap = not in_gap and gap > 0.0
                remaining = gap if in_gap else length
    return pieces


def _tangential_curve_points(start, end, start_tangent=None,
                             end_tangent=None, bulge=0.18,
                             segments=24, normal=None, up=None):
    """Tangential curve from origin to text anchor.

    Control points lie on the tangent leaving the origin and
    on the tangent arriving at the text. With only two stored
    vertices both of those tangents are the chord itself, so
    handles on them would sample a straight line -- the exact
    callout reported from the console. In that collinear case
    the handles also bow sideways in the reference plane by
    bulge x chord, giving a visible curve whose midpoint is
    offset by about 0.75 x bulge x chord. Bulge zero remains
    deliberately straight.
    """
    chord = end - start
    length = chord.length()
    if length <= 1e-9:
        return [start, end]
    fallback = _unit(chord)
    def tangent(value, default):
        if value is None or value.length() <= 1e-9:
            return default
        return _unit(value)
    first = tangent(start_tangent, fallback)
    last = tangent(end_tangent, fallback)
    amount = min(max(float(bulge), 0.0), 1.0)
    handle = length * amount
    c1 = start + first * handle
    c2 = end - last * handle
    collinear = (abs(QVector3D.dotProduct(first, fallback)) > 0.999
                 and abs(QVector3D.dotProduct(last, fallback)) > 0.999)
    if collinear and amount > 0.0:
        side = QVector3D()
        if normal is not None and normal.length() > 1e-9:
            side = QVector3D.crossProduct(_unit(normal), fallback)
        if side.length() <= 1e-8 and up is not None:
            side = up - fallback * QVector3D.dotProduct(up, fallback)
        if side.length() <= 1e-8:
            axis = min((QVector3D(1,0,0), QVector3D(0,1,0),
                        QVector3D(0,0,1)),
                       key=lambda a: abs(QVector3D.dotProduct(a, fallback)))
            side = QVector3D.crossProduct(fallback, axis)
        side = _unit(side)
        # Keep a usable handle along the chord even for a small
        # bulge, while the sideways offset is bulge x chord.
        along = length * max(amount, 0.35)
        c1 = start + fallback * along + side * handle
        c2 = end - fallback * along + side * handle
    count = min(max(int(segments), 2), 128)
    points = []
    for i in range(count + 1):
        t = i / count; u = 1.0 - t
        points.append(start*(u**3) + c1*(3*u*u*t) + c2*(3*u*t*t) + end*(t**3))
    return points

def _leader_draw_points(points, anchor, options, normal=None, up=None):
    """Points actually drawn for straight/tangential/hidden.

    Straight is the default. Tangential curve passes through
    every stored vertex (and the current text anchor when it
    has moved), tangent to the first segment at the origin
    and to the final approach at the text, so moving any
    vertex remodels the curve instead of being ignored.
    Hidden keeps the stored vertices for arrows/text but
    draws no line.
    """
    if len(points) < 2:
        return list(points)
    if anchor is not None and len(points) == 2:
        # The second point of a two-vertex leader is its text
        # end. Moving the text moves that end; drawing the old
        # end plus a stretch would invent an intermediate
        # angle when the text moves.
        path = [points[0], anchor]
    else:
        path = list(points)
        if anchor is not None and (anchor - path[-1]).length() > 1e-9:
            path.append(anchor)
    return _leader_draw_path(path, options, normal, up)


def _leader_draw_path(path, options, normal=None, up=None):
    """Drawn points for an explicit leader path.

    The path already ends where the leader line terminates:
    the historical text anchor, or the end-anchor point on
    the text box (the arrow base for an end arrow, the near
    dot edge for a dot) when an end anchor is chosen. A
    tangential curve is sampled span by span through every
    path point, tangent to the final approach at the text.
    """
    shape = _leader_shape((options or {}).get("leader_shape"))
    path = list(path)
    if len(path) < 2 or shape != "tangential_curve":
        return path
    bulge = float((options or {}).get("leader_curve_bulge", 0.18))
    total_segments = int(
        (options or {}).get("leader_curve_segments", 24))
    spans = max(len(path) - 1, 1)
    per_span = max(2, int(round(total_segments / spans)))
    drawn = []
    for index in range(spans):
        start, end = path[index], path[index + 1]
        if index == 0:
            start_tangent = path[1] - path[0]
        else:
            start_tangent = path[index + 1] - path[index - 1]
        if index == spans - 1:
            end_tangent = path[-1] - path[-2]
        else:
            end_tangent = path[index + 2] - path[index]
        sampled = _tangential_curve_points(
            start, end, start_tangent, end_tangent,
            bulge, per_span, normal, up)
        drawn.extend(sampled if not drawn else sampled[1:])
    return drawn


def _leader_arrow_axes(points, anchor, normal, up,
                       start_pattern,
                       start_arrow_normal_plane=False,
                       end_arrow_normal_plane=True,
                       draw_points=None, options=None):
    """Arrow axes with fixed no-deviation behaviour.

    ``points`` are the stored leader vertices, never curve
    samples, so the origin arrow is read from the actual
    first segment. It stays internal to that segment,
    forming its internal angle with the line, and its base
    centre lies on the segment itself; moving the text
    never deviates it. The text arrow follows the final
    approach to the text. On a tangential curve both arrows
    follow the curve tangents at its ends, so they stay
    attached to the drawn curve instead of to its chord.
    """
    if len(points) == 2 and anchor is not None:
        # No intermediate vertex exists to deviate at: the
        # first (and only) segment runs origin to moved text,
        # so the origin arrow stays internal to the drawn line.
        points = [points[0], anchor]
    first_dir = _unit(points[1] - points[0])
    last_dir = _unit(points[-1] - points[-2])
    if (_leader_shape((options or {}).get("leader_shape"))
            == "tangential_curve" and draw_points
            and len(draw_points) >= 2):
        first_dir = _unit(draw_points[1] - draw_points[0])
        last_dir = _unit(draw_points[-1] - draw_points[-2])
    side = up - first_dir * QVector3D.dotProduct(up, first_dir)
    if side.length() <= 1e-8:
        side = QVector3D.crossProduct(normal, first_dir)
    side = _unit(side)
    if (_leader_shape((options or {}).get("leader_shape"))
            == "tangential_curve" and draw_points
            and len(draw_points) >= 2):
        arrow_dir = last_dir
    else:
        arrow_dir = _leader_arrow_direction(points, anchor, last_dir)
    start_inward, start_side = first_dir, side
    extent = (points[1] - points[0]).length() * 0.95
    return arrow_dir, start_inward, start_side, extent

def _add_leader_segments(mesh, points, anchor, line_width, color,
                         line_height, side, normal, options=None,
                         path=None):
    """Draw leader segments plus the stretch to the text anchor.

    Moving only the text changes the anchor, not the stored
    vertices. The final segment must therefore stretch from
    the last stored vertex to the current anchor, otherwise
    the symbol and text disconnect from the line. In the
    sectionable-lines shape the same path is drawn as
    separate solid sections with gaps; vertices, arrows
    and text stay where they are. An explicit ``path`` is
    drawn as given: it already ends at the termination
    point chosen by the end anchor.
    """
    if path is not None:
        path = list(path)
    elif anchor is not None and len(points) == 2:
        path = [points[0], anchor]
    else:
        path = list(points)
        if anchor is not None and path:
            if (anchor - path[-1]).length() > 1e-9:
                path.append(anchor)
    opts = options or {}
    if _leader_shape(opts.get("leader_shape")) == "sectionable_lines":
        segments = _sectionable_segments(
            path, opts.get("leader_section_length", 0.30),
            opts.get("leader_section_gap", 0.15))
    else:
        segments = list(zip(path, path[1:]))
    for first, second in segments:
        if (second - first).length() > 1e-9:
            _add_box_beam(mesh, first, second, line_width, color,
                          line_height, side, normal)
    return segments


def _leader_approach_origin(points, text_offset=None):
    """Vertex the final approach to the text is measured from.

    A two-vertex leader approaches from its origin. With a
    stored text offset the last stored vertex stays a bend
    and the approach runs from it to the moved text; with
    no offset the last vertex is the nominal text end, so
    the approach runs from the vertex before it.
    """
    if len(points) == 2:
        return points[0]
    if text_offset is not None and text_offset.length() > 1e-9:
        return points[-1]
    return points[-2]


def _leader_route(points, nominal_anchor, prepared, options,
                  normal, up, text_offset=None):
    """(path, drawn points, termination) for one leader.

    Without a chosen end anchor this is the historical
    route to the nominal text anchor, unchanged. With one,
    the path ends at the prepared termination point: the
    anchor point on the text box for frame, embrace and
    none patterns, the arrow base for an end arrow and the
    near dot edge for a dot. Stored vertices are never
    overwritten; with no text offset the last vertex is the
    nominal text end and the termination replaces it in the
    drawn path only, so the final segment runs straight to
    the chosen point instead of elbowing inside the box.
    With a text offset the last vertex stays a bend and the
    final segment stretches from it to the termination.
    """
    if prepared is None or prepared.get("end_anchor") is None:
        draw = _leader_draw_points(
            points, nominal_anchor, options, normal, up)
        if len(points) == 2:
            path = [points[0], nominal_anchor]
        else:
            path = list(points)
            if (nominal_anchor - path[-1]).length() > 1e-9:
                path.append(nominal_anchor)
        return path, draw, nominal_anchor
    termination = prepared["termination"]
    if len(points) == 2:
        path = [points[0], termination]
    elif text_offset is not None and text_offset.length() > 1e-9:
        path = list(points) + [termination]
    else:
        path = list(points[:-1]) + [termination]
    draw = _leader_draw_path(path, options, normal, up)
    return path, draw, termination


def _leader_start_axes(path, draw, options, normal, up):
    """Origin arrow axes along the first drawn segment.

    Used when an end anchor reroutes the path: a two-vertex
    leader then runs origin to termination, and its origin
    arrow follows that segment (the curve tangent at the
    origin for a tangential curve), staying internal to the
    drawn line. Without an end anchor the historical axes
    are used instead, unchanged.
    """
    first_dir = _unit(path[1] - path[0])
    if (_leader_shape((options or {}).get("leader_shape"))
            == "tangential_curve" and draw and len(draw) >= 2):
        first_dir = _unit(draw[1] - draw[0])
    side = up - first_dir * QVector3D.dotProduct(up, first_dir)
    if side.length() <= 1e-8:
        side = QVector3D.crossProduct(normal, first_dir)
    extent = (path[1] - path[0]).length() * 0.95
    return first_dir, _unit(side), extent


def _end_anchor_point(center, reading, side, width, height,
                      anchor, pattern, layout,
                      underline_drop=0.0):
    """Chosen perimeter point of the occupied text box.

    ``width`` and ``height`` are the occupied box extremes:
    frame or embrace total width and box height for those
    patterns, the measured text block otherwise. Ellipse
    and rounded-rectangle corners land on the curve itself,
    not on the bounding-box corner floating outside it.
    When an underline is drawn, ``underline_drop`` (its gap
    plus thickness) extends the bottom side to the underline
    bottom edge, so a bottom anchor terminates on the
    underline instead of crossing it; top and middle points
    do not move.
    """
    vertical, horizontal = _justification_parts(anchor)
    x = horizontal * width * 0.5
    if vertical > 0:
        y = height * 0.5
    elif vertical < 0:
        y = -(height * 0.5 + max(0.0, float(underline_drop or 0.0)))
    else:
        y = 0.0
    if vertical != 0 and horizontal != 0 and underline_drop <= 0.0:
        if pattern == "ellipse":
            angle = math.atan2(vertical * height,
                               horizontal * width)
            x = math.cos(angle) * width * 0.5
            y = math.sin(angle) * height * 0.5
            # atan2 quadrant already carries both signs; the
            # cosine/sine pair lands on the ellipse toward
            # the chosen corner.
        elif pattern == "rounded_rectangle":
            radius = min(float(layout.get("radius") or 0.0),
                         width * 0.5, height * 0.5)
            if radius > 1e-9:
                inset = radius * (1.0 - math.sqrt(0.5))
                x = horizontal * (width * 0.5 - inset)
                y = vertical * (height * 0.5 - inset)
    return center + reading * x + side * y


def _prepare_leader_text(line_end, text_dir, side, normal, label,
                         height, extrusion, font_family, color,
                         end_pattern, line_width, line_height,
                         margin_ratio=0.60, symbol_scale=1.0,
                         arrow_dir=None, justification="middle_left",
                         frame_line_width=None, frame_fill_color=None,
                         end_arrow_normal_plane=True,
                         arrow_angle=DEFAULT_ARROW_ANGLE,
                         embrace_mode="pair",
                         frame_fill_clearance=0.30,
                         end_arrow_text_distance=None,
                         underline_text_box=False,
                         underline_height=None,
                         end_anchor=None, approach_origin=None):
    """Measure leader text and place its end assembly.

    The text may have several lines. It is measured first as one
    block, so a frame contains every line, an embrace pattern
    pairs around the whole block (or shows only its start
    symbol), and an arrow stands before it at the chosen
    distance from the text box (the historical margin gap
    when none is given), centred on the block. A dot is
    read as ordinary text punctuation instead: the text
    starts a little to its right, with the middle of the
    first line level with the dot centre, so the top-left
    of the block never falls below the dot on a diagonal
    approach. An arrow or dot is rotated to ``arrow_dir``
    -- the current
    approach from the leader to the moved text -- while the
    glyphs keep the readable axis and never rotate or mirror.

    The text box itself never moves for the end anchor: with
    a chosen ``end_anchor`` the leader termination reroutes
    to that perimeter point of the occupied box (frame or
    embrace extremes, measured text block otherwise, the
    underline extending the bottom side). Frame, embrace
    and none patterns terminate on the point itself; an end
    arrow tip stops the End arrow distance short of it
    along the final approach from ``approach_origin``, its
    base centre becoming the line termination; a dot stops
    its near edge that distance short of it, except that
    middle left on a left approach and middle right on a
    right approach keep the dot criterion above exactly.
    No end anchor (a group saved before the control) keeps
    the historical termination at ``line_end`` exactly.

    Returns the placement dict consumed by
    ``_draw_leader_text`` and ``_leader_route``; ``total``
    is the width occupied after the line end.
    """
    # text_dir only says on which side of the line end the text
    # block sits. The glyphs always run along the reading axis
    # (side x normal, the view right), otherwise a leader pointing
    # left would mirror the text.
    placement = _unit(text_dir)
    side = _unit(side - placement * QVector3D.dotProduct(side, placement))
    normal = _unit(normal)
    reading = QVector3D.crossProduct(side, normal)
    reading = _unit(reading) if reading.length() > 1e-9 else placement
    pattern = _pattern_value(end_pattern)
    text_mesh = Mesh()
    justification = _justification_value(justification)
    text_width, text_block_height = _add_multiline_text(
        text_mesh, label, QVector3D(0.0, 0.0, 0.0), reading, side,
        normal, height, extrusion, font_family, color, justification)
    embrace_mode = _embrace_mode_value(embrace_mode)
    # Frame fill clearance: the gap kept between the text
    # block and the fill edge, as a ratio of text height.
    # When the fill is on and the clearance exceeds the text
    # margin, the frame/embrace grows so the pattern still
    # clips the fill instead of the fill escaping it.
    fill_clearance = max(
        0.0, float(frame_fill_clearance or 0.0)) * height
    if frame_fill_color is not None:
        margin_ratio = max(
            margin_ratio,
            fill_clearance / max(height * symbol_scale, 1e-9))
    layout = _symbol_layout(
        pattern, text_width, height, margin_ratio, symbol_scale,
        text_block_height, frame_line_width,
        arrow_angle=arrow_angle, embrace_mode=embrace_mode)
    margin = layout["margin"]
    # CAD attachment point: the whole framed/embraced block,
    # or the bare text block after an arrow or dot, shifts
    # from its historical middle-left placement so the chosen
    # attachment point stays on the same anchor. Symbol and
    # text move together, so a frame never loses its text.
    # The end anchor is independent of this: it moves only
    # where the leader terminates on the placed box, never
    # the box or its justification.
    if pattern in FRAME_PATTERNS or pattern in EMBRACE_PATTERNS:
        delta = _justification_delta(
            reading, side, layout["total_width"],
            layout["box_height"], justification)
    else:
        delta = _justification_delta(
            reading, side, text_width, text_block_height,
            justification)
    underline_center = None
    underline_width = text_width
    underline_box_height = text_block_height
    block_center = None
    symbol_center = None
    symbol_axis = None
    symbol_side = None
    symbol_normal = None
    symbol_width = 0.0
    gap = None
    if pattern in FRAME_PATTERNS:
        total = layout["total_width"]
        text_center = line_end + placement * (total * 0.5) + delta
        block_center = text_center
        underline_center = text_center
        underline_width = total
        underline_box_height = layout["box_height"]
    elif pattern in EMBRACE_PATTERNS:
        glyph = layout["glyph_width"]
        total = layout["total_width"]
        block_center = line_end + placement * (total * 0.5) + delta
        underline_center = block_center
        underline_width = total
        underline_box_height = layout["box_height"]
        if embrace_mode == "start_only":
            # Only the opening symbol, before the text; the
            # text then ends the occupied width, with the same
            # clearance after the glyph as in the pair.
            text_center = block_center + reading * (glyph * 0.5)
        else:
            text_center = block_center
    elif pattern in {"open_arrow", "closed_arrow", "open_dot",
                     "closed_dot"}:
        symbol_width = layout["width"]
        # Exact distance from the arrow tip (or the nearest
        # dot edge) to the text box, measured along the
        # approach axis. Zero touches the box; absent keeps
        # the historical margin gap. The projected half
        # extent of the block makes the distance exact on a
        # diagonal approach too, not only when the reading
        # axis and the approach coincide.
        gap = _end_arrow_text_distance(
            {"end_arrow_text_distance": end_arrow_text_distance},
            margin)
        total = symbol_width + gap + text_width
        # Only the symbol turns. Its axis is the approach from
        # the leader vertices to the current text anchor, so a
        # text move and an origin move both reorient it; the
        # text block below still sits on the reading axis.
        # Same plane as the origin arrow: project the approach
        # into the annotation plane, width across it inside the
        # plane, depth along the plane normal. No roll.
        if pattern in {"open_arrow", "closed_arrow"}:
            axis, symbol_side, symbol_normal = _arrow_frame(
                arrow_dir if arrow_dir is not None else placement,
                side, normal, end_arrow_normal_plane)
        else:
            axis, symbol_side, symbol_normal = _plane_frame(
                arrow_dir if arrow_dir is not None else placement,
                side, normal)
        symbol_axis = axis
        symbol_center = line_end + axis * (symbol_width * 0.5)
        if pattern in {"open_dot", "closed_dot"}:
            # A dot reads as the start of ordinary text, not
            # as an arrowhead: the block begins just beside
            # it on the reading side, with the middle of the
            # first line level with the dot centre. Following
            # the diagonal approach axis instead dragged the
            # whole block down past the dot, leaving its
            # top-left corner below the point. The first
            # line centre sits half the extra block height
            # above the block centre, hence the drop below;
            # the block top then stays half a text height
            # above the dot centre however many lines follow.
            # Justification still aligns the lines inside the
            # block, but it does not move this start, or a
            # top mode would hang the block below the dot.
            toward_text = reading if QVector3D.dotProduct(
                placement, reading) >= 0 else -reading
            text_center = (
                symbol_center
                + toward_text * (symbol_width * 0.5 + gap
                                 + text_width * 0.5)
                - side * ((text_block_height - height) * 0.5))
        else:
            # The block centre lies on the same approach axis,
            # past the symbol tip. Placing it only horizontally
            # from the anchor left a diagonal arrow pointing
            # away from the text at creation. Glyphs still run
            # on the reading axis, so the block itself never
            # rotates or mirrors.
            half_extent = (
                abs(QVector3D.dotProduct(reading, axis))
                * text_width * 0.5
                + abs(QVector3D.dotProduct(side, axis))
                * text_block_height * 0.5)
            text_center = line_end + axis * (
                symbol_width + gap + half_extent
                - QVector3D.dotProduct(delta, axis)) + delta
        underline_center = text_center
    else:
        total = text_width
        text_center = (line_end + placement * (text_width * 0.5)
                       + delta)
        block_center = text_center
        underline_center = text_center
    # Occupied box the end anchor is read on.
    if pattern in FRAME_PATTERNS or pattern in EMBRACE_PATTERNS:
        occupied_center = block_center
        occupied_width = total
        occupied_height = layout["box_height"]
    else:
        occupied_center = text_center
        occupied_width = text_width
        occupied_height = text_block_height
    end_anchor = _end_anchor_value(end_anchor)
    anchor_point = None
    termination = line_end
    end_axis = symbol_axis
    if end_anchor is not None:
        underline_drop = 0.0
        if underline_text_box:
            underline_gap, underline_thickness = \
                _underline_metrics(
                    frame_line_width or line_width, height,
                    underline_height)
            underline_drop = underline_gap + underline_thickness
        anchor_point = _end_anchor_point(
            occupied_center, reading, side, occupied_width,
            occupied_height, end_anchor, pattern, layout,
            underline_drop)
        if pattern in {"open_arrow", "closed_arrow"}:
            approach = None
            if approach_origin is not None:
                approach = anchor_point - approach_origin
            if approach is None or approach.length() <= 1e-9:
                approach = symbol_axis
            axis, symbol_side, symbol_normal = _arrow_frame(
                approach, side, normal, end_arrow_normal_plane)
            symbol_axis = axis
            end_axis = axis
            # Tip stops the End arrow distance short of the
            # chosen point; the line terminates at the base
            # centre, connected to the arrow as before.
            tip = anchor_point - axis * gap
            symbol_center = tip - axis * (symbol_width * 0.5)
            termination = tip - axis * symbol_width
        elif pattern in {"open_dot", "closed_dot"}:
            # The dot criterion is the middle point of the
            # side the text starts from: middle left on a
            # left approach, middle right on a right one.
            # Those two keep the historical dot placement
            # exactly; every other anchor places the dot
            # beside the chosen point, its near edge the End
            # arrow distance from it.
            criterion = (
                (end_anchor == "middle_left"
                 and QVector3D.dotProduct(placement, reading) >= 0)
                or (end_anchor == "middle_right"
                    and QVector3D.dotProduct(placement, reading) < 0))
            if not criterion:
                approach = None
                if approach_origin is not None:
                    approach = anchor_point - approach_origin
                if approach is None or approach.length() <= 1e-9:
                    approach = symbol_axis
                axis, symbol_side, symbol_normal = _plane_frame(
                    approach, side, normal)
                symbol_axis = axis
                end_axis = axis
                symbol_center = anchor_point - axis * (
                    gap + symbol_width * 0.5)
                termination = anchor_point - axis * (
                    gap + symbol_width)
        else:
            # Frame, embrace and none: the leader line itself
            # terminates on the chosen point of the box.
            termination = anchor_point
            if approach_origin is not None:
                approach = anchor_point - approach_origin
                if approach.length() > 1e-9:
                    end_axis = _unit(approach)
    return {
        "pattern": pattern, "layout": layout, "total": total,
        "text_mesh": text_mesh, "text_width": text_width,
        "text_block_height": text_block_height,
        "text_center": text_center, "block_center": block_center,
        "reading": reading, "side": side, "normal": normal,
        "placement": placement, "embrace_mode": embrace_mode,
        "fill_clearance": fill_clearance,
        "symbol_center": symbol_center,
        "symbol_axis": symbol_axis, "symbol_side": symbol_side,
        "symbol_normal": symbol_normal,
        "symbol_width": symbol_width, "gap": gap,
        "underline_center": underline_center,
        "underline_width": underline_width,
        "underline_box_height": underline_box_height,
        "occupied_center": occupied_center,
        "occupied_width": occupied_width,
        "occupied_height": occupied_height,
        "end_anchor": end_anchor, "anchor_point": anchor_point,
        "termination": termination, "end_axis": end_axis,
        "line_end": line_end, "color": color,
        "line_width": line_width, "line_height": line_height,
        "height": height, "extrusion": extrusion,
        "frame_line_width": frame_line_width,
        "frame_fill_color": frame_fill_color,
        "end_arrow_normal_plane": end_arrow_normal_plane,
        "underline_text_box": underline_text_box,
        "underline_height": underline_height,
    }


def _draw_leader_text(mesh, prepared):
    """Draw a prepared leader end assembly into ``mesh``."""
    pattern = prepared["pattern"]
    layout = prepared["layout"]
    reading = prepared["reading"]
    side = prepared["side"]
    normal = prepared["normal"]
    color = prepared["color"]
    line_width = prepared["line_width"]
    line_height = prepared["line_height"]
    text_center = prepared["text_center"]
    if pattern in FRAME_PATTERNS:
        _add_centered_symbol(
            mesh, text_center, reading, side, normal,
            pattern, layout, line_width, line_height,
            color, fill_color=prepared["frame_fill_color"],
            fill_clearance=prepared["fill_clearance"],
            fill_text_width=prepared["text_width"],
            fill_text_height=prepared["text_block_height"])
    elif pattern in EMBRACE_PATTERNS:
        glyph = layout["glyph_width"]
        total = layout["total_width"]
        block_center = prepared["block_center"]
        if prepared["frame_fill_color"] is not None:
            # Clipped by the pattern: the plate edge follows
            # the brace/bracket/parenthesis/bar glyph, with
            # the clearance gap around the text block.
            plate = _embrace_fill_loop(
                block_center, reading, side, pattern, layout,
                prepared["text_width"],
                prepared["text_block_height"],
                prepared["fill_clearance"],
                prepared["embrace_mode"])
            _add_prism(mesh, plate, normal,
                       max(line_height, line_width) * 0.6,
                       prepared["frame_fill_color"])
        _add_centered_symbol(
            mesh, block_center - reading * (total * 0.5 - glyph * 0.5),
            reading, side, normal, pattern, layout, line_width,
            line_height, color, sign=-1.0)
        if prepared["embrace_mode"] != "start_only":
            _add_centered_symbol(
                mesh,
                block_center + reading * (total * 0.5 - glyph * 0.5),
                reading, side, normal, pattern, layout, line_width,
                line_height, color, sign=1.0)
    elif pattern in {"open_arrow", "closed_arrow", "open_dot",
                     "closed_dot"}:
        _add_centered_symbol(
            mesh, prepared["symbol_center"],
            prepared["symbol_axis"], prepared["symbol_side"],
            prepared["symbol_normal"], pattern, layout,
            line_width, line_height, color,
            arrow_normal_plane=prepared[
                "end_arrow_normal_plane"])
    if prepared["underline_text_box"]:
        _add_text_box_underline(
            mesh, prepared["underline_center"], reading, side,
            normal, prepared["underline_width"],
            prepared["underline_box_height"],
            prepared["frame_line_width"] or line_width,
            prepared["height"], color,
            max(line_height, prepared["extrusion"]),
            underline_height=prepared["underline_height"])
    # The multiline block is already centred on its own centre.
    for face in prepared["text_mesh"].faces:
        outer = [point + text_center for point in face.vertices]
        holes = [[point + text_center for point in hole]
                 for hole in face.holes]
        result = mesh.add_face(outer, hole_loops=holes or None)
        _set_face_color(result, color)
    return prepared["total"]


def _add_leader_text(mesh, line_end, text_dir, side, normal, label,
                     height, extrusion, font_family, color, end_pattern,
                     line_width, line_height,
                     margin_ratio=0.60, symbol_scale=1.0,
                     arrow_dir=None, justification="middle_left",
                     frame_line_width=None, frame_fill_color=None,
                     end_arrow_normal_plane=True,
                     arrow_angle=DEFAULT_ARROW_ANGLE,
                     embrace_mode="pair",
                     frame_fill_clearance=0.30,
                     end_arrow_text_distance=None,
                     underline_text_box=False,
                     underline_height=None,
                     end_anchor=None, approach_origin=None):
    """Place leader text after the end symbol, sized to fit it.

    Thin wrapper over ``_prepare_leader_text`` and
    ``_draw_leader_text`` for callers that do not reroute
    the leader line; returns the total width occupied after
    the line end.
    """
    prepared = _prepare_leader_text(
        line_end, text_dir, side, normal, label, height,
        extrusion, font_family, color, end_pattern, line_width,
        line_height, margin_ratio, symbol_scale, arrow_dir,
        justification, frame_line_width=frame_line_width,
        frame_fill_color=frame_fill_color,
        end_arrow_normal_plane=end_arrow_normal_plane,
        arrow_angle=arrow_angle, embrace_mode=embrace_mode,
        frame_fill_clearance=frame_fill_clearance,
        end_arrow_text_distance=end_arrow_text_distance,
        underline_text_box=underline_text_box,
        underline_height=underline_height,
        end_anchor=end_anchor, approach_origin=approach_origin)
    return _draw_leader_text(mesh, prepared)

def _text_width(mesh: Mesh) -> tuple[float, float]:
    xs = [vertex.position.x() for vertex in mesh.vertices]
    return min(xs), max(xs)


def _build_text_mesh_with_fallback(text: str, height: float,
                                   extrusion: float,
                                   requested_font) -> Mesh:
    """Build native 3D text, falling back to safe fonts.

    A requested family that raises or yields an empty mesh (the old
    empty/system-default behaviour) is skipped silently; conversion
    must not fail just because the source 2D font is unusable.
    """
    from core.text3d import build_text_mesh

    failures = []
    for family in _font_candidates(requested_font):
        try:
            source = build_text_mesh(
                text, font_family=family, height=height,
                thickness=extrusion, bold=True,
            )
        except Exception as exc:  # native builder rejected the font
            failures.append(f"{family}: {exc}")
            continue
        if source is not None and getattr(source, "vertices", None) \
                and getattr(source, "faces", None):
            return source
        failures.append(f"{family}: no geometry")
    raise ValueError(
        "Could not create 3D text geometry. Tried "
        + ", ".join(_font_candidates(requested_font))
        + ". (" + "; ".join(failures) + ")"
    )


def _add_text(mesh: Mesh, text: str, center: QVector3D,
              x_axis: QVector3D, glyph_up: QVector3D,
              face_normal: QVector3D,
              height: float, extrusion: float, font_family: str,
              color: tuple[float, float, float] | None) -> float:
    source = _build_text_mesh_with_fallback(
        text, height, extrusion, font_family)
    low, high = _text_width(source)
    midpoint = (low + high) * 0.5
    x_axis = _unit(x_axis)
    glyph_up = _unit(glyph_up)
    depth_axis = -_unit(face_normal)

    def place(point):
        return (
            center
            + x_axis * (point.x() - midpoint)
            + depth_axis * point.y()
            + glyph_up * point.z()
        )

    for face in source.faces:
        outer = [place(point) for point in face.vertices]
        holes = [[place(point) for point in hole] for hole in face.holes]
        result = mesh.add_face(outer, hole_loops=holes or None)
        _set_face_color(result, color)
    return high - low


def _view_basis(view_name: str, camera) -> tuple[
    QVector3D, QVector3D, QVector3D
]:
    views = {
        "top": (QVector3D(0.0, 0.0, 1.0), QVector3D(0.0, 1.0, 0.0)),
        "front": (QVector3D(0.0, -1.0, 0.0), QVector3D(0.0, 0.0, 1.0)),
        "right": (QVector3D(1.0, 0.0, 0.0), QVector3D(0.0, 0.0, 1.0)),
        "left": (QVector3D(-1.0, 0.0, 0.0), QVector3D(0.0, 0.0, 1.0)),
        "back": (QVector3D(0.0, 1.0, 0.0), QVector3D(0.0, 0.0, 1.0)),
        "bottom": (QVector3D(0.0, 0.0, -1.0), QVector3D(0.0, -1.0, 0.0)),
    }
    if view_name == "camera":
        if camera is None:
            raise ValueError("The viewport camera is not available.")
        normal = -_unit(QVector3D(camera.forward()))
        up = QVector3D(camera.up_vector())
        up = up - normal * QVector3D.dotProduct(up, normal)
        if up.length() <= 1e-8:
            raise ValueError("Could not determine the viewport camera orientation.")
        up = _unit(up)
    else:
        try:
            normal, up = views[view_name]
        except KeyError as exc:
            raise ValueError(f'Unknown dimension view "{view_name}".') from exc
    right = _unit(QVector3D.crossProduct(up, normal))
    return right, up, normal


def _format_value(kind: str, value: float, settings: dict,
                  decimals: int, show_unit: bool) -> str:
    from core import units

    if kind == "edge":
        length_unit = settings["length"]
        if not show_unit and length_unit in {"ft-in", "in-frac", "ft-in-frac"}:
            length_unit = "in" if length_unit == "in-frac" else "ft"
        text = units.format_length(
            value, length_unit, decimals, show_unit=show_unit
        )
    elif kind == "face":
        area_unit = units.unit_setting("area", settings)
        if area_unit == "auto":
            area_unit = units.area_unit_for(settings["length"])
        text = units.format_value(
            value, area_unit, decimals, symbol=show_unit
        )
    else:
        volume_unit = units.unit_setting("volume", settings)
        if volume_unit == "auto":
            volume_unit = units.volume_unit_for(settings["length"])
        text = units.format_value(
            value, volume_unit, decimals, symbol=show_unit
        )
    return units.localized(text, settings)


def _add_edge_dimension(mesh: Mesh, a: QVector3D, b: QVector3D,
                        label: str, height: float, extrusion: float,
                        line_width: float, font_family: str,
                        arrow_style: str, offset: float,
                        view_basis: tuple[QVector3D, QVector3D, QVector3D],
                        show_lines: bool,
                        color: tuple[float, float, float] | None,
                        start_pattern: str = "closed_arrow",
                        end_pattern: str = "closed_arrow",
                        line_height: float | None = None,
                        margin_ratio: float = 0.35,
                        symbol_scale: float = 1.0,
                        baseline: str = "none",
                        reference_center: QVector3D | None = None,
                        justification: str = "middle_left",
                        arrow_angle: float = DEFAULT_ARROW_ANGLE,
                        underline_text_box: bool = False,
                        frame_line_width: float | None = None,
                        underline_height: float | None = None,
                        text_offset: QVector3D | None = None):
    baseline = _baseline_value(baseline)
    right, up, normal = view_basis
    depth = (
        QVector3D.dotProduct(a, normal)
        + QVector3D.dotProduct(b, normal)
    ) * 0.5
    projected_a = a + normal * (depth - QVector3D.dotProduct(a, normal))
    projected_b = b + normal * (depth - QVector3D.dotProduct(b, normal))
    projected_direction = projected_b - projected_a
    span = (b - a).length()
    if projected_direction.length() <= 1e-8:
        direction = right
        midpoint = (projected_a + projected_b) * 0.5
        projected_a = midpoint - direction * (span * 0.5)
        projected_b = midpoint + direction * (span * 0.5)
    else:
        direction = _unit(projected_direction)
    text_up = up - direction * QVector3D.dotProduct(up, direction)
    if text_up.length() <= 1e-8:
        text_up = QVector3D.crossProduct(normal, direction)
    text_up = _unit(text_up)
    # Offset sign convention: a positive offset places the
    # dimension outside the object and a negative offset places
    # it inside. The outward side is the side away from the
    # object/face centroid, projected into the annotation plane
    # across the edge; view up alone puts the upper edges of a
    # hexagon inside. Only an isolated edge, with no object
    # centroid, keeps the historical side opposite to text_up.
    offset_direction = -text_up
    if reference_center is not None:
        edge_midpoint = (projected_a + projected_b) * 0.5
        radial = edge_midpoint - reference_center
        radial = radial - direction * QVector3D.dotProduct(
            radial, direction)
        radial = radial - normal * QVector3D.dotProduct(radial, normal)
        if radial.length() > 1e-8:
            offset_direction = _unit(radial)
    dim_a = projected_a + offset_direction * offset
    dim_b = projected_b + offset_direction * offset
    # Show lines governs the whole dimension drawing: off
    # leaves only the text (and its underline, when enabled),
    # with no dimension line, no extension lines and no
    # arrows.
    draw_lines = show_lines
    if draw_lines:
        _add_box_beam(mesh, a, dim_a, line_width, color,
                      line_height, text_up, normal)
        _add_box_beam(mesh, b, dim_b, line_width, color,
                      line_height, text_up, normal)

    # Keep the label readable when the dimension runs right to
    # left: flip the glyph axis, keep the same centre above the line.
    reading = direction if QVector3D.dotProduct(direction, right) >= 0 \
        else -direction
    glyph_up = _unit(QVector3D.crossProduct(normal, reading))
    midpoint = (dim_a + dim_b) * 0.5
    if baseline == "none" or not show_lines:
        # Historical drawing: text floating above the line, no
        # baseline under it.
        text_center = (midpoint + text_up * (height * 0.62)
                       - glyph_up * (height * 0.5))
    else:
        extra = 0.0
        if underline_text_box:
            gap, thickness = _underline_metrics(
                frame_line_width or line_width, height,
                underline_height)
            extra = gap + thickness
        text_center = _seated_text_center(
            midpoint, text_up, glyph_up, height, line_width,
            label, justification, extra_clearance=extra)
    # The measure label is a text block too: its lines align
    # by the justification mode and the block shifts from the
    # historical middle-left placement to its attachment
    # point, keeping that point on the dimension midpoint.
    # Dragged dimension text: the stored displacement shifts
    # only the label (and its underline); the dimension line,
    # arrows (when shown) and extension lines stay on the
    # measured edge.
    # The interrupted baseline gap follows the shifted label.
    if text_offset is not None:
        text_center = text_center + text_offset
    text_mesh = Mesh()
    label_width, _label_height, text_center = _add_justified_text(
        text_mesh, label, text_center, reading, glyph_up, normal,
        height, extrusion, font_family, color, justification)
    span = (dim_b - dim_a).length()
    if draw_lines:
        _add_baseline_beams(
            mesh, dim_a, dim_b, direction, text_up, normal, baseline,
            label_width, height, line_width, line_height, color,
            gap_center=midpoint + direction * QVector3D.dotProduct(
                text_center - midpoint, direction))
        # Arrows only ever accompany the drawn lines.
        _add_pattern(mesh, dim_a, direction, text_up, normal,
                     start_pattern, height, line_width,
                     line_height or line_width, color,
                     margin_ratio, symbol_scale, span * 0.45,
                     arrow_angle=arrow_angle)
        _add_pattern(mesh, dim_b, -direction, text_up, normal,
                     end_pattern, height, line_width,
                     line_height or line_width, color,
                     margin_ratio, symbol_scale, span * 0.45,
                     arrow_angle=arrow_angle)
    if underline_text_box:
        _add_text_box_underline(
            mesh, text_center, reading, glyph_up, normal,
            label_width, _label_height,
            frame_line_width or line_width, height, color,
            max(line_height or line_width, extrusion),
            underline_height=underline_height)
    for face in text_mesh.faces:
        outer = face.vertices
        holes = face.holes
        result = mesh.add_face(outer, hole_loops=holes or None)
        _set_face_color(result, color)
    return text_center


def _add_point_label(mesh: Mesh, center: QVector3D, label: str,
                     height: float, extrusion: float, line_width: float,
                     font_family: str, offset: float,
                     view_basis: tuple[QVector3D, QVector3D, QVector3D],
                     color: tuple[float, float, float] | None,
                     show_line: bool = True,
                     label_position: QVector3D | None = None,
                     leader_start: QVector3D | None = None,
                     leader_end: QVector3D | None = None,
                     start_pattern: str = "none",
                     end_pattern: str = "none",
                     line_height: float | None = None,
                     margin_ratio: float = 0.35,
                     symbol_scale: float = 1.0,
                     leader_points=None,
                     text_offset=None,
                     justification="middle_left",
                     frame_line_width=None, leader_options=None,
                     frame_fill_color=None,
                     arrow_angle=DEFAULT_ARROW_ANGLE) -> None:
    right, up, normal = view_basis
    # Same sign convention as the edge dimension: positive offset
    # moves the label outside the object, negative inside it.
    label_center = (
        label_position if label_position is not None else center - up * offset
    )
    if show_line:
        # The leader vertices are explicit and stored on the
        # group, so the start point, the whole line or only
        # the text can be moved later and survive Update. The
        # text sits after the last vertex plus its offset.
        points = [QVector3D(point) for point in (leader_points or [])]
        if len(points) < 2:
            first = leader_start if leader_start is not None else center
            last = leader_end if leader_end is not None else label_center
            points = [first, last]
        anchor = points[-1] + (
            text_offset or QVector3D(0.0, 0.0, 0.0))
        opts = leader_options or {}
        # Historical approach first: it places the text box.
        # A chosen end anchor then reroutes only the line
        # termination (and end symbol) to its point on that
        # box; no anchor keeps the historical route exactly.
        legacy_draw = _leader_draw_points(
            points, anchor, opts, normal, up)
        if len(legacy_draw) >= 2:
            arrow_dir, start_inward, start_side, extent = \
                _leader_arrow_axes(
                    points, anchor, normal, up, start_pattern,
                    bool(opts.get(
                        "leader_start_arrow_normal_plane", False)),
                    bool(opts.get(
                        "leader_end_arrow_normal_plane", True)),
                    legacy_draw, opts)
            text_dir = right if QVector3D.dotProduct(
                arrow_dir, right) >= 0 else -right
            prepared = _prepare_leader_text(
                anchor, text_dir, up, normal, label, height,
                extrusion, font_family, color, end_pattern,
                line_width, line_height or line_width,
                margin_ratio, symbol_scale, arrow_dir,
                justification,
                frame_line_width=frame_line_width,
                frame_fill_color=frame_fill_color,
                end_arrow_normal_plane=bool(opts.get(
                    "leader_end_arrow_normal_plane", True)),
                arrow_angle=arrow_angle,
                embrace_mode=_embrace_mode(opts),
                frame_fill_clearance=_fill_clearance(opts),
                end_arrow_text_distance=_end_arrow_text_distance(
                    opts),
                underline_text_box=bool(
                    opts.get("underline_text_box", False)),
                underline_height=_underline_height_value(
                    opts, frame_line_width or line_width, height),
                end_anchor=_end_anchor(opts),
                approach_origin=_leader_approach_origin(
                    points, text_offset))
            path, draw, termination = _leader_route(
                points, anchor, prepared, opts, normal, up,
                text_offset)
            if opts.get("leader_shape") != "hidden":
                _add_leader_segments(
                    mesh, draw, termination, line_width, color,
                    line_height, up, normal, opts, path=draw)
            if prepared["end_anchor"] is not None:
                start_inward, start_side, extent = \
                    _leader_start_axes(
                        path, draw, opts, normal, up)
            _add_pattern(mesh, draw[0], start_inward, start_side, normal,
                         start_pattern, height, line_width,
                         line_height or line_width, color,
                         margin_ratio, symbol_scale, extent,
                         frame_line_width=frame_line_width,
                         arrow_normal_plane=bool(opts.get(
                             "leader_start_arrow_normal_plane",
                             False)),
                         fill_color=frame_fill_color,
                         arrow_angle=arrow_angle)
            _draw_leader_text(mesh, prepared)
            return
    _width, _bh, _center = _add_justified_text(
        mesh, label,
        label_center + (text_offset or QVector3D(0.0, 0.0, 0.0)),
        right, up, normal, height, extrusion, font_family, color,
        justification)
    opts = leader_options or {}
    if opts.get("underline_text_box"):
        _add_text_box_underline(
            mesh, _center, right, up, normal, _width, _bh,
            frame_line_width or line_width, height, color,
            max(line_height or line_width, extrusion),
            underline_height=_underline_height_value(
                opts, frame_line_width or line_width, height))


def _line_options(options, height, leader: bool = True):
    """Line widths plus the patterns for one annotation line.

    Pattern settings belong specifically to the leader line:
    only a leader/callout line reads the panel Leader start/end
    pattern. A dimension line is not a leader line, so it keeps
    closed arrows at both ends and never consumes the leader
    pattern settings. Show lines alone decides whether the
    dimension lines and arrows are drawn at all.
    """
    if leader:
        legacy = _pattern_value(options.get("arrow_style", "closed_arrow"),
                                "closed_arrow")
        start = _pattern_value(
            options.get("leader_start_pattern",
                        options.get("start_pattern", legacy)), legacy)
        end = _pattern_value(
            options.get("leader_end_pattern",
                        options.get("end_pattern", legacy)), legacy)
    else:
        start = end = "closed_arrow"
    width = float(options.get("line_width", max(height * 0.025, 0.0005)))
    depth = float(options.get("line_height", width))
    if width <= 0 or depth <= 0:
        raise ValueError("Line width and line height must be greater than zero.")
    return start, end, width, depth


def _fill_clearance(options):
    try:
        return max(0.0, float(
            (options or {}).get("frame_fill_clearance", 0.30)))
    except (TypeError, ValueError):
        return 0.30


def _embrace_mode(options):
    return _embrace_mode_value(
        (options or {}).get("leader_embrace_mode", "pair"))


def _end_arrow_text_distance(options, fallback=None):
    """Exact gap from the end arrow/dot to the text box.

    Absent (a group or style saved before the control
    existed) keeps the historical margin gap, so old
    leaders rebuild exactly as drawn.
    """
    raw = (options or {}).get("end_arrow_text_distance")
    if raw is None:
        return fallback
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(value):
        return fallback
    return min(max(value, 0.0), 100.0)


DEFAULT_UNDERLINE_HEIGHT = 0.0025


def _underline_height_value(options, frame_line_width=None,
                            text_height=None):
    """Underline height (its solid thickness), safely bounded.

    Absent from an old group, the historical thickness is
    kept: the larger of the frame line width and 0.025 of
    the text height. A value chosen in the panel is exact
    and no longer follows Frame line width.
    """
    raw = (options or {}).get("underline_height")
    if raw is None:
        fallback = max(0.0001, float(frame_line_width or 0.0),
                       float(text_height or 0.0) * 0.025)
        if frame_line_width is None and text_height is None:
            fallback = max(fallback, DEFAULT_UNDERLINE_HEIGHT)
        return fallback
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return _underline_height_value(
            {}, frame_line_width, text_height)
    if not math.isfinite(value):
        return _underline_height_value(
            {}, frame_line_width, text_height)
    return min(max(value, 0.0001), 10.0)


def _underline_metrics(frame_line_width, text_height,
                       underline_height=None):
    if underline_height is None:
        thickness = _underline_height_value(
            {}, frame_line_width, text_height)
    else:
        thickness = _underline_height_value(
            {"underline_height": underline_height},
            frame_line_width, text_height)
    gap = float(text_height) * 0.08
    return gap, thickness


def _add_text_box_underline(mesh, center, reading, side, normal,
                            width, box_height, frame_line_width,
                            text_height, color, depth,
                            underline_height=None):
    """Solid underline spanning the full text box, below it.

    Width is the whole box: the frame/embrace extremes for
    those patterns, the measured text block otherwise. Its
    height (thickness) is the Underline height control;
    absent, the historical frame-width thickness is kept.
    """
    if center is None or width <= 1e-9:
        return None
    gap, thickness = _underline_metrics(
        frame_line_width, text_height, underline_height)
    underline_y = -(box_height * 0.5 + gap + thickness * 0.5)
    start = center + reading * (-width * 0.5) + side * underline_y
    end = center + reading * (width * 0.5) + side * underline_y
    _add_box_beam(mesh, start, end, thickness, color, depth,
                  side, normal)
    return start, end


def _symbol_options(options):
    margin = float(options.get("text_margin", 0.60))
    scale = float(options.get("symbol_scale", 1.0))
    arrow_angle = _arrow_angle_value(
        options.get("arrow_angle", DEFAULT_ARROW_ANGLE))
    frame_width = float(options.get(
        "frame_line_width", options.get("line_width", 0.0025)))
    if margin < 0 or scale <= 0 or frame_width <= 0:
        raise ValueError("Text margin cannot be negative, symbol "
                         "scale and frame line width must be "
                         "greater than zero.")
    fill_color = None
    if options.get("frame_fill"):
        fill_color = _clean_rgb(
            options.get("frame_fill_color", (1.0, 1.0, 1.0)))
    return margin, scale, frame_width, fill_color, arrow_angle


def _store_leader_fields(data, options, frame_line_width):
    data["frame_line_width"] = frame_line_width
    data["frame_fill"] = bool(options.get("frame_fill", False))
    data["frame_fill_color"] = list(_clean_rgb(
        options.get("frame_fill_color", (1.0, 1.0, 1.0))))
    data["leader_start_arrow_normal_plane"] = bool(
        options.get("leader_start_arrow_normal_plane", False))
    data["leader_end_arrow_normal_plane"] = bool(
        options.get("leader_end_arrow_normal_plane", True))
    data["leader_embrace_mode"] = _embrace_mode(options)
    # Only a chosen end anchor is stored. Absence is the
    # historical drawing, so rebuilding a group saved before
    # the control existed must not invent the panel default
    # and reroute its termination.
    if _end_anchor(options) is not None:
        data["leader_end_anchor"] = _end_anchor(options)
    else:
        data.pop("leader_end_anchor", None)
    data["frame_fill_clearance"] = _fill_clearance(options)
    data["end_arrow_text_distance"] = _end_arrow_text_distance(
        options, float(options.get("text_margin", 0.60))
        * float(options.get("height", 0.10))
        * float(options.get("symbol_scale", 1.0)))
    data["underline_text_box"] = bool(
        options.get("underline_text_box", False))
    data["underline_height"] = _underline_height_value(
        options, frame_line_width, options.get("height"))
    data["leader_shape"] = _leader_shape(options.get("leader_shape"))
    data["leader_section_length"] = float(
        options.get("leader_section_length", 0.30))
    data["leader_section_gap"] = float(
        options.get("leader_section_gap", 0.15))
    data["leader_curve_bulge"] = float(
        options.get("leader_curve_bulge", 0.18))
    data["leader_curve_segments"] = int(
        options.get("leader_curve_segments", 24))


def _build_measurement_group(kind: str, references: list[dict],
                             sources: list[dict], aggregate: bool,
                             options: dict) -> Group:
    from core import units

    measured = [_measure(source, kind) for source in sources]
    value = sum(item["value"] for item in measured) if aggregate \
        else measured[0]["value"]
    unit_settings = units.model_units()
    decimals = int(options.get("decimals", unit_settings["precision"]))
    show_unit = options.get("unit_display", "system") == "system"
    label = _format_value(kind, value, unit_settings, decimals, show_unit)
    if aggregate:
        label = f"Total {label}"
    # Edited leader text replaces the measured label until the
    # user edits it again; it may have several lines.
    text_override = _clean_multiline_text(
        options.get("leader_text_override", ""))
    if text_override:
        label = text_override

    mesh = Mesh()
    height = float(options["height"])
    extrusion = float(options["extrusion"])
    offset = float(options.get("offset", height * 1.5))
    font_family = _preferred_font(options.get("font", ""))
    arrow_style = str(options.get("arrow_style", "closed"))
    view_name = str(options.get("view", "top"))
    view_basis = options["view_basis"]
    show_lines = bool(options.get("show_lines", True))
    color_mode = str(options.get("color_mode", "custom"))
    color = None
    if color_mode != "layer":
        raw_color = options.get("color", COLOR)
        if not isinstance(raw_color, (list, tuple)) or len(raw_color) != 3:
            raise ValueError("The measurement color must contain three RGB values.")
        color = tuple(float(channel) for channel in raw_color)
        if any(not 0.0 <= channel <= 1.0 for channel in color):
            raise ValueError("Measurement RGB values must be between 0 and 1.")
    layer_name = str(options.get("layer", DEFAULT_LAYER))
    leader_label = aggregate or kind != "edge"
    start_pattern, end_pattern, line_width, line_height = _line_options(
        options, height, leader=leader_label)
    margin_ratio, symbol_scale, frame_line_width, frame_fill_color, arrow_angle = _symbol_options(options)
    baseline = _baseline_value(options.get("baseline", "none"))
    justification = _justification_value(
        options.get("text_justification", "middle_left"))
    if leader_label:
        center = sum(
            (item["center"] for item in measured), QVector3D()
        ) / len(measured)
        label_position = None
        leader_start = None
        leader_end = None
        if kind == "solid":
            leader_start = _visible_face_center(
                [
                    face
                    for item in measured
                    for face in item.get("visible_faces", [])
                ],
                view_basis,
            )
            # Positive offset leads outside the object, negative
            # inside it: opposite to the view up direction. The
            # displacement stays inside the reference plane, so
            # the label keeps the leader start depth along the
            # plane normal instead of gaining a separate height.
            leader_end = leader_start - view_basis[1] * offset
            label_position = leader_end
        stored_points = _stored_points(options.get("leader_points"))
        if len(stored_points) < 2:
            first = leader_start if leader_start is not None else center
            last = leader_end if leader_end is not None else (
                label_position if label_position is not None
                else center - view_basis[1] * offset)
            stored_points = [first, last]
        text_offset = _stored_vector(options.get("leader_text_offset"))
        _add_point_label(
            mesh, center, label, height, extrusion, line_width, font_family,
            offset, view_basis, color, show_lines, label_position, leader_start,
            leader_end, start_pattern, end_pattern, line_height,
            margin_ratio, symbol_scale, stored_points, text_offset,
            justification, frame_line_width, options,
            frame_fill_color, arrow_angle,
        )
    else:
        dimension_text_offset = _stored_vector(
            options.get("dimension_text_offset"))
        dimension_text_anchor = _add_edge_dimension(
            mesh, measured[0]["a"], measured[0]["b"], label,
            height, extrusion, line_width, font_family, arrow_style,
            offset, view_basis, show_lines, color,
            start_pattern, end_pattern, line_height,
            margin_ratio, symbol_scale, baseline,
            measured[0].get("reference_center"), justification,
            arrow_angle,
            underline_text_box=bool(
                options.get("underline_text_box", False)),
            frame_line_width=frame_line_width,
            underline_height=_underline_height_value(
                options, frame_line_width, height),
            text_offset=dimension_text_offset,
        )

    if kind == "edge":
        unit_value = _format_value(
            kind, value, unit_settings, decimals, show_unit
        )
        noun = "Length"
    elif kind == "face":
        unit_value = _format_value(
            kind, value, unit_settings, decimals, show_unit
        )
        noun = "Area"
    else:
        unit_value = _format_value(
            kind, value, unit_settings, decimals, show_unit
        )
        noun = "Volume"
    name = f"3D {noun} {'Total' if aggregate else 'Measurement'}: {unit_value}"
    group = Group(mesh, name=name[:60])
    group.layer = None if layer_name == DEFAULT_LAYER else layer_name
    group.ext = {
        KEY: {
            "version": 1,
            "kind": kind,
            "sources": references,
            "aggregate": bool(aggregate),
            "height": height,
            "extrusion": extrusion,
            "font": font_family,
            "unit_display": "system" if show_unit else "none",
            "decimals": decimals,
            "arrow_style": arrow_style,
            "line_width": line_width,
            "line_height": line_height,
            "text_margin": margin_ratio,
            "symbol_scale": symbol_scale,
            "arrow_angle": arrow_angle,
            "frame_line_width": frame_line_width,
            "frame_fill": bool(options.get("frame_fill", False)),
            "frame_fill_color": list(_clean_rgb(options.get(
                "frame_fill_color", (1.0, 1.0, 1.0)))),
            "frame_fill_clearance": _fill_clearance(options),
            "end_arrow_text_distance": _end_arrow_text_distance(
                options, margin_ratio * height * symbol_scale),
            "underline_text_box": bool(
                options.get("underline_text_box", False)),
            "underline_height": _underline_height_value(
                options, frame_line_width, height),
            "baseline": baseline,
            "text_justification": justification,
            "offset": offset,
            "show_lines": show_lines,
            "color_mode": color_mode,
            "color": list(color) if color is not None else None,
            "layer": layer_name,
            "view": view_name,
            "plane": _clean_plane(options.get("plane"),
                                  view_name),
        }
    }
    if leader_label:
        # The patterns, vertices and text offset are stored on
        # this leader line itself, so moving the whole line, one
        # vertex or only the text survives Update and reopening.
        group.ext[KEY]["leader_start_pattern"] = start_pattern
        group.ext[KEY]["leader_end_pattern"] = end_pattern
        group.ext[KEY]["leader_points"] = [
            _point_data(point) for point in stored_points]
        group.ext[KEY]["leader_text_offset"] = _point_data(text_offset)
        _store_leader_fields(group.ext[KEY], options, frame_line_width)
        group.ext[KEY]["text"] = label
        if text_override:
            group.ext[KEY]["leader_text_override"] = text_override
    else:
        group.ext[KEY]["dimension_text_offset"] = _point_data(
            dimension_text_offset)
        if dimension_text_anchor is not None:
            group.ext[KEY]["dimension_text_anchor"] = _point_data(
                dimension_text_anchor)
    _LIVE_LINKS[group.uid] = [source["live"] for source in sources]
    return group


def _build_callout_group(
    reference: dict, source: dict, options: dict
) -> Group:
    text = _clean_multiline_text(options.get("callout_text", ""))
    if not text:
        raise ValueError("Enter text for the 3D callout.")
    kind = reference.get("kind")
    if kind == "solid":
        points, faces = _group_world_geometry(source)
        if faces:
            anchor = _visible_face_center(faces, options["view_basis"])
        else:
            anchor, _label_center = _outside_label_position(
                points, options["view_basis"], 0.0,
                float(options["height"]), float(options["extrusion"]),
            )
    elif kind == "edge":
        a = _point(source["matrix"], source["item"].a)
        b = _point(source["matrix"], source["item"].b)
        points = [a, b]
        anchor = (a + b) * 0.5
    elif kind == "face":
        face = source["item"]
        geometry = _world_face_geometry(face, source["matrix"])
        if geometry is None:
            raise ValueError("The selected face has zero area.")
        _area, anchor, _normal = geometry
        points = [
            _point(source["matrix"], vertex.position)
            for loop in (face.loop, *face.hole_loops)
            for vertex in loop
        ]
    else:
        raise ValueError("Select edges, faces, or solid groups to create callouts.")
    right, up, normal = options["view_basis"]
    height = float(options["height"])
    extrusion = float(options["extrusion"])
    offset = float(options.get("offset", height * 1.5))
    _bounds_anchor, label_center = _outside_label_position(
        points, options["view_basis"], offset, height, extrusion,
        anchor,
    )
    color_mode = str(options.get("color_mode", "custom"))
    color = None
    if color_mode != "layer":
        raw_color = options.get("color", COLOR)
        if not isinstance(raw_color, (list, tuple)) or len(raw_color) != 3:
            raise ValueError("The callout color must contain three RGB values.")
        color = tuple(float(channel) for channel in raw_color)
        if any(not 0.0 <= channel <= 1.0 for channel in color):
            raise ValueError("Callout RGB values must be between 0 and 1.")

    mesh = Mesh()
    start_pattern, end_pattern, line_width, line_height = _line_options(
        options, height)
    margin_ratio, symbol_scale, frame_line_width, frame_fill_color, arrow_angle = _symbol_options(options)
    font_family = _preferred_font(options.get("font", ""))
    # No Leader line style: a leader is straight by default.
    # Tangential curve and hidden (arrows only) are explicit
    # leader shape choices, applied from the panel or by
    # converting a selected leader.
    shape = _leader_shape(options.get("leader_shape"))
    stored_points = _stored_points(options.get("leader_points"))
    if len(stored_points) < 2:
        stored_points = [anchor, label_center]
    else:
        # An untouched callout end created before the offset was
        # kept inside the reference plane sits at the old front
        # depth plus a normal clearance. Recognize that exact
        # generated end (or the current in-plane generated end)
        # and re-place it from the current offset, still inside
        # the plane. An explicitly moved vertex does not match
        # either generated position and is preserved exactly.
        legacy_placement = options.get(
            "_legacy_offset_placement") or {}
        legacy_offset = float(
            legacy_placement.get("offset", offset))
        legacy_height = float(
            legacy_placement.get("height", height))
        legacy_extrusion = float(
            legacy_placement.get("extrusion", extrusion))
        old_bounds_anchor, old_label_center = \
            _outside_label_position(
                points, options["view_basis"], legacy_offset,
                legacy_height, legacy_extrusion, anchor,
                legacy=True)
        _legacy_anchor, legacy_label_center = \
            _outside_label_position(
                points, options["view_basis"], legacy_offset,
                legacy_height, legacy_extrusion, anchor)
        if ((stored_points[-1] - old_label_center).length() <= 1e-5
                or (stored_points[-1]
                    - legacy_label_center).length() <= 1e-5):
            if (stored_points[0]
                    - old_bounds_anchor).length() <= 1e-5:
                stored_points[0] = anchor
            stored_points[-1] = label_center
    text_offset = _stored_vector(options.get("leader_text_offset"))
    if options.get("show_lines", True):
        anchor = stored_points[-1] + text_offset
        # Historical approach places the text box; a chosen
        # end anchor reroutes only the termination to its
        # point on that box, as in _add_point_label.
        legacy_draw = _leader_draw_points(
            stored_points, anchor, options, normal, up)
        if len(legacy_draw) >= 2:
            arrow_dir, start_inward, start_side, extent = \
                _leader_arrow_axes(
                    stored_points, anchor, normal, up,
                    start_pattern,
                    bool(options.get(
                        "leader_start_arrow_normal_plane", False)),
                    bool(options.get(
                        "leader_end_arrow_normal_plane", True)),
                    legacy_draw, options)
            text_dir = right if QVector3D.dotProduct(
                arrow_dir, right) >= 0 else -right
            prepared = _prepare_leader_text(
                anchor, text_dir, up, normal, text, height,
                extrusion, font_family, color, end_pattern,
                line_width, line_height, margin_ratio,
                symbol_scale, arrow_dir,
                _justification_value(
                    options.get("text_justification",
                                "middle_left")),
                frame_line_width=frame_line_width,
                frame_fill_color=frame_fill_color,
                end_arrow_normal_plane=bool(options.get(
                    "leader_end_arrow_normal_plane", True)),
                arrow_angle=arrow_angle,
                embrace_mode=_embrace_mode(options),
                frame_fill_clearance=_fill_clearance(options),
                end_arrow_text_distance=_end_arrow_text_distance(
                    options),
                underline_text_box=bool(
                    options.get("underline_text_box", False)),
                underline_height=_underline_height_value(
                    options, frame_line_width, height),
                end_anchor=_end_anchor(options),
                approach_origin=_leader_approach_origin(
                    stored_points, text_offset))
            path, draw, termination = _leader_route(
                stored_points, anchor, prepared, options,
                normal, up, text_offset)
            if shape != "hidden":
                _add_leader_segments(
                    mesh, draw, termination, line_width, color,
                    line_height, up, normal, options, path=draw)
            if prepared["end_anchor"] is not None:
                start_inward, start_side, extent = \
                    _leader_start_axes(
                        path, draw, options, normal, up)
            _add_pattern(mesh, draw[0], start_inward,
                         start_side, normal,
                         start_pattern, height, line_width, line_height,
                         color, margin_ratio, symbol_scale, extent,
                         frame_line_width=frame_line_width,
                         arrow_normal_plane=bool(options.get(
                             "leader_start_arrow_normal_plane",
                             False)),
                         fill_color=frame_fill_color,
                         arrow_angle=arrow_angle)
            _draw_leader_text(mesh, prepared)
    else:
        _width, _bh, _center = _add_justified_text(
            mesh, text, label_center + text_offset, right, up, normal,
            height, extrusion, font_family, color,
            _justification_value(
                options.get("text_justification", "middle_left")))
        if options.get("underline_text_box"):
            _add_text_box_underline(
                mesh, _center, right, up, normal, _width, _bh,
                frame_line_width, height, color,
                max(line_height, extrusion),
                underline_height=_underline_height_value(
                    options, frame_line_width, height))
    # Every face was already colored as built. Do not repaint
    # the whole mesh with the main color here: that erased the
    # frame fill color the user picked.
    layer_name = str(options.get("layer", DEFAULT_LAYER))
    group = Group(
        mesh, name=f"3D Callout: {text.splitlines()[0]}"[:60])
    group.layer = None if layer_name == DEFAULT_LAYER else layer_name
    group.ext = {
        KEY: {
            "version": 1,
            "kind": "callout",
            "sources": [reference],
            "text": text,
            "height": height,
            "extrusion": extrusion,
            "font": font_family,
            "offset": offset,
            "show_lines": bool(options.get("show_lines", True)),
            "leader_shape": shape,
            "leader_section_length": float(
                options.get("leader_section_length", 0.30)),
            "leader_section_gap": float(
                options.get("leader_section_gap", 0.15)),
            "leader_curve_bulge": float(
                options.get("leader_curve_bulge", 0.18)),
            "leader_curve_segments": int(
                options.get("leader_curve_segments", 24)),
            "frame_line_width": frame_line_width,
            "frame_fill": bool(options.get("frame_fill", False)),
            "frame_fill_color": list(_clean_rgb(options.get(
                "frame_fill_color", (1.0, 1.0, 1.0)))),
            "frame_fill_clearance": _fill_clearance(options),
            "end_arrow_text_distance": _end_arrow_text_distance(
                options, margin_ratio * height * symbol_scale),
            "underline_text_box": bool(
                options.get("underline_text_box", False)),
            "underline_height": _underline_height_value(
                options, frame_line_width, height),
            "leader_start_pattern": start_pattern,
            "leader_end_pattern": end_pattern,
            "leader_start_arrow_normal_plane": bool(
                options.get(
                    "leader_start_arrow_normal_plane", False)),
            "leader_end_arrow_normal_plane": bool(
                options.get(
                    "leader_end_arrow_normal_plane", True)),
            "leader_embrace_mode": _embrace_mode(options),
            **({"leader_end_anchor": _end_anchor(options)}
               if _end_anchor(options) is not None else {}),
            "leader_points": [_point_data(point)
                              for point in stored_points],
            "leader_text_offset": _point_data(text_offset),
            "line_width": line_width,
            "line_height": line_height,
            "text_margin": margin_ratio,
            "symbol_scale": symbol_scale,
            "arrow_angle": arrow_angle,
            "frame_line_width": frame_line_width,
            "text_justification": _justification_value(
                options.get("text_justification", "middle_left")),
            "color_mode": color_mode,
            "color": list(color) if color is not None else None,
            "layer": layer_name,
            "view": str(options.get("view", "top")),
            "plane": _clean_plane(
                options.get("plane"),
                options.get("view", "top")),
        }
    }
    _LIVE_LINKS[group.uid] = [source["live"]]
    return group


def _as_point(value):
    if value is None:
        return None
    if callable(value):
        try:
            value = value()
        except Exception:
            return None
    try:
        return QVector3D(value)
    except Exception:
        pass
    try:
        return QVector3D(float(value[0]), float(value[1]),
                         float(value[2]) if len(value) > 2 else 0.0)
    except Exception:
        pass
    coords = []
    for name in ("x", "y", "z"):
        item = getattr(value, name, None)
        if callable(item):
            item = item()
        coords.append(float(item) if item is not None else 0.0)
    return QVector3D(*coords)


def _native_dimension_segments(item):
    """Read a native 2D dimension defensively across host versions."""
    segments = []
    for first_name, second_name in (
            ("p1", "p2"), ("start", "end"), ("a", "b"),
            ("point1", "point2"), ("origin", "target")):
        first = _as_point(getattr(item, first_name, None))
        second = _as_point(getattr(item, second_name, None))
        if first is not None and second is not None:
            segments.append((first, second))
            break
    points = getattr(item, "points", None)
    if callable(points):
        points = points()
    if isinstance(points, (list, tuple)) and len(points) >= 2:
        converted = [_as_point(point) for point in points]
        converted = [point for point in converted if point is not None]
        segments.extend(zip(converted, converted[1:]))
    text = ""
    for name in ("text", "label", "value_text", "caption"):
        value = getattr(item, name, None)
        if callable(value):
            value = value()
        if isinstance(value, str) and value.strip():
            text = value.strip()
            break
    return segments, text


def _collect_selected_linework(scene):
    """Collect selected 2D dimension or leader linework in world space.

    A native dimension object is read through its point attributes
    when the host exposes one. The common drawn form - a group of
    loose lines, optionally with a 3D-text label - is read from its
    edges, preserving every segment. Selected loose edges work too.
    The original 2D linework is never removed.
    """
    selection = list(getattr(scene, "selection", ()) or ())
    if not selection:
        raise ValueError(
            "Select a 2D dimension, a group of lines, or loose lines first.")
    segments = []
    texts = []
    for item in selection:
        if isinstance(item, Group):
            for group, _path, matrix in _walk_group(item):
                text3d = getattr(group, "text3d", None)
                if isinstance(text3d, dict) and str(text3d.get("text", "")).strip():
                    texts.append(str(text3d["text"]).strip())
                mesh = getattr(group, "mesh", None)
                if mesh is None:
                    continue
                for edge in getattr(mesh, "edges", ()) or ():
                    a = _point(matrix, edge.a)
                    b = _point(matrix, edge.b)
                    if (b - a).length() > 1e-9:
                        segments.append((a, b))
                if not getattr(mesh, "edges", None):
                    for face in getattr(mesh, "faces", ()) or ():
                        loop = list(getattr(face, "loop", ()) or ())
                        points = [_point(matrix, vertex.position)
                                  for vertex in loop]
                        segments.extend(
                            (a, b) for a, b in zip(points, points[1:] + points[:1])
                            if (b - a).length() > 1e-9)
            name = str(getattr(item, "name", "") or "").strip()
            if name and name.lower() not in {"group", "dimension", "leader"}:
                texts.append(name)
        elif isinstance(item, Edge):
            found = False
            for location in _mesh_locations(scene):
                if item in (location["mesh"].edges or ()):
                    segments.append((_point(location["matrix"], item.a),
                                     _point(location["matrix"], item.b)))
                    found = True
                    break
            if not found:
                segments.append((_as_point(item.a), _as_point(item.b)))
        else:
            native_segments, native_text = _native_dimension_segments(item)
            segments.extend(native_segments)
            if native_text:
                texts.append(native_text)
    # Nearby native 2D labels often carry the dimension value.
    if segments and not texts:
        center = sum((a + b for a, b in segments), QVector3D()) / (2 * len(segments))
        labels = []
        for label in getattr(scene, "text_labels", ()) or ():
            text = str(getattr(label, "text", "") or "").strip()
            anchor = _as_point(getattr(label, "anchor", None))
            if text and anchor is not None:
                labels.append(((anchor - center).length(), text))
        if labels:
            texts.append(min(labels)[1])
    unique = []
    seen = set()
    for a, b in segments:
        if a is None or b is None or (b - a).length() <= 1e-9:
            continue
        key = tuple(sorted((tuple(round(v, 9) for v in (a.x(), a.y(), a.z())),
                            tuple(round(v, 9) for v in (b.x(), b.y(), b.z())))))
        if key not in seen:
            seen.add(key)
            unique.append((a, b))
    if not unique:
        raise ValueError(
            "The selection contains no readable 2D dimension or line group. "
            "Select its lines or the group that contains them.")
    return unique, (texts[0] if texts else "")


def _ordered_chain(segments):
    """Order connected segments into one leader path when possible."""
    remaining = list(segments)
    first = remaining.pop(0)
    points = [first[0], first[1]]
    while remaining:
        progressed = False
        for index, (a, b) in enumerate(remaining):
            if (a - points[-1]).length() <= 1e-7:
                points.append(b)
            elif (b - points[-1]).length() <= 1e-7:
                points.append(a)
            elif (b - points[0]).length() <= 1e-7:
                points.insert(0, a)
            elif (a - points[0]).length() <= 1e-7:
                points.insert(0, b)
            else:
                continue
            remaining.pop(index)
            progressed = True
            break
        if not progressed:
            # Disconnected strokes stay separate beams; the caller
            # still patterns the extreme ends of the whole group.
            break
    return points, remaining


def _build_converted_group(kind, segments, text, options):
    """Build a solid 3D dimension or leader from 2D linework."""
    height = float(options.get("height", 0.1))
    extrusion = float(options.get("extrusion", max(height * 0.1, 0.001)))
    start_pattern, end_pattern, line_width, line_height = _line_options(
        options, height, leader=(kind == "converted_leader"))
    margin_ratio, symbol_scale, frame_line_width, frame_fill_color, arrow_angle = _symbol_options(options)
    # Do not inherit the original 2D dimension font: empty and
    # system-default names become Segoe UI, with Arial next in line
    # inside the text builder fallback.
    font_family = _preferred_font(options.get("font", ""))
    color_mode = str(options.get("color_mode", "custom"))
    color = None
    if color_mode != "layer":
        raw = options.get("color", COLOR)
        color = tuple(float(channel) for channel in raw)
    view_basis = options.get("view_basis") or _view_basis(
        str(options.get("view", "top")), None)
    _right, up, view_normal = view_basis
    mesh = Mesh()

    baseline = _baseline_value(options.get("baseline", "none"))
    show_lines = bool(options.get("show_lines", True))
    if kind == "converted_dimension":
        main_index = max(
            range(len(segments)),
            key=lambda index: (segments[index][1]
                               - segments[index][0]).length())
        a, b = segments[main_index]
        direction = _unit(b - a)
        side = up - direction * QVector3D.dotProduct(up, direction)
        if side.length() <= 1e-8:
            side = QVector3D.crossProduct(view_normal, direction)
        side = _unit(side)
        normal = _unit(QVector3D.crossProduct(direction, side))
        label = str(text or "").strip()
        if not label:
            from core import units
            settings = units.model_units()
            label = _format_value(
                "edge", (b - a).length(), settings,
                int(options.get("decimals", settings["precision"])),
                options.get("unit_display", "system") == "system")
        reading = direction if QVector3D.dotProduct(
            direction, _right) >= 0 else -direction
        glyph_up = _unit(QVector3D.crossProduct(view_normal, reading))
        midpoint = (a + b) * 0.5
        if baseline == "none" or not show_lines:
            # Historical drawing: every original segment solid,
            # text floating above the main line, no baseline
            # under it.
            text_center = (midpoint + side * (height * 1.22)
                           - glyph_up * (height * 0.5))
        else:
            extra = 0.0
            if options.get("underline_text_box"):
                gap, thickness = _underline_metrics(
                    frame_line_width, height,
                    _underline_height_value(
                        options, frame_line_width, height))
                extra = gap + thickness
            text_center = _seated_text_center(
                midpoint, side, glyph_up, height, line_width,
                label, _justification_value(
                    options.get("text_justification",
                                "middle_left")),
                extra_clearance=extra)
        dimension_text_offset = _stored_vector(
            options.get("dimension_text_offset"))
        text_center = text_center + dimension_text_offset
        text_mesh = Mesh()
        label_width, _label_height, text_center = _add_justified_text(
            text_mesh, label, text_center, reading, glyph_up,
            view_normal, height, extrusion, font_family, color,
            _justification_value(
                options.get("text_justification", "middle_left")))
        # Show lines governs the whole converted dimension:
        # off leaves only the text (and its underline, when
        # enabled), with no segment, baseline or extension
        # beam and no arrows. Old converted groups store no
        # setting and keep lines and arrows.
        if show_lines:
            for index, (first, second) in enumerate(segments):
                if index == main_index and baseline == "interrupted":
                    _add_baseline_beams(
                        mesh, a, b, direction, side, normal, baseline,
                        label_width, height, line_width, line_height,
                        color,
                        gap_center=midpoint + direction
                        * QVector3D.dotProduct(
                            text_center - midpoint, direction))
                else:
                    # Complete keeps the main segment as one beam
                    # passing under the text projection; extension
                    # segments are always drawn whole.
                    _add_box_beam(mesh, first, second, line_width,
                                  color, line_height, side, normal)
            _add_pattern(
                mesh, a, direction, side, view_normal,
                start_pattern, height, line_width, line_height,
                color, margin_ratio, symbol_scale,
                (b - a).length() * 0.45,
                frame_line_width=frame_line_width,
                arrow_angle=arrow_angle)
            _add_pattern(
                mesh, b, -direction, side, view_normal,
                end_pattern, height, line_width, line_height,
                color, margin_ratio, symbol_scale,
                (b - a).length() * 0.45,
                frame_line_width=frame_line_width,
                arrow_angle=arrow_angle)
        if options.get("underline_text_box"):
            _add_text_box_underline(
                mesh, text_center, reading, glyph_up, view_normal,
                label_width, _label_height, frame_line_width,
                height, color, max(line_height, extrusion),
                underline_height=_underline_height_value(
                    options, frame_line_width, height))
        for face in text_mesh.faces:
            result = mesh.add_face(face.vertices,
                                   hole_loops=face.holes or None)
            _set_face_color(result, color)
        name = f"3D Dimension: {label}"
    elif kind == "converted_leader":
        # Stored vertices win over the original linework: they
        # are what Move whole leader / Start point only edited.
        stored_points = _stored_points(options.get("leader_points"))
        if len(stored_points) >= 2:
            points = stored_points
            disconnected = _stored_segments(
                options.get("disconnected_segments"))
        else:
            points, disconnected = _ordered_chain(segments)
        text_offset = _stored_vector(options.get("leader_text_offset"))
        label = _clean_multiline_text(text)
        all_segments = list(zip(points, points[1:])) + disconnected
        anchor = points[-1] + text_offset
        shape = _leader_shape(options.get("leader_shape"))
        # Historical approach places the text box; a chosen
        # end anchor reroutes only the termination to its
        # point on that box. No label means no text box, so
        # the end symbol keeps the historical line end.
        legacy_draw = _leader_draw_points(
            points, anchor, options, view_normal, up)
        arrow_dir, start_inward, start_side, extent = \
            _leader_arrow_axes(
                points, anchor, view_normal, up,
                start_pattern,
                bool(options.get(
                    "leader_start_arrow_normal_plane", False)),
                bool(options.get(
                    "leader_end_arrow_normal_plane", True)),
                legacy_draw, options)
        prepared = None
        if label and _end_anchor(options) is not None:
            text_dir = _right if QVector3D.dotProduct(
                arrow_dir, _right) >= 0 else -_right
            prepared = _prepare_leader_text(
                anchor, text_dir, up, view_normal, label,
                height, extrusion, font_family, color,
                end_pattern, line_width, line_height,
                margin_ratio, symbol_scale, arrow_dir,
                _justification_value(
                    options.get("text_justification",
                                "middle_left")),
                frame_line_width=frame_line_width,
                frame_fill_color=frame_fill_color,
                end_arrow_normal_plane=bool(options.get(
                    "leader_end_arrow_normal_plane", True)),
                arrow_angle=arrow_angle,
                embrace_mode=_embrace_mode(options),
                frame_fill_clearance=_fill_clearance(options),
                end_arrow_text_distance=_end_arrow_text_distance(
                    options),
                underline_text_box=bool(
                    options.get("underline_text_box", False)),
                underline_height=_underline_height_value(
                    options, frame_line_width, height),
                end_anchor=_end_anchor(options),
                approach_origin=_leader_approach_origin(
                    points, text_offset))
        if prepared is not None:
            path, draw, termination = _leader_route(
                points, anchor, prepared, options,
                view_normal, up, text_offset)
            start_inward, start_side, extent = \
                _leader_start_axes(
                    path, draw, options, view_normal, up)
        else:
            path, draw, termination = None, legacy_draw, anchor
        first_dir = _unit(draw[1] - draw[0])
        side = up - first_dir * QVector3D.dotProduct(up, first_dir)
        if side.length() <= 1e-8:
            side = QVector3D.crossProduct(view_normal, first_dir)
        side = _unit(side)
        normal = _unit(QVector3D.crossProduct(first_dir, side))
        if shape != "hidden":
            if prepared is not None:
                # Straight, sectionable and tangential shapes
                # all draw the routed path to the termination;
                # disconnected segments keep their shape rule.
                _add_leader_segments(
                    mesh, draw, termination, line_width, color,
                    line_height, side, view_normal, options,
                    path=draw)
                if shape == "sectionable_lines":
                    for first, second in disconnected:
                        for piece_first, piece_second in \
                                _sectionable_segments(
                                    [first, second],
                                    options.get(
                                        "leader_section_length", 0.30),
                                    options.get(
                                        "leader_section_gap", 0.15)):
                            _add_box_beam(
                                mesh, piece_first, piece_second,
                                line_width, color, line_height,
                                side, normal)
                elif shape == "straight":
                    for first, second in disconnected:
                        _add_box_beam(
                            mesh, first, second, line_width,
                            color, line_height, side, normal)
            elif shape in {"tangential_curve", "sectionable_lines"}:
                _add_leader_segments(mesh, draw, anchor, line_width,
                                     color, line_height, side,
                                     view_normal, options)
                if shape == "sectionable_lines":
                    for first, second in disconnected:
                        for piece_first, piece_second in \
                                _sectionable_segments(
                                    [first, second],
                                    options.get(
                                        "leader_section_length", 0.30),
                                    options.get(
                                        "leader_section_gap", 0.15)):
                            _add_box_beam(
                                mesh, piece_first, piece_second,
                                line_width, color, line_height,
                                side, normal)
            elif len(points) == 2 and not disconnected:
                # Two-vertex converted leader: the moved text
                # replaces the old text end, with no invented
                # intermediate angle at that old end.
                _add_box_beam(mesh, points[0], anchor, line_width,
                              color, line_height, side, normal)
            else:
                for first, second in all_segments:
                    _add_box_beam(mesh, first, second, line_width, color,
                                  line_height, side, normal)
                if label and (anchor - points[-1]).length() > 1e-9:
                    _add_box_beam(mesh, points[-1], anchor,
                                  line_width, color, line_height,
                                  side, normal)
        _add_pattern(mesh, draw[0], start_inward, start_side,
                     view_normal,
                     start_pattern, height, line_width, line_height,
                     color, margin_ratio, symbol_scale, extent,
                     frame_line_width=frame_line_width,
                     arrow_normal_plane=bool(options.get(
                         "leader_start_arrow_normal_plane", False)),
                     fill_color=frame_fill_color,
                     arrow_angle=arrow_angle)
        if label:
            if prepared is not None:
                _draw_leader_text(mesh, prepared)
            else:
                text_dir = _right if QVector3D.dotProduct(
                    arrow_dir, _right) >= 0 else -_right
                _add_leader_text(
                    mesh, anchor, text_dir, up, view_normal,
                    label, height, extrusion, font_family, color,
                    end_pattern, line_width, line_height,
                    margin_ratio, symbol_scale, arrow_dir,
                    _justification_value(
                        options.get("text_justification",
                                    "middle_left")),
                    frame_line_width=frame_line_width,
                    frame_fill_color=frame_fill_color,
                    end_arrow_normal_plane=bool(options.get(
                        "leader_end_arrow_normal_plane", True)),
                    arrow_angle=arrow_angle,
                    embrace_mode=_embrace_mode(options),
                    frame_fill_clearance=_fill_clearance(options),
                    end_arrow_text_distance=(
                        _end_arrow_text_distance(options)),
                    underline_text_box=bool(
                        options.get("underline_text_box", False)),
                    underline_height=_underline_height_value(
                        options, frame_line_width, height))
        else:
            # The end symbol follows
            # the final approach (curve tangent when curved).
            end_inward = -arrow_dir
            end_side = side
            _add_pattern(mesh, draw[-1], end_inward, end_side,
                         view_normal,
                         end_pattern, height, line_width, line_height,
                         color, margin_ratio, symbol_scale,
                         (points[-1] - points[-2]).length() * 0.95,
                         frame_line_width=frame_line_width,
                         arrow_normal_plane=bool(options.get(
                             "leader_end_arrow_normal_plane",
                             True)),
                         fill_color=frame_fill_color,
                         arrow_angle=arrow_angle)
        name = (f"3D Leader: {label.splitlines()[0]}" if label
                else "3D Leader Line")
    else:
        raise ValueError("Unknown converted annotation kind.")

    layer_name = str(options.get("layer", DEFAULT_LAYER))
    group = Group(mesh, name=name[:60])
    group.layer = None if layer_name == DEFAULT_LAYER else layer_name
    group.ext = {KEY: {
        "version": 1,
        "kind": kind,
        "segments": [[[a.x(), a.y(), a.z()], [b.x(), b.y(), b.z()]]
                     for a, b in (all_segments
                                  if kind == "converted_leader"
                                  else segments)],
        "text": (_clean_multiline_text(text)
                 if kind == "converted_leader"
                 else str(text or "").strip()),
        "height": height,
        "extrusion": extrusion,
        "font": font_family,
        "line_width": line_width,
        "line_height": line_height,
        "text_margin": margin_ratio,
        "symbol_scale": symbol_scale,
        "arrow_angle": arrow_angle,
        "baseline": baseline,
        "text_justification": _justification_value(
            options.get("text_justification", "middle_left")),
        "color_mode": color_mode,
        "color": list(color) if color is not None else None,
        "layer": layer_name,
        "view": str(options.get("view", "top")),
        "plane": _clean_plane(options.get("plane"),
                              options.get("view", "top")),
        "decimals": int(options.get("decimals", 2)),
        "unit_display": str(options.get("unit_display", "system")),
        "end_arrow_text_distance": _end_arrow_text_distance(
            options, margin_ratio * height * symbol_scale),
        "underline_text_box": bool(
            options.get("underline_text_box", False)),
        "underline_height": _underline_height_value(
                options, frame_line_width, height),
        "frame_fill": bool(options.get("frame_fill", False)),
        "frame_fill_color": list(_clean_rgb(
            options.get("frame_fill_color", (1.0, 1.0, 1.0)))),
        "frame_fill_clearance": _fill_clearance(options),
        "frame_line_width": frame_line_width,
    }}
    if kind == "converted_leader":
        # The patterns, vertices and text offset are stored on
        # this leader line itself.
        group.ext[KEY]["leader_start_pattern"] = start_pattern
        group.ext[KEY]["leader_end_pattern"] = end_pattern
        group.ext[KEY]["leader_points"] = [
            _point_data(point) for point in points]
        group.ext[KEY]["disconnected_segments"] = [
            [_point_data(a), _point_data(b)] for a, b in disconnected]
        group.ext[KEY]["leader_text_offset"] = _point_data(text_offset)
        _store_leader_fields(group.ext[KEY], options, frame_line_width)
    else:
        group.ext[KEY]["show_lines"] = show_lines
        group.ext[KEY]["dimension_text_offset"] = _point_data(
            dimension_text_offset)
        group.ext[KEY]["dimension_text_anchor"] = _point_data(
            text_center)
    return group


def _default_options() -> dict:
    """Panel defaults, used only if no panel has been created yet."""
    return {
        "leader_start_pattern": "closed_arrow",
        "leader_end_pattern": "closed_arrow",
        "leader_start_arrow_normal_plane": False,
        "leader_end_arrow_normal_plane": True,
        "leader_embrace_mode": "pair",
        # Middle left: where the leader already terminated
        # on the usual approach from the left.
        "leader_end_anchor": "middle_left",
        "baseline": "none",
        "text_justification": "middle_left",
        "line_width": 0.0025,
        "line_height": 0.0025,
        "height": 0.10,
        "extrusion": 0.01,
        "offset": 0.15,
        "text_margin": 0.60,
        "symbol_scale": 1.0,
        "arrow_angle": DEFAULT_ARROW_ANGLE,
        "plane": "xy",
        "view": "top",
        "leader_text": "",
        "callout_text": "",
        "leader_shape": "straight",
        "leader_curve_bulge": 0.18,
        "leader_curve_segments": 24,
        "leader_section_length": 0.30,
        "leader_section_gap": 0.15,
        "frame_line_width": 0.0025,
        "frame_fill": False,
        "frame_fill_color": [1.0, 1.0, 1.0],
        "frame_fill_clearance": 0.30,
        # Historical gap at the default text height 0.10,
        # text margin 0.60 and symbol scale 1: the drawing
        # is unchanged until the distance is edited. Zero
        # touches the text box.
        "end_arrow_text_distance": 0.06,
        "underline_text_box": False,
        "underline_height": DEFAULT_UNDERLINE_HEIGHT,
        "font": SAFE_TEXT_FONTS[0],
        "color_mode": "custom",
        "color": list(COLOR),
        "show_lines": True,
        "unit_display": "system",
        "decimals": 2,
        "arrow_style": "closed",
    }

# Dimension styles are named preference presets belonging to
# one specific file. They are saved only in that file scene
# plugin_data, under this plugin key, never in the program, a
# per-user folder, or any other open file. Saving the file
# therefore saves its styles with it, and reopening that file
# loads only its own styles. The leader/callout text is
# content, and the layer belongs to the active document, so
# neither is part of a style.
DEFAULT_STYLE_NAME = "Default"
_STYLE_PREFERENCE_KEYS = (
    "leader_start_pattern",
    "leader_end_pattern",
    "leader_start_arrow_normal_plane",
    "leader_end_arrow_normal_plane",
    "leader_embrace_mode",
    "leader_end_anchor",
    "baseline",
    "text_justification",
    "line_width",
    "line_height",
    "height",
    "extrusion",
    "offset",
    "text_margin",
    "symbol_scale",
    "arrow_angle",
    "plane",
    "view",
    "leader_shape",
    "leader_curve_bulge",
    "leader_curve_segments",
    "leader_section_length",
    "leader_section_gap",
    "frame_line_width",
    "frame_fill",
    "frame_fill_color",
    "frame_fill_clearance",
    "end_arrow_text_distance",
    "underline_text_box",
    "underline_height",
    "font",
    "color_mode",
    "color",
    "show_lines",
    "unit_display",
    "decimals",
)


def _style_preferences(options: dict) -> dict:
    """Whitelisted, plugin-data-safe copy of panel preferences."""
    prefs = {}
    for key in _STYLE_PREFERENCE_KEYS:
        if key not in options:
            continue
        value = options[key]
        if key in {"color", "frame_fill_color"}:
            value = list(_clean_rgb(
                value, COLOR if key == "color" else (1.0, 1.0, 1.0)))
        elif isinstance(value, bool) or value is None:
            pass
        elif isinstance(value, (int, float)):
            value = float(value) if key not in {
                "decimals", "leader_curve_segments"} else int(value)
        else:
            value = str(value)
        prefs[key] = value
    # A style saved while the removed dimension-text-only
    # option existed meant no dimension lines or arrows;
    # Show lines now governs that alone, so translate it
    # instead of resurrecting the lines. The old key itself
    # is never written back.
    if options.get("dimension_text_only"):
        prefs["show_lines"] = False
    # The plane is the style choice; a legacy saved view only
    # seeds it and is then dropped, so the two never disagree.
    if "leader_shape" in prefs:
        prefs["leader_shape"] = _leader_shape(prefs["leader_shape"])
    if "leader_embrace_mode" in prefs:
        prefs["leader_embrace_mode"] = _embrace_mode_value(
            prefs["leader_embrace_mode"])
    if "leader_end_anchor" in prefs:
        anchor = _end_anchor_value(prefs["leader_end_anchor"])
        if anchor is None:
            # A style saved before the control (or damaged)
            # carries no anchor; applying it then uses the
            # factory Middle left, like every other field.
            prefs.pop("leader_end_anchor", None)
        else:
            prefs["leader_end_anchor"] = anchor
    prefs["plane"] = _clean_plane(prefs.get("plane"),
                                  prefs.get("view"))
    prefs.pop("view", None)
    return prefs


def _clean_dimension_styles(raw) -> dict:
    """Saved styles by name; damaged entries are ignored."""
    styles = {}
    if not isinstance(raw, dict):
        return styles
    for name, prefs in raw.items():
        name = str(name).strip()
        if not name or name == DEFAULT_STYLE_NAME:
            continue
        if isinstance(prefs, dict):
            styles[name] = _style_preferences(prefs)
    return styles


def _dimension_style_store(scene) -> tuple[dict, str]:
    """Styles and current style saved in this file only.

    The store is ``scene.plugin_data[KEY]`` in the owning file:
    ``{"styles": {name: preferences}, "current_style": name}``.
    A missing or damaged store reads as no saved styles; this
    function never creates plugin data merely by reading it.
    """
    if scene is None:
        return {}, DEFAULT_STYLE_NAME
    plugin_data = getattr(scene, "plugin_data", None)
    if not isinstance(plugin_data, dict):
        return {}, DEFAULT_STYLE_NAME
    entry = plugin_data.get(KEY)
    if not isinstance(entry, dict):
        return {}, DEFAULT_STYLE_NAME
    styles = _clean_dimension_styles(entry.get("styles"))
    current = str(entry.get("current_style") or "").strip()
    if current != DEFAULT_STYLE_NAME and current not in styles:
        current = DEFAULT_STYLE_NAME
    return styles, current


def _load_dimension_styles(scene=None) -> dict:
    """Styles saved in the given file scene, and no other file."""
    return _dimension_style_store(scene)[0]


def _write_dimension_style_store(scene, styles: dict,
                                 current_style: str) -> None:
    """Write styles into this file plugin_data, preserving data.

    Other plugin_data keys and other keys already stored under
    this plugin key are kept. Nothing is written to the program
    or to any other open file. Raises ValueError when there is
    no file scene able to own the styles.
    """
    if scene is None:
        raise ValueError(
            "Open a file before saving a dimension style in it.")
    plugin_data = getattr(scene, "plugin_data", None)
    if plugin_data is None:
        plugin_data = {}
        try:
            scene.plugin_data = plugin_data
        except Exception as exc:
            raise ValueError(
                "This file does not expose plugin data for "
                "saving dimension styles.") from exc
    if not isinstance(plugin_data, dict):
        raise ValueError(
            "This file plugin data cannot hold dimension styles.")
    entry = plugin_data.get(KEY)
    if entry is None:
        entry = {}
    if not isinstance(entry, dict):
        raise ValueError(
            "This file already has incompatible Dimensions 3D "
            "plugin data, so its styles were not overwritten.")
    cleaned = {
        name: _style_preferences(prefs)
        for name, prefs in sorted(
            _clean_dimension_styles(styles).items())
    }
    current = str(current_style or "").strip()
    if current != DEFAULT_STYLE_NAME and current not in cleaned:
        current = DEFAULT_STYLE_NAME
    # Mutate the existing entry in place: its identity is part
    # of how the panel tells one open file from another, and
    # preserving it avoids mistaking our own write for a tab
    # switch. Unrelated keys in the entry stay untouched.
    entry["styles"] = cleaned
    entry["current_style"] = current
    plugin_data[KEY] = entry


def _save_dimension_styles(scene, styles: dict,
                           current_style: str = DEFAULT_STYLE_NAME) -> None:
    """Save styles in the given file scene plugin_data only."""
    _write_dimension_style_store(scene, styles, current_style)



# Export/import carries a style between files as a JSON style
# file chosen by the user. Importing writes only into the
# active file plugin_data, like Save style; exporting reads
# only the active file style (or the panel, for a new name).
# Nothing is stored in the program either way.
STYLE_FILE_FORMAT = "dimensions_3d_style"


def _style_export_payload(name: str, preferences: dict) -> dict:
    """JSON-safe payload for one exported dimension style."""
    return {
        "format": STYLE_FILE_FORMAT,
        "name": str(name),
        "preferences": _style_preferences(preferences),
    }


def _parse_imported_styles(data) -> tuple[dict, str]:
    """Styles and preferred current name from a style file.

    Accepts one exported style (name + preferences), a store
    with several styles, or a bare preferences object. The
    protected Default name imports as "Imported style", since
    Default itself is the factory style of every file.
    Raises ValueError when no usable style is present.
    """
    if not isinstance(data, dict):
        raise ValueError("The style file does not hold a style.")
    raw_styles = data.get("styles")
    if isinstance(raw_styles, dict) and raw_styles:
        styles = {}
        for name, prefs in raw_styles.items():
            name = str(name).strip()
            if not name or not isinstance(prefs, dict):
                continue
            if name == DEFAULT_STYLE_NAME:
                name = "Imported style"
            styles[name] = _style_preferences(prefs)
        if not styles:
            raise ValueError("The style file holds no usable style.")
        current = str(data.get("current_style") or "").strip()
        if current == DEFAULT_STYLE_NAME:
            current = "Imported style"
        if current not in styles:
            current = sorted(styles)[0]
        return styles, current
    prefs = data.get("preferences")
    if isinstance(prefs, dict):
        name = str(data.get("name") or "").strip() or "Imported style"
        if name == DEFAULT_STYLE_NAME:
            name = "Imported style"
        return {name: _style_preferences(prefs)}, name
    if any(key in data for key in _STYLE_PREFERENCE_KEYS):
        return {"Imported style": _style_preferences(data)}, \
            "Imported style"
    raise ValueError("The style file does not hold a style.")


def _resolved(value):
    """Resolve a host attribute that may be a bound method."""
    if callable(value):
        try:
            return value()
        except Exception:
            return None
    return value


def _host_sources(app, viewport=None) -> list:
    """App, its window and viewport, callables resolved."""
    sources = [app]
    if app is not None:
        sources.append(_resolved(getattr(app, "window", None)))
    if viewport is not None:
        sources.append(viewport)
    if app is not None:
        sources.append(_resolved(getattr(app, "viewport", None)))
    unique = []
    for source in sources:
        if source is not None and not any(
                source is item for item in unique):
            unique.append(source)
    return unique


def _active_document(app, viewport=None):
    """Active open file, console-confirmed host API.

    ``window.documents()`` lists the open Document objects and
    ``window.active_document()`` returns the active one. A
    Document carries path, display_name, untitled_no and
    viewport; it has no scene attribute of its own.
    """
    for source in _host_sources(app, viewport):
        method = getattr(source, "active_document", None)
        if callable(method):
            try:
                document = method()
            except Exception:
                document = None
            if document is not None:
                return document
    return None


def _document_viewport(document):
    if document is None:
        return None
    return _resolved(getattr(document, "viewport", None))


def _viewport_scene(viewport):
    if viewport is None:
        return None
    for attr in ("scene", "model"):
        scene = _resolved(getattr(viewport, attr, None))
        if scene is not None:
            return scene
    return None


def _document_scene(document):
    """Scene behind a Document, via its own viewport."""
    scene = _viewport_scene(_document_viewport(document))
    if scene is not None:
        return scene
    if document is not None:
        for attr in ("scene", "model"):
            scene = _resolved(getattr(document, attr, None))
            if scene is not None:
                return scene
    return None


def _active_viewport(app, fallback=None):
    """Viewport of the active file, not a stale program viewport."""
    viewport = _document_viewport(_active_document(app, fallback))
    if _viewport_scene(viewport) is not None:
        return viewport
    if fallback is not None and _viewport_scene(fallback) is not None:
        return fallback
    if app is not None:
        viewport = _resolved(getattr(app, "viewport", None))
        if viewport is not None:
            return viewport
    return fallback


def _document_label(document) -> str:
    if document is None:
        return ""
    for attr in ("path", "display_name", "import_name"):
        value = _resolved(getattr(document, attr, None))
        if isinstance(value, str) and value:
            return value
    return ""


def _file_identity(scene, document=None):
    """Identity of one open file, not just its scene object.

    Open files can share a scene object whose contents and
    plugin_data are swapped per tab, so the identity also
    carries the document, its label and the plugin_data dicts:
    a swapped document changes at least one of them.
    """
    if scene is None:
        return None
    plugin_data = getattr(scene, "plugin_data", None)
    entry = plugin_data.get(KEY) if isinstance(
        plugin_data, dict) else None
    return (
        id(document) if document is not None else None,
        _document_label(document),
        getattr(document, "untitled_no", None)
        if document is not None else None,
        id(scene),
        id(plugin_data) if isinstance(plugin_data, dict) else None,
        id(entry) if isinstance(entry, dict) else None,
    )


def _panel_options(app=None) -> dict:
    """The single configuration source for every creation command.

    The pinned panel owns every creation setting, with the
    Pattern settings associated specifically to the leader line.
    Menu entries and panel buttons alike read them from there;
    creating a dimension never opens a second configuration
    dialog.
    """
    panel = globals().get("_PANEL")
    if panel is not None:
        try:
            # options() first follows the active file tab, so
            # the styles and preferences read here are always
            # those of the file being created in.
            return panel.options()
        except Exception:
            log.exception("Could not read the Dimensions 3D panel settings")
    return _default_options()


class _ReplaceGroupsCommand(Command):
    """Undoable insertion or replacement of generated measurement groups."""

    def __init__(self, scene, replacements: list[tuple], additions: list[Group]):
        self._replacements = replacements
        self._additions = additions
        self._selection = list(scene.selection)

    @staticmethod
    def _bump(scene) -> None:
        scene.version = getattr(scene, "version", 0) + 1

    def do(self, scene) -> None:
        by_container = {}
        for parent, old, new, index in self._replacements:
            by_container.setdefault(id(parent), (parent, [], []))
            by_container[id(parent)][1].append(old)
            by_container[id(parent)][2].append((index, new))
        for parent, olds, news in by_container.values():
            for old in olds:
                if old in parent:
                    parent.remove(old)
            for index, new in sorted(news, key=lambda item: item[0]):
                parent.insert(min(index, len(parent)), new)
        scene.groups.extend(self._additions)
        scene.selection.clear()
        for group in [new for _parent, _old, new, _index in self._replacements]:
            scene.selection.add(group)
        for group in self._additions:
            scene.selection.add(group)
        self._bump(scene)

    def undo(self, scene) -> None:
        for group in self._additions:
            if group in scene.groups:
                scene.groups.remove(group)
        by_container = {}
        for parent, old, new, index in self._replacements:
            by_container.setdefault(id(parent), (parent, [], []))
            by_container[id(parent)][1].append(new)
            by_container[id(parent)][2].append((index, old))
        for parent, news, olds in by_container.values():
            for new in news:
                if new in parent:
                    parent.remove(new)
            for index, old in sorted(olds, key=lambda item: item[0]):
                parent.insert(min(index, len(parent)), old)
        scene.selection.clear()
        for item in self._selection:
            scene.selection.add(item)
        self._bump(scene)


def _notify(viewport) -> None:
    notify = getattr(viewport, "notify_scene_changed", None)
    if callable(notify):
        notify()
    viewport.update()


def _execute(viewport, command) -> None:
    viewport.history.execute(command)
    error = getattr(viewport.history, "last_error", None)
    if error:
        raise RuntimeError(error)
    _notify(viewport)


def convert_selected(app, kind: str, options: dict | None = None) -> None:
    """Convert selected 2D dimension/linework into solid 3D geometry."""
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    try:
        segments, text = _collect_selected_linework(scene)
        if options is None:
            options = _panel_options(app)
        if kind == "converted_leader" and _clean_multiline_text(
                options.get("callout_text", "")):
            text = _clean_multiline_text(options["callout_text"])
        options = dict(options)
        options["view_basis"] = _view_basis(
            str(options.get("view", "top")),
            getattr(viewport, "camera", None))
        if "layer" not in options:
            options["layer"] = active_layer(scene)
        group = _build_converted_group(kind, segments, text, options)
        _execute(viewport, _ReplaceGroupsCommand(scene, [], [group]))
        try:
            viewport.flash_status(
                "Converted to solid 3D geometry; the original 2D "
                "linework was kept.", 4000)
        except Exception:
            pass
    except Exception as exc:
        log.exception("Could not convert 2D annotation")
        QMessageBox.critical(None, "Dimensions 3D", str(exc))


def convert_dimension(app, options=None) -> None:
    convert_selected(app, "converted_dimension", options)


def convert_leader(app, options=None) -> None:
    convert_selected(app, "converted_leader", options)


def create_measurements(app, options: dict | None = None) -> None:
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    try:
        kind, sources = _selected_sources(scene)
        if options is None:
            options = _panel_options(app)
        options = dict(options)
        options["view_basis"] = _view_basis(
            str(options["view"]), getattr(viewport, "camera", None)
        )
        resolved = [
            _resolve_reference(scene, source["reference"], source["live"])
            for source in sources
        ]
        groups = [
            _build_measurement_group(
                kind, [source["reference"]], [source], False, options
            )
            for source in resolved
        ]
        _execute(viewport, _ReplaceGroupsCommand(scene, [], groups))
    except Exception as exc:
        log.exception("Could not create 3D measurements")
        QMessageBox.critical(None, "3D Measurements", str(exc))


def create_callouts(app, options: dict | None = None) -> None:
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    try:
        _kind, sources = _selected_sources(scene)
        if options is None:
            options = _panel_options(app)
        options = dict(options)
        if not _clean_multiline_text(options.get("callout_text", "")):
            raise ValueError(
                "Enter the callout text in the panel Leader / "
                "callout text field.")
        options["view_basis"] = _view_basis(
            str(options["view"]), getattr(viewport, "camera", None)
        )
        references = [source["reference"] for source in sources]
        resolved = [
            _resolve_reference(scene, source["reference"], source["live"])
            for source in sources
        ]
        callouts = [
            _build_callout_group(reference, source, options)
            for reference, source in zip(references, resolved)
        ]
        _execute(viewport, _ReplaceGroupsCommand(scene, [], callouts))
    except Exception as exc:
        log.exception("Could not create 3D callouts")
        QMessageBox.critical(None, "3D Callouts", str(exc))


def _is_leader_data(data) -> bool:
    """Generated group carrying a leader line and its text."""
    if not isinstance(data, dict):
        return False
    kind = data.get("kind")
    return bool(
        kind in {"converted_leader", "callout", "face", "solid"}
        or data.get("aggregate"))


def _selected_leader_group(scene):
    selected = [
        item for item in scene.selection
        if isinstance(item, Group)
        and _is_leader_data((item.ext or {}).get(KEY))
    ]
    if len(selected) != 1:
        raise ValueError(
            "Select exactly one generated 3D leader line, callout "
            "or leader measurement group.")
    return selected[0]


def _rebuild_generated_group(scene, group, viewport, data=None):
    """Rebuild one generated group from its stored data.

    Stored leader vertices, text offset and multiline text are
    passed back to the builders, so a moved leader, a moved
    vertex and a moved or edited text survive Update.
    """
    if data is None:
        data = (group.ext or {}).get(KEY)
    kind = data.get("kind")
    refs = data.get("sources")
    view_name = str(data.get("view", "top"))
    if "view" not in data:
        legacy_axis = data.get("text_height_axis")
        if (data.get("text_orientation") == "vertical"
                or legacy_axis == "Z"):
            view_name = "front"
        elif legacy_axis == "X":
            view_name = "bottom"
    common = {
        "height": float(data["height"]),
        "extrusion": float(data["extrusion"]),
        "font": str(data.get("font", "")),
        "leader_start_pattern": str(data.get(
            "leader_start_pattern",
            data.get("start_pattern", "closed_arrow"))),
        "leader_end_pattern": str(data.get(
            "leader_end_pattern",
            data.get("end_pattern", "closed_arrow"))),
        "leader_points": data.get("leader_points"),
        "leader_text_offset": data.get("leader_text_offset"),
        "dimension_text_offset": data.get("dimension_text_offset"),
        "leader_start_arrow_normal_plane": bool(
            data.get("leader_start_arrow_normal_plane", False)),
        "leader_end_arrow_normal_plane": bool(
            data.get("leader_end_arrow_normal_plane", True)),
        "leader_embrace_mode": _embrace_mode_value(
            data.get("leader_embrace_mode", "pair")),
        # None (saved before the control) keeps the
        # historical termination on rebuild.
        "leader_end_anchor": _end_anchor(data),
        "line_width": float(data.get("line_width", 0.0025)),
        "line_height": float(data.get("line_height", 0.0025)),
        "text_margin": float(data.get("text_margin", 0.60)),
        "symbol_scale": float(data.get("symbol_scale", 1.0)),
        "arrow_angle": _arrow_angle_value(
            data.get("arrow_angle", DEFAULT_ARROW_ANGLE)),
        "frame_line_width": float(data.get(
            "frame_line_width", data.get("line_width", 0.0025))),
        "frame_fill": bool(data.get("frame_fill", False)),
        "frame_fill_color": data.get(
            "frame_fill_color", [1.0, 1.0, 1.0]),
        "frame_fill_clearance": _fill_clearance(data),
        "end_arrow_text_distance": _end_arrow_text_distance(
            data, float(data.get("text_margin", 0.60))
            * float(data.get("height", 0.10))
            * float(data.get("symbol_scale", 1.0))),
        "underline_text_box": bool(
            data.get("underline_text_box", False)),
        "underline_height": _underline_height_value(
            data, data.get("frame_line_width",
                           data.get("line_width")),
            data.get("height")),
        "leader_shape": _leader_shape(data.get("leader_shape")),
        "leader_section_length": float(
            data.get("leader_section_length", 0.30)),
        "leader_section_gap": float(
            data.get("leader_section_gap", 0.15)),
        "leader_curve_bulge": float(
            data.get("leader_curve_bulge", 0.18)),
        "leader_curve_segments": int(
            data.get("leader_curve_segments", 24)),
        "baseline": _baseline_value(data.get("baseline", "none")),
        # A group saved while the removed dimension-text-only
        # option was on meant no dimension lines or arrows;
        # Show lines now governs that alone, so rebuild it
        # with lines off instead of resurrecting them. The
        # old key is not stored again.
        "show_lines": bool(data.get("show_lines", True)) and not bool(
            data.get("dimension_text_only", False)),
        "text_justification": _justification_value(
            data.get("text_justification", "middle_left")),
        "color_mode": str(data.get("color_mode", "custom")),
        "color": data.get("color", COLOR),
        "layer": str(data.get("layer", group.layer or DEFAULT_LAYER)),
        "view": view_name,
        "plane": _clean_plane(data.get("plane"), view_name),
        "view_basis": _view_basis(
            view_name, getattr(viewport, "camera", None)),
    }
    if kind in {"converted_dimension", "converted_leader"}:
        segments = _stored_segments(data.get("segments"))
        if not segments:
            raise ValueError("A converted annotation has no linework.")
        options = dict(common)
        options.update({
            "disconnected_segments": data.get(
                "disconnected_segments"),
            "decimals": int(data.get("decimals", 2)),
            "unit_display": str(data.get("unit_display", "system")),
        })
        return _build_converted_group(
            kind, segments, str(data.get("text", "")), options)
    if kind not in {"edge", "face", "solid", "callout"} \
            or not isinstance(refs, list):
        raise ValueError("A 3D measurement has invalid source data.")
    layer_name = common["layer"]
    if layer_name != DEFAULT_LAYER and not any(
        getattr(layer, "name", None) == layer_name
        for layer in getattr(scene, "layers", ())
    ):
        raise ValueError(
            f'The layer "{layer_name}" for a 3D measurement '
            "no longer exists.")
    live_sources = _LIVE_LINKS.get(group.uid, [])
    sources = [
        _resolve_reference(
            scene, reference,
            live_sources[index] if index < len(live_sources) else None,
        )
        for index, reference in enumerate(refs)
    ]
    options = dict(common)
    options.update({
        "offset": float(
            data.get("offset", float(data["height"]) * 1.5)),
        "unit_display": str(data.get("unit_display", "system")),
        "decimals": int(data.get("decimals", 2)),
        "arrow_style": str(data.get("arrow_style", "closed")),
        "leader_text_override": data.get(
            "leader_text_override", ""),
        "_legacy_offset_placement": data.get(
            "_legacy_offset_placement"),
    })
    if kind == "callout":
        if len(refs) != 1 or not isinstance(data.get("text"), str):
            raise ValueError(
                "A 3D callout has invalid source or text data.")
        options["callout_text"] = data["text"]
        return _build_callout_group(refs[0], sources[0], options)
    return _build_measurement_group(
        kind, refs, sources, bool(data.get("aggregate")), options)


def _replace_generated_group(scene, viewport, group, updated):
    location = next(
        ((parent, index)
         for candidate, parent, index, _path in _group_locations(scene)
         if candidate is group),
        None)
    if location is None:
        raise ValueError(
            "Could not locate the selected leader in the document.")
    parent, index = location
    _execute(viewport, _ReplaceGroupsCommand(
        scene, [(parent, group, updated, index)], []))


def selected_leader_info(app):
    """Text and vertex count of the selected leader, for the panel."""
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    group = _selected_leader_group(scene)
    data = (group.ext or {})[KEY]
    points = _stored_points(data.get("leader_points"))
    if len(points) < 2 and data.get("kind") == "converted_leader":
        points, _rest = _ordered_chain(
            _stored_segments(data.get("segments")))
    text = _clean_multiline_text(
        data.get("leader_text_override") or data.get("text", ""))
    end_anchor = _end_anchor(data)
    if end_anchor is None and len(points) >= 2:
        # Legacy leader: the panel shows the middle point of
        # the side it already terminates on, so loading it
        # and pressing Update stores that equivalent anchor
        # instead of rerouting to the opposite side.
        try:
            right = _view_basis(
                _view_for_plane(data.get("plane")), None)[0]
            nominal = points[-1] + _stored_vector(
                data.get("leader_text_offset"))
            approach = _leader_arrow_direction(
                points, nominal, points[-1] - points[-2])
            end_anchor = (
                "middle_left"
                if QVector3D.dotProduct(approach, right) >= 0
                else "middle_right")
        except Exception:
            end_anchor = "middle_left"
    return {"text": text, "vertex_count": len(points),
            "leader_end_anchor": end_anchor or "middle_left",
            "kind": data.get("kind"),
            "text_justification": _justification_value(
                data.get("text_justification", "middle_left")),
            "leader_start_arrow_normal_plane": bool(
                data.get("leader_start_arrow_normal_plane", False)),
            "leader_end_arrow_normal_plane": bool(
                data.get("leader_end_arrow_normal_plane", True)),
            "leader_embrace_mode": _embrace_mode_value(
                data.get("leader_embrace_mode", "pair")),
            "end_arrow_text_distance": _end_arrow_text_distance(
                data, float(data.get("text_margin", 0.60))
                * float(data.get("height", 0.10))
                * float(data.get("symbol_scale", 1.0))),
            "underline_text_box": bool(
                data.get("underline_text_box", False)),
            "underline_height": _underline_height_value(
                data, data.get("frame_line_width",
                               data.get("line_width")),
                data.get("height"))}


def edit_leader_text(app) -> None:
    """Edit the selected leader/callout text, several lines allowed."""
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    try:
        group = _selected_leader_group(scene)
        data = copy.deepcopy((group.ext or {})[KEY])
        current = _clean_multiline_text(
            data.get("leader_text_override") or data.get("text", ""))
        get_multi = getattr(QInputDialog, "getMultiLineText", None)
        if callable(get_multi):
            text, accepted = get_multi(
                viewport.window(), "Edit leader text",
                "Text (one line per row):", current)
        else:
            text, accepted = QInputDialog.getText(
                viewport.window(), "Edit leader text", "Text:",
                QLineEdit.Normal, current)
        if not accepted:
            return
        text = _clean_multiline_text(text)
        kind = data.get("kind")
        if kind == "callout" and not text:
            raise ValueError("Callout text cannot be empty.")
        if kind in {"converted_leader", "callout"}:
            data["text"] = text
        elif text:
            data["leader_text_override"] = text
            data["text"] = text
        else:
            data.pop("leader_text_override", None)
        updated = _rebuild_generated_group(scene, group, viewport, data)
        _replace_generated_group(scene, viewport, group, updated)
    except Exception as exc:
        log.exception("Could not edit leader text")
        QMessageBox.critical(None, "Edit Leader Text", str(exc))


def edit_callout_text(app) -> None:
    edit_leader_text(app)


def move_selected_leader(app, target="whole", vertex_index=1,
                         delta=(0.0, 0.0, 0.0)) -> None:
    """Move the selected leader, its start point, or its text.

    The move edits the vertices/text offset stored on the
    leader itself and rebuilds it, so it survives Update,
    saving and reopening. Start point only moves the first
    vertex, the origin at the object end; the old target
    value "vertex" is still accepted and means the same, so
    anything saved or scripted with it keeps working, and
    vertex_index is kept only for that compatibility.
    Rebuilding reorients both arrows from the current
    geometry: the start arrow follows the segment leaving
    the moved origin, and the end arrow turns toward the
    moved text anchor.
    """
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    try:
        group = _selected_leader_group(scene)
        move = QVector3D(float(delta[0]), float(delta[1]),
                         float(delta[2]))
        if move.length() <= 1e-12:
            raise ValueError(
                "Enter a non-zero X, Y or Z move distance.")
        # Rebuild once first: a leader created before vertices
        # were stored gains its explicit vertices here.
        materialized = _rebuild_generated_group(scene, group, viewport)
        data = copy.deepcopy((materialized.ext or {})[KEY])
        points = _stored_points(data.get("leader_points"))
        if len(points) < 2:
            raise ValueError(
                "The selected leader has no stored vertices. "
                "Create it with Show lines on, then move it.")
        target = str(target or "whole").strip().lower()
        if target in ("vertex", "one_vertex", "start",
                      "start_point_only"):
            # Legacy name of Start point only.
            target = "start_point"
        if target == "whole":
            points = [point + move for point in points]
            for key in ("disconnected_segments", "segments"):
                segments = _stored_segments(data.get(key))
                if segments:
                    data[key] = [
                        [_point_data(a + move), _point_data(b + move)]
                        for a, b in segments]
            what = "whole leader line, symbols and text"
        elif target == "start_point":
            points[0] = points[0] + move
            what = "leader start point only"
        elif target == "text":
            text = _clean_multiline_text(
                data.get("leader_text_override")
                or data.get("text", ""))
            if not text:
                raise ValueError(
                    "This leader has no text to move. Add leader "
                    "text first.")
            offset = _stored_vector(data.get("leader_text_offset"))
            data["leader_text_offset"] = _point_data(offset + move)
            what = "leader text only"
        else:
            raise ValueError("Unknown leader move target.")
        data["leader_points"] = [_point_data(point) for point in points]
        updated = _rebuild_generated_group(scene, group, viewport, data)
        _replace_generated_group(scene, viewport, group, updated)
        try:
            viewport.flash_status(
                f"Moved the {what} by ({move.x():g}, {move.y():g}, "
                f"{move.z():g}). The move is stored on the leader "
                "and survives Update.", 5000)
        except Exception:
            pass
    except Exception as exc:
        log.exception("Could not move leader")
        QMessageBox.critical(None, "Move Leader", str(exc))


def _world_to_pixel(viewport, point):
    """Project one world point to viewport pixels, or None."""
    projector = getattr(viewport, "_world_to_pixel", None)
    if callable(projector):
        try:
            pixel = projector(point)
        except Exception:
            return None
        if pixel is None:
            return None
        try:
            return float(pixel[0]), float(pixel[1])
        except (TypeError, ValueError, IndexError):
            return None
    projector = getattr(viewport, "world_to_pixels", None)
    if callable(projector):
        try:
            import numpy as _np
            xs, ys, visible = projector(_np.array(
                [[point.x(), point.y(), point.z()]], dtype=float))
            if len(xs) and bool(visible[0]):
                return float(xs[0]), float(ys[0])
        except Exception:
            return None
    return None



def _is_dimension_data(data) -> bool:
    """Generated dimension whose label can be dragged."""
    if not isinstance(data, dict):
        return False
    kind = data.get("kind")
    return bool(kind == "converted_dimension"
                or (kind == "edge" and not data.get("aggregate")))


def _dimension_text_anchor(scene, group, data):
    """Current label centre of a dimension, or None.

    New groups store dimension_text_anchor at build time.
    Older groups (no offset or anchor stored, as in the
    console case) are located from their source edge or
    converted segments plus the stored offset, so Drag text
    reaches them without a prior Update.
    """
    stored = _stored_points([data.get("dimension_text_anchor")])
    if stored:
        return stored[0]
    offset = _stored_vector(data.get("dimension_text_offset"))
    try:
        height = float(data.get("height", 0.10))
        right, up, normal = _view_basis(
            _view_for_plane(data.get("plane")), None)
        if data.get("kind") == "converted_dimension":
            segments = _stored_segments(data.get("segments"))
            if not segments:
                return None
            a, b = max(segments, key=lambda seg: (
                seg[1] - seg[0]).length())
            return (a + b) * 0.5 + up * (height * 0.72) + offset
        refs = data.get("sources") or []
        if not refs:
            return None
        live_sources = _LIVE_LINKS.get(group.uid, [])
        source = _resolve_reference(
            scene, refs[0],
            live_sources[0] if live_sources else None)
        measured = _measure(source, "edge")
        a, b = measured["a"], measured["b"]
        direction = _unit(b - a)
        text_up = up - direction * QVector3D.dotProduct(
            up, direction)
        if text_up.length() <= 1e-8:
            text_up = QVector3D.crossProduct(normal, direction)
        text_up = _unit(text_up)
        side = -text_up
        center = measured.get("reference_center")
        if center is not None:
            radial = (a + b) * 0.5 - center
            radial = radial - direction * QVector3D.dotProduct(
                radial, direction)
            radial = radial - normal * QVector3D.dotProduct(
                radial, normal)
            if radial.length() > 1e-8:
                side = _unit(radial)
        dim_offset = float(data.get("offset", height * 1.5))
        midpoint = (a + b) * 0.5 + side * dim_offset
        if (_baseline_value(data.get("baseline", "none")) != "none"
                and data.get("show_lines", True)
                and not data.get("dimension_text_only", False)):
            reading = direction if QVector3D.dotProduct(
                direction, right) >= 0 else -direction
            glyph_up = _unit(QVector3D.crossProduct(
                normal, reading))
            extra = 0.0
            if data.get("underline_text_box"):
                gap, thickness = _underline_metrics(
                    data.get("frame_line_width")
                    or data.get("line_width", 0.0025), height,
                    _underline_height_value(
                        data, data.get("frame_line_width"),
                        height))
                extra = gap + thickness
            name = str(getattr(group, "name", "") or "")
            label = name.split(":", 1)[-1].strip()
            return (_seated_text_center(
                midpoint, text_up, glyph_up, height,
                float(data.get("line_width", 0.0025)), label,
                _justification_value(
                    data.get("text_justification",
                             "middle_left")),
                extra_clearance=extra) + offset)
        return midpoint + text_up * (height * 0.12) + offset
    except Exception:
        return None


def _dimension_text_axes(scene, group, data, right, up, normal):
    """Reading axes of a dimension label, or the plane axes.

    Edge and converted-dimension labels run along the measured
    edge / main segment, not horizontally: the drawing flips
    the direction to read left to right against the plane
    right and takes glyph up as normal x reading (see
    _add_edge_dimension and _build_converted_group). The hit
    box must use those axes, or clicks near the ends of a
    vertical or diagonal label miss while clicks beside it
    hit. The direction comes from the same source the anchor
    derivation uses, so it is known even when the anchor is
    stored; when it cannot be derived, the plane axes keep
    the historical box.
    """
    try:
        if data.get("kind") == "converted_dimension":
            segments = _stored_segments(data.get("segments"))
            if not segments:
                return right, up
            a, b = max(segments, key=lambda seg: (
                seg[1] - seg[0]).length())
        else:
            refs = data.get("sources") or []
            if not refs:
                return right, up
            live_sources = _LIVE_LINKS.get(group.uid, [])
            source = _resolve_reference(
                scene, refs[0],
                live_sources[0] if live_sources else None)
            measured = _measure(source, "edge")
            a, b = measured["a"], measured["b"]
        direction = b - a
        # The label is drawn in the annotation plane: project
        # the measured direction into it, as _add_edge_dimension
        # projects the edge endpoints.
        direction = direction - normal * QVector3D.dotProduct(
            direction, normal)
        if direction.length() <= 1e-8:
            return right, up
        direction = _unit(direction)
        reading = direction if QVector3D.dotProduct(
            direction, right) >= 0 else -direction
        glyph_up = _unit(QVector3D.crossProduct(normal, reading))
        return reading, glyph_up
    except Exception:
        return right, up


def _leader_text_hit(scene, viewport, x, y):
    """Nearest generated text whose box contains (x, y).

    Leader/callout boxes are estimated from the stored text
    anchor (last leader vertex plus the stored text offset);
    dimension labels (edge and converted dimension) from
    their stored dimension_text_anchor, or from the source
    edge for older groups with neither anchor nor offset.
    Leader/callout text is horizontal, so its box follows
    the plane axes; a dimension label runs along the
    measured direction, so its box follows the label reading
    axes. The nearest anchor wins when boxes overlap.
    """
    candidates = []
    for group, _parent, _index, _path in _group_locations(scene):
        data = (getattr(group, "ext", None) or {}).get(KEY)
        if _is_dimension_data(data):
            text = _clean_multiline_text(data.get("text", ""))
            if not text:
                # Edge dimensions carry the label in the group
                # name ("3D Length Measurement: 2.83 m").
                name = str(getattr(group, "name", "") or "")
                text = name.split(":", 1)[-1].strip() or "0.00"
            anchor = _dimension_text_anchor(scene, group, data)
            if anchor is None:
                continue
        elif _is_leader_data(data):
            text = _clean_multiline_text(
                data.get("leader_text_override")
                or data.get("text", ""))
            if not text:
                continue
            points = _stored_points(data.get("leader_points"))
            if len(points) < 2 and data.get(
                    "kind") == "converted_leader":
                points, _rest = _ordered_chain(
                    _stored_segments(data.get("segments")))
            if len(points) < 2:
                continue
            anchor = points[-1] + _stored_vector(
                data.get("leader_text_offset"))
        else:
            continue
        try:
            height = float(data.get("height", 0.10))
            right, up, normal = _view_basis(
                _view_for_plane(data.get("plane")), None)
        except Exception:
            continue
        # Only a dimension label leaves the plane axes: its
        # box turns with the label. Leader/callout boxes keep
        # the plane right/up exactly as before.
        text_right, text_up = right, up
        if _is_dimension_data(data):
            text_right, text_up = _dimension_text_axes(
                scene, group, data, right, up, normal)
        lines = text.split("\n")
        width = max(len(line) for line in lines) * height * 0.62
        width += height * float(data.get("text_margin", 0.60)) * 2.0
        block = len(lines) * height * 1.25
        corners = [
            anchor + text_right * sx * width + text_up * sy * block
            for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)]
        pixels = [_world_to_pixel(viewport, corner)
                  for corner in corners]
        if any(pixel is None for pixel in pixels):
            continue
        left = min(pixel[0] for pixel in pixels) - 6.0
        right_edge = max(pixel[0] for pixel in pixels) + 6.0
        top = min(pixel[1] for pixel in pixels) - 6.0
        bottom = max(pixel[1] for pixel in pixels) + 6.0
        if left <= x <= right_edge and top <= y <= bottom:
            center = _world_to_pixel(viewport, anchor)
            distance = (math.hypot(x - center[0], y - center[1])
                        if center is not None else 0.0)
            candidates.append((distance, group))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])[1]


def _drag_leader_text(scene, viewport, group, delta) -> None:
    """Store a dragged text displacement on the leader itself.

    Same storage as Move selected / Text only: the delta is
    added to leader_text_offset and the group is rebuilt, so
    the dragged position survives Update, saving and
    reopening, and the end arrow turns to the new approach.
    """
    materialized = _rebuild_generated_group(scene, group, viewport)
    data = copy.deepcopy((materialized.ext or {})[KEY])
    if _is_dimension_data(data):
        # Dimension label: its own stored displacement, apart
        # from the leader offset. Line, arrows and baseline
        # stay; only text and underline move, and the
        # interrupted baseline gap follows the label.
        offset = _stored_vector(data.get("dimension_text_offset"))
        data["dimension_text_offset"] = _point_data(offset + delta)
    else:
        offset = _stored_vector(data.get("leader_text_offset"))
        data["leader_text_offset"] = _point_data(offset + delta)
    updated = _rebuild_generated_group(scene, group, viewport, data)
    _replace_generated_group(scene, viewport, group, updated)


class _DragLeaderTextTool(Tool):
    """Drag a generated leader/callout text in the viewport."""

    name = "Drag Leader Text"
    shortcut = None
    description = "Drag a generated leader, callout or dimension text to reposition it."
    uses_snap = False
    allow_inferences = False

    def __init__(self, app):
        self.app = app
        self._target = None
        self._start_world = None
        self._last_world = None
        self._start_screen = None
        self._last_screen = None

    def on_activate(self, viewport) -> None:
        self._forget()

    def on_deactivate(self, viewport) -> None:
        self._forget()

    def on_click(self, ctx) -> None:
        viewport = ctx.viewport
        scene = _viewport_scene(viewport)
        self._target = _leader_text_hit(
            scene, viewport, ctx.screen.x(), ctx.screen.y())
        if self._target is None:
            self._forget()
            viewport.flash_status(
                "Click on a leader, callout or dimension text to drag it. "
                "If nothing is found, select the leader and "
                "Update once so its vertices are stored.", 4000)
            return
        self._start_world = QVector3D(ctx.world)
        self._last_world = QVector3D(ctx.world)
        self._start_screen = (ctx.screen.x(), ctx.screen.y())
        self._last_screen = self._start_screen
        viewport.flash_status(
            "Drag to reposition the text.", 3000)

    def on_hover(self, ctx) -> None:
        if self._target is None:
            return
        self._last_world = QVector3D(ctx.world)
        self._last_screen = (ctx.screen.x(), ctx.screen.y())

    def on_release(self, viewport) -> None:
        target = self._target
        start, last = self._start_world, self._last_world
        start_screen, last_screen = (
            self._start_screen, self._last_screen)
        self._forget()
        if (target is None or start is None or last is None
                or start_screen is None or last_screen is None
                or math.hypot(last_screen[0] - start_screen[0],
                              last_screen[1] - start_screen[1]) < 2.0):
            return
        delta = last - start
        if delta.length() <= 1e-8:
            return
        try:
            _drag_leader_text(
                _viewport_scene(viewport), viewport, target, delta)
            viewport.flash_status(
                "Text moved. The position is stored on "
                "the group and survives Update.", 4000)
        except Exception as exc:
            log.exception("Could not drag leader text")
            QMessageBox.critical(None, "Drag Leader Text", str(exc))

    def on_cancel(self, viewport) -> None:
        self._forget()
        viewport.update()

    def _forget(self) -> None:
        self._target = None
        self._start_world = None
        self._last_world = None
        self._start_screen = None
        self._last_screen = None


def activate_drag_text(app) -> None:
    """Arm the Drag text tool from the panel or the menu."""
    viewport = _active_viewport(app)
    try:
        viewport.set_active_tool(_DragLeaderTextTool(app))
        viewport.setFocus()
        viewport.flash_status(
            "Drag a leader, callout or dimension text to reposition it.",
            4000)
    except Exception as exc:
        log.exception("Could not activate Drag text")
        QMessageBox.critical(None, "Drag Leader Text", str(exc))


def _leader_stored_points(data):
    """Stored leader vertices, or the converted chain ends.

    Converted leaders saved before vertices were stored keep
    their path in segments, exactly as Drag text reads them.
    Other old groups have no stored origin to hit: selecting
    the leader and pressing Update once stores its vertices.
    """
    points = _stored_points(data.get("leader_points"))
    if len(points) < 2 and data.get("kind") == "converted_leader":
        points, _rest = _ordered_chain(
            _stored_segments(data.get("segments")))
    return points


def _project_on_segment(point, first, second):
    """Closest point on a segment, clamped to its ends."""
    axis = second - first
    length_sq = QVector3D.dotProduct(axis, axis)
    if length_sq <= 1e-18:
        return QVector3D(first)
    ratio = QVector3D.dotProduct(point - first, axis) / length_sq
    ratio = min(1.0, max(0.0, ratio))
    return first + axis * ratio


def _project_on_plane(point, plane_point, normal):
    """Closest point on a plane through plane_point."""
    normal = _unit(normal)
    return point - normal * QVector3D.dotProduct(
        point - plane_point, normal)


def _start_point_constraint(scene, group, data, origin):
    """Reference geometry the start point slides along.

    The stored sources say what the leader points at. An edge
    source gives its segment, so the origin slides along that
    edge and stops at its ends. A face or solid source gives
    the plane of the face nearest the current origin, so the
    origin slides in that face plane (the plane itself, not
    clamped to the face outline). A converted leader has no
    source object, and a source that no longer resolves falls
    back the same way: the annotation plane through the
    origin, so the point still slides flat with the drawing
    instead of leaving its plane. Returns (kind, first,
    second): a segment end pair, or a plane point and normal.
    """
    refs = data.get("sources")
    segments = []
    planes = []
    if isinstance(refs, list):
        live_sources = _LIVE_LINKS.get(group.uid, [])
        for index, reference in enumerate(refs):
            if not isinstance(reference, dict):
                continue
            try:
                source = _resolve_reference(
                    scene, reference,
                    live_sources[index]
                    if index < len(live_sources) else None)
            except Exception:
                continue
            kind = reference.get("kind")
            try:
                if kind == "edge":
                    segments.append((
                        _point(source["matrix"], source["item"].a),
                        _point(source["matrix"], source["item"].b)))
                elif kind == "face":
                    geometry = _world_face_geometry(
                        source["item"], source["matrix"])
                    if geometry is not None:
                        _area, center, normal = geometry
                        planes.append((center, normal))
                elif kind == "solid":
                    _points, faces = _group_world_geometry(source)
                    for face in faces:
                        planes.append(
                            (face["center"], face["normal"]))
            except Exception:
                continue
    if segments:
        first, second = min(
            segments,
            key=lambda segment: (
                origin - _project_on_segment(
                    origin, segment[0], segment[1])).length())
        return "segment", first, second
    if planes:
        center, normal = min(
            planes,
            key=lambda plane: (
                abs(QVector3D.dotProduct(
                    origin - plane[0], _unit(plane[1]))),
                (origin - plane[0]).length()))
        return "face_plane", center, _unit(normal)
    _right, _up, normal = _view_basis(
        _view_for_plane(data.get("plane")), None)
    return "annotation_plane", QVector3D(origin), normal


def _constrain_start_point(constraint, target):
    """Slide a drag target onto the reference geometry."""
    kind, first, second = constraint
    if kind == "segment":
        return _project_on_segment(target, first, second)
    return _project_on_plane(target, first, second)


def _dragged_start_origin(scene, group, data, origin, delta):
    """New origin for a drag delta, constrained to the object.

    The delta is the cursor travel, as in Drag text, so the
    point does not jump to the cursor when the click lands
    beside the arrow tip; the travel is then projected onto
    the reference edge, face plane or annotation plane.
    Returns (new origin, constraint kind).
    """
    constraint = _start_point_constraint(scene, group, data, origin)
    return _constrain_start_point(constraint, origin + delta), constraint[0]


def _start_point_hit(scene, viewport, x, y):
    """Nearest leader start point whose symbol contains (x, y).

    Only leader, callout, measurement-leader and converted
    leader origins are candidates: an edge dimension start
    arrow sits on a measured end, and dragging it would
    change the measurement, so dimensions are excluded. With
    Show lines off no start symbol is drawn, so there is
    nothing to grab. The grab radius follows the symbol size
    (text height times symbol scale, projected to pixels),
    with a minimum so a tiny symbol stays clickable; the
    nearest origin wins when symbols overlap.
    """
    candidates = []
    for group, _parent, _index, _path in _group_locations(scene):
        data = (getattr(group, "ext", None) or {}).get(KEY)
        if not _is_leader_data(data):
            continue
        if not data.get("show_lines", True) \
                or data.get("dimension_text_only", False):
            continue
        points = _leader_stored_points(data)
        if len(points) < 2:
            continue
        origin = points[0]
        pixel = _world_to_pixel(viewport, origin)
        if pixel is None:
            continue
        try:
            height = float(data.get("height", 0.10))
            scale = float(data.get("symbol_scale", 1.0))
            right = _view_basis(
                _view_for_plane(data.get("plane")), None)[0]
        except Exception:
            continue
        symbol_pixel = _world_to_pixel(
            viewport, origin + right * (height * scale))
        symbol_px = (
            math.hypot(symbol_pixel[0] - pixel[0],
                       symbol_pixel[1] - pixel[1])
            if symbol_pixel is not None else 0.0)
        # Three times the former grab radius (half the arrow
        # length, 2.5 text heights, plus a margin, clamped to
        # 14..72 px), so the start point is easy to select:
        # exactly 3 * min(72, max(14, symbol_px * 1.25 + 6)),
        # i.e. clamped to 42..216 px.
        radius = min(216.0, max(42.0, symbol_px * 3.75 + 18.0))
        distance = math.hypot(x - pixel[0], y - pixel[1])
        if distance <= radius:
            candidates.append((distance, group))
    if not candidates:
        return None
    return min(candidates, key=lambda item: item[0])[1]


def _drag_start_point(scene, viewport, group, new_origin):
    """Store a dragged start point on the leader itself.

    Only the first stored vertex changes: text, text offset,
    end anchor and the end arrow stay as they were, and the
    start arrow reorients along the new first segment on
    rebuild, tip on the new origin and base on that segment.
    The position survives Update, saving and reopening.
    """
    materialized = _rebuild_generated_group(scene, group, viewport)
    data = copy.deepcopy((materialized.ext or {})[KEY])
    points = _stored_points(data.get("leader_points"))
    if len(points) < 2:
        raise ValueError(
            "The selected leader has no stored vertices. "
            "Select it and Update once so its vertices are "
            "stored, then drag its start point.")
    if (new_origin - points[1]).length() <= 1e-7:
        raise ValueError(
            "The start point would land on the next leader "
            "vertex. Drag it to a different point on the "
            "reference object.")
    points[0] = QVector3D(new_origin)
    data["leader_points"] = [_point_data(point) for point in points]
    updated = _rebuild_generated_group(scene, group, viewport, data)
    _replace_generated_group(scene, viewport, group, updated)
    return updated


class _DragStartPointTool(Tool):
    """Drag a leader start point along its reference object."""

    name = "Drag Start Point"
    shortcut = None
    description = (
        "Drag the start arrow of a leader, callout or "
        "measurement leader along the reference object.")
    uses_snap = False
    allow_inferences = False

    def __init__(self, app):
        self.app = app
        self._target = None
        self._origin = None
        self._start_world = None
        self._last_world = None
        self._start_screen = None
        self._last_screen = None

    def on_activate(self, viewport) -> None:
        self._forget()

    def on_deactivate(self, viewport) -> None:
        self._forget()

    def on_click(self, ctx) -> None:
        viewport = ctx.viewport
        scene = _viewport_scene(viewport)
        self._target = _start_point_hit(
            scene, viewport, ctx.screen.x(), ctx.screen.y())
        if self._target is None:
            self._forget()
            viewport.flash_status(
                "Click on the start arrow of a leader, callout "
                "or measurement leader to drag it along the "
                "reference object. If nothing is found, select "
                "the leader and Update once so its vertices "
                "are stored.", 4000)
            return
        data = (getattr(self._target, "ext", None) or {}).get(KEY)
        points = _leader_stored_points(data or {})
        self._origin = points[0] if len(points) >= 2 else None
        if self._origin is None:
            self._forget()
            viewport.flash_status(
                "Select the leader and Update once so its "
                "vertices are stored, then drag its start "
                "point.", 4000)
            return
        self._start_world = QVector3D(ctx.world)
        self._last_world = QVector3D(ctx.world)
        self._start_screen = (ctx.screen.x(), ctx.screen.y())
        self._last_screen = self._start_screen
        viewport.flash_status(
            "Drag to slide the start point along the "
            "reference object.", 3000)

    def on_hover(self, ctx) -> None:
        if self._target is None:
            return
        self._last_world = QVector3D(ctx.world)
        self._last_screen = (ctx.screen.x(), ctx.screen.y())

    def on_release(self, viewport) -> None:
        target = self._target
        origin = self._origin
        start, last = self._start_world, self._last_world
        start_screen, last_screen = (
            self._start_screen, self._last_screen)
        self._forget()
        if (target is None or origin is None or start is None
                or last is None or start_screen is None
                or last_screen is None
                or math.hypot(last_screen[0] - start_screen[0],
                              last_screen[1] - start_screen[1]) < 2.0):
            return
        delta = last - start
        if delta.length() <= 1e-8:
            return
        try:
            scene = _viewport_scene(viewport)
            data = (getattr(target, "ext", None) or {}).get(KEY) or {}
            points = _leader_stored_points(data)
            new_origin, constraint_kind = _dragged_start_origin(
                scene, target, data, origin, delta)
            if (new_origin - origin).length() <= 1e-9:
                viewport.flash_status(
                    "The start point is already at the end of "
                    "the reference edge in that direction.",
                    4000)
                return
            if (len(points) >= 2
                    and (new_origin - points[1]).length() <= 1e-7):
                viewport.flash_status(
                    "The start point would land on the next "
                    "leader vertex; it was not moved.", 4000)
                return
            _drag_start_point(scene, viewport, target, new_origin)
            where = {
                "segment": "along the reference edge",
                "face_plane": "in the reference face plane",
            }.get(constraint_kind, "in the annotation plane")
            viewport.flash_status(
                f"Start point moved {where}. The position is "
                "stored on the group and survives Update.",
                4000)
        except Exception as exc:
            log.exception("Could not drag start point")
            QMessageBox.critical(None, "Drag Start Point", str(exc))

    def on_cancel(self, viewport) -> None:
        self._forget()
        viewport.update()

    def _forget(self) -> None:
        self._target = None
        self._origin = None
        self._start_world = None
        self._last_world = None
        self._start_screen = None
        self._last_screen = None


def activate_drag_start_point(app) -> None:
    """Arm the Drag start point tool from the panel or menu."""
    viewport = _active_viewport(app)
    try:
        viewport.set_active_tool(_DragStartPointTool(app))
        viewport.setFocus()
        viewport.flash_status(
            "Drag the start arrow of a leader, callout or "
            "measurement leader along the reference object.",
            4000)
    except Exception as exc:
        log.exception("Could not activate Drag start point")
        QMessageBox.critical(None, "Drag Start Point", str(exc))


def _apply_panel_settings(data, options):
    """Overlay every panel setting on stored group data.

    Update and Convert selected used to rebuild only from
    stored data, or from a short key list, so settings changed
    in the panel (frame line width, fill, patterns, plane,
    font, color, justification, curve, baseline...) were left
    out. Now every preference key is applied; only content
    and geometry stay stored: text, vertices, text offset,
    segments, sources and kind are never overwritten.
    """
    if not options:
        return data
    if data.get("kind") == "callout":
        # Remember the placement values the stored callout end
        # was generated with, before the panel values replace
        # them, so an untouched legacy end can be recognized
        # and re-placed inside the reference plane. This is a
        # transient rebuild value and is never stored again.
        data["_legacy_offset_placement"] = {
            "offset": float(data.get(
                "offset", float(data.get("height", 0.10)) * 1.5)),
            "height": float(data.get("height", 0.10)),
            "extrusion": float(data.get("extrusion", 0.01)),
        }
    for key in _STYLE_PREFERENCE_KEYS:
        if key in options:
            data[key] = copy.deepcopy(options[key])
    if "layer" in options:
        data["layer"] = options["layer"]
    if "show_lines" in options:
        # The panel Show lines value just applied governs the
        # dimension lines alone. A group saved while the
        # removed dimension-text-only option was on still
        # carries that old key, and the rebuild translation
        # would override the panel value and keep the lines
        # hidden until a second Update; drop the old keys so
        # turning Show lines back on works in one Update.
        # Groups rebuilt without panel settings keep the
        # translation and stay text only.
        data.pop("dimension_text_only", None)
        data.pop("dimension_terminator", None)
    return data


def convert_selected_leader(app, options=None) -> None:
    """Convert/apply leader shape settings to selected leader.

    Straight is the default; this converts the selected
    leader to sectionable lines, a tangential curve or
    hidden (arrows only), applying every panel setting."""
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    try:
        group = _selected_leader_group(scene)
        materialized = _rebuild_generated_group(scene, group, viewport)
        data = copy.deepcopy((materialized.ext or {})[KEY])
        _apply_panel_settings(data, dict(options or {}))
        updated = _rebuild_generated_group(scene, group, viewport, data)
        _replace_generated_group(scene, viewport, group, updated)
        try:
            viewport.flash_status(
                "Selected leader converted: "
                f"{data.get('leader_shape', 'straight')}.", 5000)
        except Exception:
            pass
    except Exception as exc:
        log.exception("Could not convert selected leader")
        QMessageBox.critical(None, "Convert Leader", str(exc))


def update_measurements(app, options=None) -> None:
    """Rebuild generated groups, applying panel settings.

    Selected generated groups receive every panel
    configuration, none left out. With nothing selected,
    every group is rebuilt from its own stored settings, so
    each leader keeps its own patterns. Geometry and content
    stored on each group (vertices, text, segments, sources)
    are always preserved.
    """
    viewport = _active_viewport(app)
    scene = _viewport_scene(viewport)
    if options is None:
        panel = globals().get("_PANEL")
        if panel is not None:
            try:
                options = panel.options()
            except Exception:
                options = None
    try:
        replacements = []
        for group, parent, index, _path in _group_locations(scene):
            data = (group.ext or {}).get(KEY)
            if not isinstance(data, dict) or data.get("version") != 1:
                continue
            data = copy.deepcopy(data)
            if group in getattr(scene, "selection", ()):
                _apply_panel_settings(data, dict(options or {}))
            updated = _rebuild_generated_group(
                scene, group, viewport, data)
            replacements.append((parent, group, updated, index))
        if not replacements:
            raise ValueError(
                "No 3D measurement groups were found in this document.")
        _execute(viewport, _ReplaceGroupsCommand(scene, replacements, []))
    except Exception as exc:
        log.exception("Could not update 3D measurements")
        QMessageBox.critical(None, "Update 3D Measurements", str(exc))



class Dimensions3DPanel(QWidget):
    """Side-tray panel, pinned in the plugin windows from startup."""

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self._app = app
        self._dock = None
        self._color = COLOR
        self._frame_fill_color = (1.0, 1.0, 1.0)
        self._layer_chosen = False
        # Styles belong to the bound file only. They are loaded
        # from that file scene plugin_data when the panel binds
        # to it, and cleared/reloaded on every file-tab switch;
        # nothing is read from or written to the program.
        self._styles = {}
        self._current_style = DEFAULT_STYLE_NAME
        self._bound_scene = None
        self._bound_document = None
        self._bound_identity = None
        self._viewport = None
        self._controls_ready = False
        # Unsaved panel tweaks are remembered in memory per open
        # file while switching tabs; only named styles persist,
        # and only inside their own file plugin_data.
        self._file_panel_state = {}
        layout = QVBoxLayout(self)
        try:
            layout.setContentsMargins(4, 4, 4, 4)
            layout.setSpacing(4)
        except Exception:
            pass

        # Controls are distributed in three columns, so the
        # panel is wider and shorter instead of two long
        # columns. Labels wrap inside their column instead of
        # forcing the panel wider.
        def make_form():
            form = QFormLayout()
            try:
                form.setHorizontalSpacing(4)
                form.setVerticalSpacing(2)
                form.setFieldGrowthPolicy(
                    QFormLayout.AllNonFixedFieldsGrow)
            except Exception:
                pass
            return form

        def add_row(form, label, widget):
            caption = QLabel(label, self)
            try:
                caption.setWordWrap(True)
            except Exception:
                pass
            form.addRow(caption, widget)

        def compact(box, spacing=3, margins=None):
            try:
                box.setSpacing(spacing)
                if margins is not None:
                    box.setContentsMargins(*margins)
            except Exception:
                pass
            return box

        def cap_height(widget, box=None):
            # A group takes only the height its controls need,
            # so spare panel height never opens as empty space
            # below the controls inside the group.
            try:
                widget.setSizePolicy(
                    QSizePolicy.Preferred, QSizePolicy.Maximum)
            except Exception:
                pass
            if box is not None:
                try:
                    box.setSizeConstraint(QLayout.SetMaximumSize)
                except Exception:
                    pass

        # Named dimension styles of this file only: save the
        # panel preferences under a name in the active file,
        # apply a style saved in that file, delete it, or
        # export/import it as a style file. The built-in
        # Default style always restores the factory
        # preferences and cannot be overwritten or deleted.
        # Save comes before Apply, as the first control.
        style_group = QGroupBox("Dimension style (this file)", self)
        style_layout = compact(
            QVBoxLayout(style_group), 3, (6, 2, 6, 4))
        cap_height(style_group, style_layout)
        self.style_combo = QComboBox(self)
        self.style_combo.setEditable(True)
        self.style_combo.setToolTip(
            "Styles are saved only in this file, in its plugin "
            "data, never in the program or in other files. "
            "Type a name and Save style to store the current "
            "panel preferences in this file, or choose a style "
            "saved in this file and Apply style. Export style "
            "writes the named style to a file; Import style "
            "reads one into this file only.")
        style_top = QHBoxLayout()
        style_top.addWidget(self.style_combo, 2)
        # The plane belongs to the style: XY, XZ or YZ is the
        # annotation plane dimensions, leaders and callouts
        # created from this style lie in.
        plane_row = QHBoxLayout()
        plane_caption = QLabel("Style plane:", self)
        try:
            plane_caption.setWordWrap(True)
        except Exception:
            pass
        plane_row.addWidget(plane_caption)
        self.plane = QComboBox(self)
        for label, value in PLANES:
            self.plane.addItem(label, value)
        self.plane.setCurrentIndex(self.plane.findData("xy"))
        self.plane.setToolTip(
            "Plane of this style: XY horizontal, XZ frontal or "
            "YZ side. It is saved with the style in this file "
            "and dimensions are created lying in that plane.")
        plane_row.addWidget(self.plane)
        style_top.addLayout(plane_row, 1)
        style_layout.addLayout(style_top)
        style_buttons = QHBoxLayout()
        self.save_style_button = QPushButton("Save style", self)
        self.apply_style_button = QPushButton("Apply style", self)
        self.delete_style_button = QPushButton("Delete style", self)
        self.save_style_button.clicked.connect(
            lambda _checked=False: self.save_style())
        self.apply_style_button.clicked.connect(
            lambda _checked=False: self.apply_style())
        self.delete_style_button.clicked.connect(
            lambda _checked=False: self.delete_style())
        style_buttons.addWidget(self.save_style_button, 1)
        style_buttons.addWidget(self.apply_style_button, 1)
        style_buttons.addWidget(self.delete_style_button, 1)
        style_layout.addLayout(style_buttons)
        style_file_buttons = QHBoxLayout()
        self.export_style_button = QPushButton("Export style", self)
        self.import_style_button = QPushButton("Import style", self)
        self.export_style_button.setToolTip(
            "Write the named style to a JSON style file, to "
            "carry it to another file by importing it there.")
        self.import_style_button.setToolTip(
            "Read a JSON style file into this file only and "
            "apply it. Nothing is saved in the program.")
        self.export_style_button.clicked.connect(
            lambda _checked=False: self.export_style())
        self.import_style_button.clicked.connect(
            lambda _checked=False: self.import_style())
        style_file_buttons.addWidget(self.export_style_button, 1)
        style_file_buttons.addWidget(self.import_style_button, 1)
        style_file_buttons.addStretch(1)
        style_layout.addLayout(style_file_buttons)
        layout.addWidget(style_group)
        self._refresh_style_combo(DEFAULT_STYLE_NAME)
        # Pattern settings are associated specifically to the
        # leader line, so they live in their own leader group,
        # together with the leader text and line style. They do
        # not configure the dimension line, which keeps closed
        # arrows at both ends.
        leader_group = QGroupBox("Leader line patterns", self)
        leader_layout = compact(
            QVBoxLayout(leader_group), 3, (6, 2, 6, 4))
        cap_height(leader_group, leader_layout)
        self.leader_start_pattern = QComboBox(self)
        self.leader_end_pattern = QComboBox(self)
        for label, value in PATTERNS:
            self.leader_start_pattern.addItem(label, value)
            self.leader_end_pattern.addItem(label, value)
        self.leader_start_pattern.setCurrentIndex(
            self.leader_start_pattern.findData("closed_arrow"))
        self.leader_end_pattern.setCurrentIndex(
            self.leader_end_pattern.findData("closed_arrow"))
        leader_tip = (
            "Pattern for this end of the leader line only. "
            "Dimension lines keep closed arrows and do not use "
            "the leader pattern settings.")
        self.leader_start_pattern.setToolTip(leader_tip)
        self.leader_end_pattern.setToolTip(leader_tip)
        self.leader_embrace_mode = QComboBox(self)
        for label, value in EMBRACE_MODES:
            self.leader_embrace_mode.addItem(label, value)
        self.leader_embrace_mode.setToolTip(
            "Bracket, brace, parenthesis and bar around the "
            "leader text: Start and end (pair) draws the "
            "opening and closing symbols around the text; "
            "Start only draws only the opening symbol before "
            "the text. Saved in the leader and in the file "
            "Style.")
        self.leader_end_anchor = QComboBox(self)
        for label, value in END_ANCHORS:
            self.leader_end_anchor.addItem(label, value)
        self.leader_end_anchor.setCurrentIndex(
            self.leader_end_anchor.findData("middle_left"))
        self.leader_end_anchor.setToolTip(
            "Where the leader end terminates on the text "
            "box, for every end pattern: top, middle or "
            "bottom by left, center or right, with no centre "
            "point. The box is the frame or embrace extremes "
            "for those patterns and the measured text block "
            "otherwise; a drawn underline extends the bottom "
            "side, so bottom anchors terminate on it. Frame, "
            "embrace and None terminate on the point itself; "
            "an end arrow tip (or dot edge) stops the End "
            "arrow distance short of it. Middle left is the "
            "historical termination on an approach from the "
            "left, and a dot there keeps its first-line "
            "criterion. The text box and its justification "
            "do not move. Saved in the leader and in the "
            "file Style; Update and Convert apply it.")
        # No Leader line style: straight by default, with an
        # explicit conversion to sectionable lines, a
        # tangential curve or a hidden leader showing only the arrows and text.
        self.leader_shape = QComboBox(self)
        for label, value in LEADER_SHAPES:
            self.leader_shape.addItem(label, value)
        self.leader_shape.setToolTip(
            "Leader shape. Straight is the default. "
            "Sectionable lines divide the leader into separate "
            "solid sections with gaps, without moving its "
            "vertices, arrows or text. Tangential curve creates "
            "a visibly curved leader: with two vertices it bows "
            "sideways in the reference plane, and with more it "
            "passes through every stored vertex tangent to the "
            "segments. Hidden draws "
            "no leader line, only the arrows and the text.")
        self.leader_curve_bulge = QDoubleSpinBox(self)
        self.leader_curve_bulge.setDecimals(2)
        self.leader_curve_bulge.setRange(0.0, 1.0)
        self.leader_curve_bulge.setSingleStep(0.02)
        self.leader_curve_bulge.setValue(0.18)
        self.leader_curve_bulge.setToolTip(
            "Tangential curve bulge as a fraction of the "
            "chord: how far the curve bows sideways. Zero is "
            "straight; the default 0.18 is clearly curved.")
        self.leader_curve_segments = QSpinBox(self)
        self.leader_curve_segments.setRange(2, 128)
        self.leader_curve_segments.setValue(24)
        self.leader_section_length = QDoubleSpinBox(self)
        self.leader_section_length.setDecimals(3)
        self.leader_section_length.setRange(0.001, 100.0)
        self.leader_section_length.setSingleStep(0.05)
        self.leader_section_length.setValue(0.30)
        self.leader_section_length.setToolTip(
            "Sectionable lines only: length of each solid "
            "section of the leader line.")
        self.leader_section_gap = QDoubleSpinBox(self)
        self.leader_section_gap.setDecimals(3)
        self.leader_section_gap.setRange(0.0, 100.0)
        self.leader_section_gap.setSingleStep(0.05)
        self.leader_section_gap.setValue(0.15)
        self.leader_section_gap.setToolTip(
            "Sectionable lines only: clear gap between solid "
            "sections of the leader line.")
        # Leader controls in three columns: patterns, shape
        # and curve, then sections and text justification.
        # Labels stay short, with the full meaning in the
        # tooltips, so no label wraps into extra lines that
        # leave empty space under the shorter columns. The
        # two arrow-normal options sit side by side below,
        # each keeping half the panel width for its label.
        leader_columns = compact(QHBoxLayout(), 8)
        leader_left = make_form()
        add_row(leader_left,
                "Start pattern:",
                self.leader_start_pattern)
        add_row(leader_left,
                "End pattern:",
                self.leader_end_pattern)
        add_row(leader_left,
                "Embrace symbols:",
                self.leader_embrace_mode)
        leader_middle = make_form()
        add_row(leader_middle,
                "Leader shape:", self.leader_shape)
        add_row(leader_middle,
                "Curve bulge:",
                self.leader_curve_bulge)
        add_row(leader_middle,
                "Curve segments:",
                self.leader_curve_segments)
        leader_right = make_form()
        add_row(leader_right,
                "Section length:", self.leader_section_length)
        add_row(leader_right,
                "Section gap:", self.leader_section_gap)
        self.text_justification = QComboBox(self)
        for label, value in JUSTIFICATIONS:
            self.text_justification.addItem(label, value)
        self.text_justification.setCurrentIndex(
            self.text_justification.findData("middle_left"))
        self.text_justification.setToolTip(
            "CAD justification of the text block: the nine "
            "attachment points TL TC TR / ML MC MR / BL BC BR "
            "align the lines left, center or right and hang, "
            "centre or raise the block on its anchor. Justify "
            "(full) stretches every line but the last to the "
            "block width, distributing the space between words. "
            "Applies to leader, callout and dimension text, and "
            "is saved in the group and in the file Style.")
        add_row(leader_right,
                "Justification:", self.text_justification)
        leader_columns.addLayout(leader_left, 1)
        leader_columns.addLayout(leader_middle, 1)
        leader_columns.addLayout(leader_right, 1)
        leader_layout.addLayout(leader_columns)
        self.leader_start_arrow_normal_plane = QCheckBox(
            "Start arrow normal to plane", self)
        self.leader_start_arrow_normal_plane.setToolTip(
            "Start (origin) arrow only. On: the arrow lies "
            "flat in the reference plane, depth along the "
            "plane normal, like the text arrow. Off (the "
            "historical drawing): it follows the actual first "
            "leader segment in space, base on that segment, "
            "even when the segment leaves the plane.")
        self.leader_end_arrow_normal_plane = QCheckBox(
            "End arrow normal to plane", self)
        self.leader_end_arrow_normal_plane.setChecked(True)
        self.leader_end_arrow_normal_plane.setToolTip(
            "End (text) arrow only. On (the historical "
            "drawing): the arrow lies flat in the reference "
            "plane, depth along the plane normal. Off: it "
            "follows the actual approach to the text in "
            "space, even when that approach leaves the plane.")
        # Three columns, no empty space: the two arrow-normal
        # options and the end anchor on the text box.
        normal_row = compact(QHBoxLayout(), 8)
        normal_row.addWidget(
            self.leader_start_arrow_normal_plane, 1)
        normal_row.addWidget(
            self.leader_end_arrow_normal_plane, 1)
        anchor_form = make_form()
        add_row(anchor_form,
                "End anchor:", self.leader_end_anchor)
        normal_row.addLayout(anchor_form, 1)
        leader_layout.addLayout(normal_row)
        self.end_arrow_text_distance = QDoubleSpinBox(self)
        self.end_arrow_text_distance.setDecimals(4)
        self.end_arrow_text_distance.setRange(0.0, 100.0)
        self.end_arrow_text_distance.setSingleStep(0.01)
        self.end_arrow_text_distance.setValue(0.06)
        self.end_arrow_text_distance.setToolTip(
            "Exact distance from the end arrow tip (or the "
            "nearest dot edge) to the End anchor point on "
            "the leader text box, measured along the final "
            "approach to that point. Zero touches the "
            "point. The default 0.06 is the historical "
            "margin gap at text height 0.10. Frame, embrace "
            "and None end patterns terminate on the anchor "
            "point itself, so they do not use this "
            "distance. Saved in the leader and in the file "
            "Style.")
        self.underline_text_box = QCheckBox(
            "Underline text box", self)
        self.underline_text_box.setChecked(False)
        self.underline_text_box.setToolTip(
            "Draw a solid underline below the text box, "
            "spanning its full width: the frame or embrace "
            "extremes for those patterns, the measured "
            "text block otherwise. Its height is set by "
            "Underline height beside it. Saved in the "
            "group and in the file Style.")
        self.underline_height = QDoubleSpinBox(self)
        self.underline_height.setDecimals(4)
        self.underline_height.setRange(0.0001, 10.0)
        self.underline_height.setSingleStep(0.0005)
        self.underline_height.setValue(DEFAULT_UNDERLINE_HEIGHT)
        self.underline_height.setToolTip(
            "Height (solid thickness) of the underline "
            "below the text box, in model units, with no "
            "unit label. It is independent of Frame line "
            "width. Saved in the group and in the file "
            "Style; Update and Convert apply it.")
        distance_row = compact(QHBoxLayout(), 8)
        distance_form = make_form()
        add_row(distance_form,
                "End arrow distance:",
                self.end_arrow_text_distance)
        underline_form = make_form()
        add_row(underline_form,
                "Underline height:", self.underline_height)
        distance_row.addLayout(distance_form, 1)
        distance_row.addWidget(self.underline_text_box, 1)
        distance_row.addLayout(underline_form, 1)
        leader_layout.addLayout(distance_row)
        # Multiline: Enter starts a new line of leader text.
        # The whole block is measured and framed/embraced as
        # one box, lines justified by the CAD mode above.
        self.leader_text = QPlainTextEdit(self)
        self.leader_text.setPlaceholderText(
            "Leader text, or the callout text. "
            "Enter starts a new line.")
        try:
            self.leader_text.setFixedHeight(46)
        except Exception:
            pass
        self.leader_text.setToolTip(
            "Leader/callout text, several lines allowed: press "
            "Enter for a new line. Frames and embrace patterns "
            "size to the whole text block.")
        leader_text_row = compact(QHBoxLayout(), 4)
        leader_text_row.addWidget(
            QLabel("Leader text:", self))
        leader_text_row.addWidget(self.leader_text)
        leader_layout.addLayout(leader_text_row)
        # Move an existing leader: the whole line with symbols
        # and text, the start point only, or only the text. The
        # move is stored on the leader itself, so it survives
        # Update, saving and reopening.
        move_columns = compact(QHBoxLayout(), 8)
        move_left = make_form()
        self.move_target = QComboBox(self)
        for label, value in (
                ("Text only", "text"),
                ("Whole leader", "whole"),
                ("Start point only", "start_point")):
            self.move_target.addItem(label, value)
        self.move_target.setToolTip(
            "Whole leader moves line, symbols and text together. "
            "Start point only moves only the first vertex, the "
            "origin at the object end, and reorients the start "
            "arrow along the new first segment. Text only moves the "
            "text block, leaving the line, and the end arrow "
            "turns to the new approach to the text.")
        add_row(move_left, "Move selected:", self.move_target)
        # Kept, disabled, at 1: Start point only always moves
        # vertex 1, so no vertex number is chosen any more.
        self.move_vertex = QSpinBox(self)
        self.move_vertex.setRange(1, 1)
        self.move_vertex.setValue(1)
        self.move_vertex.setEnabled(False)
        self.move_vertex.setToolTip(
            "Start point only always moves vertex 1, the origin "
            "at the object end, so no vertex number is needed.")
        add_row(move_left, "Vertex number:", self.move_vertex)
        move_middle = make_form()
        move_right = make_form()
        self.move_dx = QDoubleSpinBox(self)
        self.move_dy = QDoubleSpinBox(self)
        self.move_dz = QDoubleSpinBox(self)
        for field in (self.move_dx, self.move_dy, self.move_dz):
            field.setDecimals(4)
            field.setRange(-100.0, 100.0)
            field.setSingleStep(0.01)
            field.setValue(0.0)
        add_row(move_middle, "Move X:", self.move_dx)
        add_row(move_middle, "Move Y:", self.move_dy)
        add_row(move_right, "Move Z:", self.move_dz)
        move_columns.addLayout(move_left, 1)
        move_columns.addLayout(move_middle, 1)
        move_columns.addLayout(move_right, 1)
        leader_layout.addLayout(move_columns)
        move_buttons = compact(QHBoxLayout(), 4)
        self.load_leader_button = QPushButton(
            "Load selected leader", self)
        self.load_leader_button.setToolTip(
            "Load the selected leader text into the field above "
            "and show its vertex count.")
        self.load_leader_button.clicked.connect(
            lambda _checked=False: self.load_selected_leader())
        self.apply_move_button = QPushButton("Apply move", self)
        self.apply_move_button.setToolTip(
            "Move the selected leader by the X/Y/Z distances, "
            "as chosen in Move selected.")
        self.apply_move_button.clicked.connect(
            lambda _checked=False: self.apply_leader_move())
        self.convert_leader_shape_button = QPushButton(
            "Convert selected leader", self)
        self.convert_leader_shape_button.setToolTip(
            "Convert the selected leader to the Leader shape "
            "above (straight, tangential curve or hidden, "
            "frame settings, stored on that leader.")
        self.convert_leader_shape_button.clicked.connect(
            lambda _checked=False: convert_selected_leader(
                self._app, self.options()))
        # Apply move fills the second row of the right Move
        # column, under Move Z, instead of leaving that
        # column half empty above a separate button row.
        move_right.addRow(self.apply_move_button)
        self.drag_text_button = QPushButton("Drag text", self)
        self.drag_text_button.setToolTip(
            "Drag a leader, callout or dimension text "
            "directly in the viewport. Click on the text "
            "and drag; the new "
            "position is stored on the leader itself, like "
            "Move selected / Text only, and survives Update, "
            "saving and reopening.")
        self.drag_text_button.clicked.connect(
            lambda _checked=False: activate_drag_text(self._app))
        self.drag_start_point_button = QPushButton(
            "Drag start point", self)
        self.drag_start_point_button.setToolTip(
            "Drag the start arrow of a leader, callout or "
            "measurement leader directly in the viewport. "
            "The point slides along the reference object: "
            "along a reference edge, stopping at its ends, "
            "in the plane of a reference face, or in the "
            "annotation plane for a converted leader. Text "
            "and end arrow stay; the new origin is stored "
            "on the leader itself and survives Update, "
            "saving and reopening. Edge dimension arrows "
            "are measured ends and are not dragged.")
        self.drag_start_point_button.clicked.connect(
            lambda _checked=False:
            activate_drag_start_point(self._app))
        # Two balanced rows keep every label readable in the
        # three-column panel instead of four squeezed buttons.
        move_buttons.addWidget(self.load_leader_button, 1)
        move_buttons.addWidget(self.drag_text_button, 1)
        leader_layout.addLayout(move_buttons)
        move_buttons_second = compact(QHBoxLayout(), 4)
        move_buttons_second.addWidget(
            self.drag_start_point_button, 1)
        move_buttons_second.addWidget(
            self.convert_leader_shape_button, 1)
        leader_layout.addLayout(move_buttons_second)
        layout.addWidget(leader_group)

        def spin(value, step=0.001, maximum=10.0):
            field = QDoubleSpinBox(self)
            field.setDecimals(4)
            field.setRange(0.0001, maximum)
            field.setSingleStep(step)
            field.setValue(value)
            return field

        self.baseline = QComboBox(self)
        for label, value in BASELINES:
            self.baseline.addItem(label, value)
        self.baseline.setCurrentIndex(self.baseline.findData("none"))
        self.baseline.setToolTip(
            "Baseline under the measure text: complete passes "
            "under the text, interrupted breaks under its "
            "projection, none keeps the current floating text.")
        self.line_width = spin(0.0025)
        self.line_height = spin(0.0025)
        self.text_height = spin(0.10, 0.01)
        self.text_extrusion = spin(0.01, 0.005)
        self.offset = spin(0.15, 0.01)
        self.offset.setRange(-10.0, 10.0)
        self.offset.setToolTip(
            "Positive places the dimension outside the object; "
            "negative places it inside. The offset moves inside "
            "the reference plane, without a separate height out "
            "of that plane.")
        self.text_margin = QDoubleSpinBox(self)
        self.text_margin.setDecimals(2)
        self.text_margin.setRange(0.0, 2.0)
        self.text_margin.setSingleStep(0.05)
        self.text_margin.setValue(0.60)
        self.frame_line_width = spin(0.0025)
        self.frame_line_width.setToolTip(
            "Line width of text frames (rectangle, rounded "
            "rectangle, ellipse and embrace symbols). The "
            "frame grows by this width so the clearance "
            "between text and frame is preserved.")
        self.frame_fill = QCheckBox(
            "Fill frame background", self)
        self.frame_fill.setChecked(False)
        self.frame_fill.setToolTip(
            "Fill the background inside the text frame "
            "(rectangle, rounded rectangle, ellipse and "
            "embrace patterns) with the frame fill color, "
            "as a solid plate behind the text.")
        self.frame_fill_button = QPushButton(
            "Frame fill color...", self)
        self._update_frame_fill_button()
        self.frame_fill_button.clicked.connect(
            self._choose_frame_fill_color)
        _toggled = getattr(self.frame_fill, "toggled", None)
        if _toggled is not None:
            _toggled.connect(
                lambda checked: self._update_frame_fill_button())
        self.frame_fill_clearance = QDoubleSpinBox(self)
        self.frame_fill_clearance.setDecimals(2)
        self.frame_fill_clearance.setRange(0.0, 2.0)
        self.frame_fill_clearance.setSingleStep(0.05)
        self.frame_fill_clearance.setValue(0.30)
        self.frame_fill_clearance.setToolTip(
            "Gap kept between the text block and the frame "
            "fill edge, as a ratio of text height. The fill "
            "is clipped by the pattern shape (frame, brace, "
            "bracket, parenthesis or bar); a clearance larger "
            "than the text margin grows the pattern so the "
            "fill never escapes it.")
        self.symbol_scale = QDoubleSpinBox(self)
        self.symbol_scale.setDecimals(2)
        self.symbol_scale.setRange(0.10, 5.0)
        self.symbol_scale.setSingleStep(0.05)
        self.symbol_scale.setValue(1.0)
        self.arrow_angle = QDoubleSpinBox(self)
        self.arrow_angle.setDecimals(1)
        self.arrow_angle.setRange(1.0, 90.0)
        self.arrow_angle.setSingleStep(0.1)
        self.arrow_angle.setValue(DEFAULT_ARROW_ANGLE)
        self.arrow_angle.setToolTip(
            "Full opening angle of open and closed arrows, "
            "in degrees. The arrow length is unchanged; a "
            "larger angle makes a wider arrow base.")
        # Settings that used to live only in the creation dialog
        # live here now, so the panel is the one configuration
        # field and creating never asks for them a second time.
        self.font = QComboBox(self)
        for family in SAFE_TEXT_FONTS:
            self.font.addItem(family, family)
        self.unit_display = QComboBox(self)
        self.unit_display.addItem("System units", "system")
        self.unit_display.addItem("No unit", "none")
        self.decimals = QSpinBox(self)
        self.decimals.setRange(0, 6)
        self.decimals.setValue(2)
        try:
            from core import units as _units
            self.decimals.setValue(_units.model_precision())
        except Exception:
            pass
        self.color_mode = QComboBox(self)
        self.color_mode.addItem("Custom color", "custom")
        self.color_mode.addItem("Layer color", "layer")
        self.color_button = QPushButton("Choose color...", self)
        self._update_color_button()
        self.color_button.clicked.connect(self._choose_color)
        self.color_mode.currentIndexChanged.connect(
            lambda _index: self.color_button.setEnabled(
                self.color_mode.currentData() == "custom"))
        self.layer = QComboBox(self)
        self.layer.addItem(DEFAULT_LAYER, DEFAULT_LAYER)
        self.layer.currentIndexChanged.connect(
            lambda _index: setattr(self, "_layer_chosen", True))
        self.show_lines = QCheckBox("Show lines", self)
        self.show_lines.setChecked(True)
        self.show_lines.setToolTip(
            "Show dimension and leader lines. For a dimension, "
            "off leaves only the text (and its underline, when "
            "enabled), with no dimension or extension lines "
            "and no arrows.")
        # Three columns of controls: dimension and text,
        # offset and frame, then symbol, output and layer,
        # instead of one long form.
        columns = QHBoxLayout()
        left_form = make_form()
        add_row(left_form, "Baseline:", self.baseline)
        add_row(left_form, "Line width:", self.line_width)
        add_row(left_form, "Line height:", self.line_height)
        add_row(left_form, "Text height:", self.text_height)
        add_row(left_form,
                "Text extrusion:", self.text_extrusion)
        add_row(left_form, "Font:", self.font)
        add_row(left_form, "Units:", self.unit_display)
        middle_form = make_form()
        add_row(middle_form,
                "Offset (+ out, - in):", self.offset)
        add_row(middle_form,
                "Text margin (x height):", self.text_margin)
        add_row(middle_form,
                "Frame line width:", self.frame_line_width)
        middle_form.addRow(self.frame_fill)
        add_row(middle_form,
                "Frame fill:", self.frame_fill_button)
        add_row(middle_form,
                "Frame fill clearance (x height):",
                self.frame_fill_clearance)
        add_row(middle_form,
                "Symbol scale:", self.symbol_scale)
        right_form = make_form()
        add_row(right_form,
                "Arrow opening angle:", self.arrow_angle)
        add_row(right_form,
                "Decimal places:", self.decimals)
        add_row(right_form,
                "Color source:", self.color_mode)
        add_row(right_form,
                "Custom color:", self.color_button)
        add_row(right_form, "Layer:", self.layer)
        right_form.addRow(self.show_lines)
        columns.addLayout(left_form, 1)
        columns.addLayout(middle_form, 1)
        columns.addLayout(right_form, 1)
        layout.addLayout(columns)

        # Action buttons in three columns too, in the same
        # sequence: create and edit on the first row, then
        # Update and the two Convert buttons.
        def action_button(label, action):
            button = QPushButton(label, self)
            button.clicked.connect(
                lambda _checked=False, fn=action: fn())
            return button

        self.create_measurements_button = action_button(
            "Create 3D measurements",
            lambda: create_measurements(self._app, self.options()))
        self.create_callout_button = action_button(
            "Create 3D callout",
            lambda: create_callouts(self._app, self.options()))
        self.edit_callout_button = action_button(
            "Edit selected leader / callout text",
            lambda: edit_leader_text(self._app))
        self.update_button = action_button(
            "Update 3D measurements",
            lambda: update_measurements(self._app, self.options()))
        self.convert_dimension_button = action_button(
            "Convert selected 2D dimension to 3D",
            lambda: convert_dimension(self._app, self.options()))
        self.convert_leader_button = action_button(
            "Convert line group to 3D leader line",
            lambda: convert_leader(self._app, self.options()))
        for first, second, third in (
                (self.create_measurements_button,
                 self.create_callout_button,
                 self.edit_callout_button),
                (self.update_button,
                 self.convert_dimension_button,
                 self.convert_leader_button)):
            row = QHBoxLayout()
            row.addWidget(first, 1)
            row.addWidget(second, 1)
            row.addWidget(third, 1)
            layout.addLayout(row)
        self.status = QLabel(
            "Configure once in this panel, with no second "
            "configuration dialog when creating. A named "
            "Dimension style, with its XY, XZ or YZ plane, is "
            "saved only in this file, in its plugin data, and "
            "loads with this file; Export and Import style "
            "carry a style between files as a JSON file. The "
            "Pattern settings belong specifically to the "
            "leader line; Show lines off leaves a dimension "
            "with no lines and no arrows, only its text. "
            "Leader text may have several lines (Enter). To "
            "move a leader, use Drag text in the viewport, or "
            "select it, choose Text only, "
            "Whole leader or Start point only, enter X/Y/Z and "
            "move; moving the text turns the end arrow to it "
            "and moving the origin reorients the start arrow. "
            "The move is stored on the leader and "
            "survives Update. The original 2D linework is "
            "kept.", self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch(1)
        self._controls_ready = True
        # Bind to the active file now, loading only its styles,
        # then follow file-tab switches by polling: switching
        # tabs does not call set_viewport again, so without the
        # poll one file styles would stay listed in another.
        self._follow_active_file()
        self._poll_timer = None
        if QTimer is not None:
            try:
                self._poll_timer = QTimer(self)
                self._poll_timer.timeout.connect(
                    self._follow_active_file)
                self._poll_timer.start(500)
            except Exception:
                self._poll_timer = None

    def _leader_text_value(self) -> str:
        widget = self.leader_text
        getter = getattr(widget, "toPlainText", None)
        raw = getter() if callable(getter) else widget.text()
        return _clean_multiline_text(raw)

    def _set_leader_text_value(self, text) -> None:
        widget = self.leader_text
        setter = getattr(widget, "setPlainText", None)
        if callable(setter):
            setter(str(text or ""))
        else:
            widget.setText(str(text or ""))

    def load_selected_leader(self) -> None:
        """Show the selected leader text and vertex count."""
        try:
            info = selected_leader_info(self._app)
        except Exception as exc:
            self._set_style_status(str(exc))
            return
        self._set_leader_text_value(info["text"])
        index = self.text_justification.findData(
            info.get("text_justification", "middle_left"))
        if index >= 0:
            self.text_justification.setCurrentIndex(index)
        self.leader_start_arrow_normal_plane.setChecked(bool(
            info.get("leader_start_arrow_normal_plane", False)))
        self.leader_end_arrow_normal_plane.setChecked(bool(
            info.get("leader_end_arrow_normal_plane", True)))
        index = self.leader_embrace_mode.findData(
            info.get("leader_embrace_mode", "pair"))
        if index >= 0:
            self.leader_embrace_mode.setCurrentIndex(index)
        index = self.leader_end_anchor.findData(
            info.get("leader_end_anchor", "middle_left"))
        if index >= 0:
            self.leader_end_anchor.setCurrentIndex(index)
        if info.get("end_arrow_text_distance") is not None:
            self.end_arrow_text_distance.setValue(
                float(info["end_arrow_text_distance"]))
        self.underline_text_box.setChecked(bool(
            info.get("underline_text_box", False)))
        if info.get("underline_height") is not None:
            self.underline_height.setValue(
                float(info["underline_height"]))
        count = int(info["vertex_count"])
        if count >= 2:
            self.move_vertex.setRange(1, 1)
            self.move_vertex.setValue(1)
            self._set_style_status(
                f"Selected leader loaded: {count} vertices, "
                "numbered 1 at the object to "
                f"{count} at the text. Choose Text only, Whole "
                "leader or Start point only, enter X/Y/Z and "
                "Apply move.")
        else:
            self._set_style_status(
                "Selected leader text loaded. Its vertices are "
                "stored on the first Apply move or Update.")

    def apply_leader_move(self) -> None:
        move_selected_leader(
            self._app, self.move_target.currentData(),
            self.move_vertex.value(),
            (self.move_dx.value(), self.move_dy.value(),
             self.move_dz.value()))

    def _refresh_style_combo(self, selected=None) -> None:
        """List Default plus every saved style, keeping selection."""
        names = [DEFAULT_STYLE_NAME] + sorted(self._styles)
        blocked = self.style_combo.blockSignals(True)
        try:
            self.style_combo.clear()
            for name in names:
                self.style_combo.addItem(name, name)
            wanted = selected or self._current_style
            index = self.style_combo.findData(wanted)
            if index >= 0:
                self.style_combo.setCurrentIndex(index)
            else:
                self.style_combo.setCurrentText(str(wanted))
        finally:
            self.style_combo.blockSignals(blocked)

    def _style_name(self) -> str:
        """Name typed or chosen in the editable style field."""
        try:
            text = self.style_combo.currentText()
        except Exception:
            text = self.style_combo.currentData()
        return str(text or "").strip()

    def _set_style_status(self, text: str) -> None:
        status = getattr(self, "status", None)
        if status is not None:
            try:
                status.setText(text)
            except Exception:
                pass

    def _current_file(self):
        """Active document, its viewport and its scene."""
        document = _active_document(self._app, self._viewport)
        viewport = _document_viewport(document)
        scene = _document_scene(document)
        if viewport is None:
            viewport = self._viewport
        if viewport is None and self._app is not None:
            viewport = _resolved(getattr(self._app, "viewport", None))
        if scene is None:
            scene = _viewport_scene(viewport)
        return document, viewport, scene

    def _snapshot_panel_state(self) -> None:
        """Remember unsaved panel state for the bound file.

        This is memory only, keyed by the file identity, so
        switching tabs and back does not lose tweaks. Named
        styles themselves persist only in the file plugin_data.
        """
        if not getattr(self, "_controls_ready", False):
            return
        identity = getattr(self, "_bound_identity", None)
        if identity is None:
            return
        try:
            options = self._raw_options(self._bound_scene)
        except Exception:
            return
        self._file_panel_state[identity] = {
            "preferences": _style_preferences(options),
            "current_style": self._current_style,
            "leader_text": options.get("leader_text", ""),
            "layer": options.get("layer"),
            "layer_chosen": bool(self._layer_chosen),
        }

    def _refresh_bound_identity(self) -> None:
        """Re-key the bound file after our own plugin_data write."""
        old_identity = getattr(self, "_bound_identity", None)
        new_identity = _file_identity(
            self._bound_scene, self._bound_document)
        if old_identity is not None and new_identity != old_identity:
            state = self._file_panel_state.pop(old_identity, None)
            if state is not None:
                self._file_panel_state[new_identity] = state
        self._bound_identity = new_identity

    def _bind_to_file(self, scene, document=None,
                      viewport=None) -> bool:
        """Bind the panel to one file and load only its styles.

        Switching files first snapshots the old file panel
        state in memory, then clears the style list and loads
        the styles saved in the new file plugin_data. A file
        with no saved styles shows only Default, never a style
        belonging to another open file or to the program.
        """
        identity = _file_identity(scene, document)
        if (scene is getattr(self, "_bound_scene", None)
                and document is getattr(self, "_bound_document", None)
                and identity == getattr(self, "_bound_identity", None)):
            if viewport is not None:
                self._viewport = viewport
            return False
        self._snapshot_panel_state()
        self._bound_scene = scene
        self._bound_document = document
        self._bound_identity = identity
        if viewport is not None:
            self._viewport = viewport
        self._styles, stored_current = _dimension_style_store(scene)
        self._current_style = stored_current
        if getattr(self, "_controls_ready", False):
            self._layer_chosen = False
            if scene is not None:
                try:
                    self.refresh_layers(scene)
                except Exception:
                    pass
            state = self._file_panel_state.get(identity)
            if state is not None:
                self._apply_preferences(state.get("preferences", {}))
                wanted = str(state.get("current_style") or "")
                if wanted == DEFAULT_STYLE_NAME or wanted in self._styles:
                    self._current_style = wanted
                try:
                    self._set_leader_text_value(
                        str(state.get("leader_text") or ""))
                except Exception:
                    pass
                layer = state.get("layer")
                if layer:
                    index = self.layer.findData(layer)
                    if index >= 0:
                        blocked = self.layer.blockSignals(True)
                        try:
                            self.layer.setCurrentIndex(index)
                        finally:
                            self.layer.blockSignals(blocked)
                        self._layer_chosen = bool(
                            state.get("layer_chosen"))
            else:
                # First sight of this file in this panel: its
                # saved current style, or Default when it has
                # none, and no leader text from another file.
                if stored_current in self._styles:
                    prefs = self._styles[stored_current]
                else:
                    prefs = _style_preferences(_default_options())
                self._apply_preferences(prefs)
                try:
                    self._set_leader_text_value("")
                except Exception:
                    pass
            if scene is None:
                self._set_style_status(
                    "Open a file to save dimension styles in it. "
                    "Styles are not saved in the program.")
            elif self._styles:
                self._set_style_status(
                    "Dimension styles loaded from this file: "
                    + ", ".join(sorted(self._styles))
                    + ". They belong to this file only.")
            else:
                self._set_style_status(
                    "This file has no saved dimension styles. "
                    "Save style stores one in this file only.")
        self._refresh_style_combo(self._current_style)
        return True

    def _follow_active_file(self, force_viewport=None) -> bool:
        """Follow file-tab switches; styles stay with their file.

        The panel is shared by every open file, so it notices a
        tab switch by itself: the poll timer calls this, and so
        does every style/creation entry point. Returns True
        when the active file changed.
        """
        try:
            document, viewport, scene = self._current_file()
            if force_viewport is not None:
                forced_scene = _viewport_scene(force_viewport)
                if forced_scene is not None:
                    viewport = force_viewport
                    if forced_scene is not scene:
                        # The activating viewport is ahead of the
                        # active-document report; bind to it
                        # without claiming the reported document.
                        document = None
                    scene = forced_scene
            identity = _file_identity(scene, document)
            if (scene is getattr(self, "_bound_scene", None)
                    and document is getattr(
                        self, "_bound_document", None)
                    and identity != getattr(
                        self, "_bound_identity", None)
                    and identity is not None
                    and getattr(self, "_bound_identity", None) is not None
                    and identity[4:] == self._bound_identity[4:]):
                # Same document and same plugin_data, only the
                # file label changed: a rename or Save As of the
                # same file. Keep editing it, styles included,
                # instead of clearing the panel as a tab switch.
                state = self._file_panel_state.pop(
                    self._bound_identity, None)
                if state is not None:
                    self._file_panel_state[identity] = state
                self._bound_identity = identity
            if (scene is getattr(self, "_bound_scene", None)
                    and document is getattr(
                        self, "_bound_document", None)
                    and identity == getattr(
                        self, "_bound_identity", None)):
                if viewport is not None:
                    self._viewport = viewport
                # Same file: pick up a store changed in place
                # (for example by undo) without disturbing
                # unsaved panel tweaks.
                styles, stored_current = _dimension_style_store(scene)
                if styles != self._styles:
                    self._styles = styles
                    if (self._current_style != DEFAULT_STYLE_NAME
                            and self._current_style not in styles):
                        self._current_style = stored_current
                    self._refresh_style_combo(self._current_style)
                return False
            return self._bind_to_file(scene, document, viewport)
        except Exception:
            log.exception("Could not follow the active file")
            return False

    def _commit_style_store(self, styles: dict,
                            current_style: str) -> None:
        """Write styles to the bound file, then commit in panel.

        The panel list/current style change only after the
        write into that file plugin_data succeeds, so a failed
        save never leaves a phantom style listed.
        """
        _write_dimension_style_store(
            self._bound_scene, styles, current_style)
        self._styles = _clean_dimension_styles(styles)
        current = str(current_style or "").strip()
        if current != DEFAULT_STYLE_NAME and current not in self._styles:
            current = DEFAULT_STYLE_NAME
        self._current_style = current
        self._refresh_bound_identity()
        self._refresh_style_combo(current)

    def _apply_preferences(self, prefs: dict) -> None:
        """Apply saved preferences to the panel controls.

        Only whitelisted preference keys are read. The leader /
        callout text and the document layer are left untouched:
        they are content and document state, not style.
        """
        # A style saved before a field existed applies that
        # field at its factory default instead of keeping
        # whatever the panel happened to show.
        merged = _style_preferences(_default_options())
        merged.update(_style_preferences(dict(prefs or {})))
        prefs = merged

        def set_combo(field, key):
            if key in prefs:
                index = field.findData(prefs[key])
                if index >= 0:
                    field.setCurrentIndex(index)

        def set_number(field, key):
            if key in prefs:
                try:
                    field.setValue(float(prefs[key]))
                except Exception:
                    pass

        set_combo(self.leader_start_pattern, "leader_start_pattern")
        set_combo(self.leader_end_pattern, "leader_end_pattern")
        set_combo(self.leader_embrace_mode, "leader_embrace_mode")
        set_combo(self.leader_end_anchor, "leader_end_anchor")
        if "leader_start_arrow_normal_plane" in prefs:
            self.leader_start_arrow_normal_plane.setChecked(
                bool(prefs["leader_start_arrow_normal_plane"]))
        if "leader_end_arrow_normal_plane" in prefs:
            self.leader_end_arrow_normal_plane.setChecked(
                bool(prefs["leader_end_arrow_normal_plane"]))
        set_combo(self.baseline, "baseline")
        set_combo(self.text_justification, "text_justification")
        set_number(self.line_width, "line_width")
        set_number(self.line_height, "line_height")
        set_number(self.text_height, "height")
        set_number(self.text_extrusion, "extrusion")
        set_number(self.offset, "offset")
        set_number(self.text_margin, "text_margin")
        set_number(self.symbol_scale, "symbol_scale")
        set_number(self.arrow_angle, "arrow_angle")
        set_combo(self.plane, "plane")
        set_combo(self.leader_shape, "leader_shape")
        set_number(self.leader_curve_bulge, "leader_curve_bulge")
        if "leader_curve_segments" in prefs:
            try:
                self.leader_curve_segments.setValue(
                    int(prefs["leader_curve_segments"]))
            except Exception:
                pass
        set_number(self.leader_section_length,
                   "leader_section_length")
        set_number(self.leader_section_gap, "leader_section_gap")
        set_number(self.frame_line_width, "frame_line_width")
        if "frame_fill" in prefs:
            self.frame_fill.setChecked(bool(prefs["frame_fill"]))
        if "frame_fill_color" in prefs:
            try:
                self._frame_fill_color = _clean_rgb(
                    prefs["frame_fill_color"])
                self._update_frame_fill_button()
            except Exception:
                pass
        self._update_frame_fill_button()
        set_number(self.frame_fill_clearance,
                   "frame_fill_clearance")
        set_number(self.end_arrow_text_distance,
                   "end_arrow_text_distance")
        if "underline_text_box" in prefs:
            self.underline_text_box.setChecked(
                bool(prefs["underline_text_box"]))
        set_number(self.underline_height, "underline_height")
        if "font" in prefs:
            index = self.font.findData(_preferred_font(prefs["font"]))
            if index >= 0:
                self.font.setCurrentIndex(index)
        set_combo(self.color_mode, "color_mode")
        if "color" in prefs:
            try:
                red, green, blue = (
                    max(0.0, min(1.0, float(component)))
                    for component in prefs["color"][:3])
                self._color = (red, green, blue)
                self._update_color_button()
            except Exception:
                pass
        self.color_button.setEnabled(
            self.color_mode.currentData() == "custom")
        set_combo(self.unit_display, "unit_display")
        if "decimals" in prefs:
            try:
                self.decimals.setValue(int(prefs["decimals"]))
            except Exception:
                pass
        if "show_lines" in prefs:
            self.show_lines.setChecked(bool(prefs["show_lines"]))

    def apply_style(self, name=None) -> bool:
        """Apply a style saved in the active file only."""
        self._follow_active_file()
        name = str(name).strip() if name is not None else self._style_name()
        if name == DEFAULT_STYLE_NAME:
            prefs = _style_preferences(_default_options())
        elif name in self._styles:
            prefs = self._styles[name]
        else:
            self._set_style_status(
                f'No dimension style named "{name}" is saved in '
                "this file. Styles from other files and from "
                "the program are not available here. Type a "
                "name and use Save style to create it in this "
                "file.")
            return False
        if self._bound_scene is not None:
            try:
                # The chosen current style is part of this file,
                # so reopening it loads the same style again.
                self._commit_style_store(self._styles, name)
            except Exception as exc:
                log.exception("Could not save the current style")
                self._set_style_status(
                    f'Could not apply dimension style "{name}" '
                    f"in this file: {exc}")
                return False
        else:
            self._current_style = name
            self._refresh_style_combo(name)
        self._apply_preferences(prefs)
        self._set_style_status(
            f'Dimension style "{name}" applied from this file. '
            "It is saved only in this file.")
        return True

    def save_style(self, name=None) -> bool:
        """Save panel preferences as a style in this file only."""
        self._follow_active_file()
        name = str(name).strip() if name is not None else self._style_name()
        if not name:
            self._set_style_status(
                "Type a style name before saving the dimension "
                "preferences in this file.")
            return False
        if name == DEFAULT_STYLE_NAME:
            self._set_style_status(
                "The Default style cannot be overwritten. Type "
                "another name to save these preferences in this "
                "file.")
            return False
        if self._bound_scene is None:
            self._set_style_status(
                "Open a file before saving a dimension style. "
                "Styles are saved in the file, not in the "
                "program.")
            return False
        styles = dict(self._styles)
        styles[name] = _style_preferences(
            self._raw_options(self._bound_scene))
        try:
            self._commit_style_store(styles, name)
        except Exception as exc:
            log.exception("Could not save dimension style in file")
            self._set_style_status(
                f'Could not save dimension style "{name}" in '
                f"this file: {exc}")
            return False
        self._set_style_status(
            f'Dimension style "{name}" saved in this file '
            "only, in its plugin data. Save the file to keep "
            "it with the file; it will not appear in other "
            "files.")
        return True

    def delete_style(self, name=None) -> bool:
        """Delete a style from this file; panel prefs stay shown."""
        self._follow_active_file()
        name = str(name).strip() if name is not None else self._style_name()
        if name == DEFAULT_STYLE_NAME:
            self._set_style_status(
                "The Default style cannot be deleted.")
            return False
        if name not in self._styles:
            self._set_style_status(
                f'No dimension style named "{name}" is saved '
                "in this file.")
            return False
        styles = dict(self._styles)
        del styles[name]
        current = (DEFAULT_STYLE_NAME
                   if self._current_style == name
                   else self._current_style)
        try:
            self._commit_style_store(styles, current)
        except Exception as exc:
            log.exception("Could not delete dimension style in file")
            self._set_style_status(
                f'Could not delete dimension style "{name}" '
                f"from this file: {exc}")
            return False
        self._set_style_status(
            f'Dimension style "{name}" deleted from this '
            "file. The panel preferences were left unchanged.")
        return True


    def export_style(self, path=None) -> bool:
        """Export the named style of this file to a JSON file.

        A style saved in this file exports as saved; Default
        exports the factory preferences; a new typed name
        exports the current panel preferences under that name,
        without saving it in this file.
        """
        self._follow_active_file()
        name = self._style_name() or self._current_style
        if name == DEFAULT_STYLE_NAME:
            prefs = _style_preferences(_default_options())
            source = "the factory Default preferences"
        elif name in self._styles:
            prefs = self._styles[name]
            source = "the style saved in this file"
        else:
            prefs = _style_preferences(
                self._raw_options(self._bound_scene))
            source = "the current panel preferences"
        if path is None:
            if QFileDialog is None:
                self._set_style_status(
                    "No file dialog is available to export "
                    "the dimension style.")
                return False
            suggested = "".join(
                char if char.isalnum() or char in "-_ " else "_"
                for char in name).strip() or "dimension_style"
            path, _filter = QFileDialog.getSaveFileName(
                self, "Export dimension style",
                suggested + ".json",
                "Dimension style (*.json)")
            if not path:
                return False
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(
                    _style_export_payload(name, prefs), handle,
                    indent=2, sort_keys=True)
                handle.write("\n")
        except Exception as exc:
            log.exception("Could not export dimension style")
            self._set_style_status(
                f'Could not export dimension style "{name}": '
                f"{exc}")
            return False
        self._set_style_status(
            f'Dimension style "{name}" exported to {path} '
            f"from {source}. Import it in another file to "
            "use it there; it stays saved only in this file.")
        return True

    def import_style(self, path=None) -> bool:
        """Import a JSON style file into this file and apply it.

        Imported styles merge into this file plugin_data only,
        overwriting a same-named style in this file; other
        files and the program are untouched.
        """
        self._follow_active_file()
        if self._bound_scene is None:
            self._set_style_status(
                "Open a file before importing a dimension "
                "style. Styles are saved in the file, not in "
                "the program.")
            return False
        if path is None:
            if QFileDialog is None:
                self._set_style_status(
                    "No file dialog is available to import "
                    "a dimension style.")
                return False
            path, _filter = QFileDialog.getOpenFileName(
                self, "Import dimension style", "",
                "Dimension style (*.json)")
            if not path:
                return False
        try:
            with open(path, encoding="utf-8") as handle:
                imported, current = _parse_imported_styles(
                    json.load(handle))
        except Exception as exc:
            log.exception("Could not import dimension style")
            self._set_style_status(
                f"Could not import a dimension style from "
                f"{path}: {exc}")
            return False
        styles = dict(self._styles)
        styles.update(imported)
        try:
            self._commit_style_store(styles, current)
        except Exception as exc:
            log.exception("Could not save imported style in file")
            self._set_style_status(
                f"Could not import dimension style into this "
                f"file: {exc}")
            return False
        self._apply_preferences(imported[current])
        names = ", ".join(sorted(imported))
        self._set_style_status(
            f"Dimension style imported into this file only: "
            f"{names}. \"{current}\" is applied, plane "
            f"{imported[current].get('plane', 'xy').upper()}. "
            "Save the file to keep it with the file.")
        return True

    def _update_color_button(self) -> None:
        color = QColor.fromRgbF(*self._color)
        self.color_button.setStyleSheet(
            f"background-color: {color.name()}; color: "
            f"{'white' if color.lightness() < 128 else 'black'};")

    def _choose_color(self) -> None:
        picked = QColorDialog.getColor(
            QColor.fromRgbF(*self._color), self, "Measurement color")
        if not picked.isValid():
            return
        self._color = (picked.redF(), picked.greenF(), picked.blueF())
        self._update_color_button()

    def _update_frame_fill_button(self) -> None:
        self._frame_fill_color = _clean_rgb(
            getattr(self, "_frame_fill_color", (1.0, 1.0, 1.0)))
        color = QColor.fromRgbF(*self._frame_fill_color)
        self.frame_fill_button.setText(
            f"Frame fill color {color.name().upper()}...")
        self.frame_fill_button.setStyleSheet(
            f"background-color: {color.name()}; color: "
            f"{'white' if color.lightness() < 128 else 'black'};")

    def _choose_frame_fill_color(self) -> None:
        picked = QColorDialog.getColor(
            QColor.fromRgbF(*self._frame_fill_color), self,
            "Frame fill color")
        if not picked.isValid():
            return
        self._frame_fill_color = _clean_rgb(picked)
        # Picking a fill color means the user wants the fill:
        # turn it on instead of silently discarding the color.
        self.frame_fill.setChecked(True)
        self._update_frame_fill_button()
        self._set_style_status(
            "Frame fill color "
            + QColor.fromRgbF(*self._frame_fill_color).name().upper()
            + " selected and Fill frame background turned on. "
            "Create or Update applies it.")

    def refresh_layers(self, scene) -> None:
        """Keep the Layer field in step with the active document.

        Until the user picks a layer by hand, the field follows
        the document active layer, as the old dialog did.
        """
        names = [DEFAULT_LAYER]
        for item in getattr(scene, "layers", ()) or ():
            name = str(getattr(item, "name", "") or "")
            if name and name not in names:
                names.append(name)
        current = self.layer.currentData()
        if not self._layer_chosen or current not in names:
            try:
                current = active_layer(scene)
            except Exception:
                current = DEFAULT_LAYER
            if current not in names:
                current = DEFAULT_LAYER
            self._layer_chosen = False
        blocked = self.layer.blockSignals(True)
        try:
            self.layer.clear()
            for name in names:
                self.layer.addItem(name, name)
            index = self.layer.findData(current)
            self.layer.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.layer.blockSignals(blocked)

    def _raw_options(self, scene=None) -> dict:
        """Panel options for the already-bound file, no tab follow."""
        if scene is not None:
            self.refresh_layers(scene)
        text = self._leader_text_value()
        return {
            "style": self._current_style,
            "leader_start_pattern": self.leader_start_pattern.currentData(),
            "leader_end_pattern": self.leader_end_pattern.currentData(),
            "leader_start_arrow_normal_plane":
                self.leader_start_arrow_normal_plane.isChecked(),
            "leader_end_arrow_normal_plane":
                self.leader_end_arrow_normal_plane.isChecked(),
            "leader_embrace_mode":
                self.leader_embrace_mode.currentData(),
            "leader_end_anchor":
                self.leader_end_anchor.currentData(),
            "baseline": self.baseline.currentData(),
            "text_justification":
                self.text_justification.currentData(),
            "line_width": self.line_width.value(),
            "line_height": self.line_height.value(),
            "height": self.text_height.value(),
            "extrusion": self.text_extrusion.value(),
            "offset": self.offset.value(),
            "text_margin": self.text_margin.value(),
            "symbol_scale": self.symbol_scale.value(),
            "arrow_angle": self.arrow_angle.value(),
            "plane": _clean_plane(self.plane.currentData()),
            "view": _view_for_plane(self.plane.currentData()),
            "leader_text": text,
            "callout_text": text,
            "leader_shape": self.leader_shape.currentData(),
            "leader_curve_bulge": self.leader_curve_bulge.value(),
            "leader_curve_segments":
                self.leader_curve_segments.value(),
            "leader_section_length":
                self.leader_section_length.value(),
            "leader_section_gap": self.leader_section_gap.value(),
            "frame_line_width": self.frame_line_width.value(),
            "frame_fill": self.frame_fill.isChecked(),
            "frame_fill_color": list(self._frame_fill_color),
            "frame_fill_clearance":
                self.frame_fill_clearance.value(),
            "end_arrow_text_distance":
                self.end_arrow_text_distance.value(),
            "underline_text_box":
                self.underline_text_box.isChecked(),
            "underline_height": self.underline_height.value(),
            "font": self.font.currentData(),
            "color_mode": self.color_mode.currentData(),
            "color": list(self._color),
            "layer": self.layer.currentData(),
            "show_lines": self.show_lines.isChecked(),
            "unit_display": self.unit_display.currentData(),
            "decimals": self.decimals.value(),
            "arrow_style": "closed",
        }

    def options(self, scene=None) -> dict:
        """Options of the active file, following tab switches first.

        A scene passed explicitly is honoured only when it is
        the active file scene; otherwise the active document
        wins, so one file preferences are never used to create
        dimensions in another file.
        """
        self._follow_active_file()
        bound = getattr(self, "_bound_scene", None)
        if scene is not None and bound is None:
            document, viewport, active_scene = self._current_file()
            if active_scene is None:
                self._bind_to_file(scene, document, viewport)
                bound = scene
        return self._raw_options(bound)

    def set_viewport(self, viewport) -> None:
        """Point the panel at the viewport/file that activated it."""
        if viewport is not None:
            self._viewport = viewport
            if self._app is not None:
                try:
                    self._app.viewport = viewport
                except Exception:
                    pass
        self._follow_active_file(force_viewport=viewport)

    def showEvent(self, event) -> None:
        """Panel activation loads the active file own styles."""
        try:
            super().showEvent(event)
        except Exception:
            pass
        try:
            self._follow_active_file()
        except Exception:
            pass


_APP = None
_PANEL = None


def setup(app) -> None:
    """Pin the panel in the plugin windows and keep menu entries."""
    global _APP, _PANEL
    _APP = app
    try:
        _PANEL = Dimensions3DPanel(app)
        try:
            _PANEL._dock = app.add_panel(
                "Dimensions 3D", _PANEL, name="dimensions_3d")
        except Exception:
            log.exception("Could not pin the Dimensions 3D panel")
            _PANEL._dock = None
    except Exception:
        log.exception("Could not create the Dimensions 3D panel")
        _PANEL = None
    for label, action, tip in (
            ("Convert 2D Dimension to 3D",
             lambda: convert_dimension(app),
             "Convert the selected 2D dimension into solid, "
             "exportable 3D geometry."),
            ("Convert Line Group to 3D Leader Line",
             lambda: convert_leader(app),
             "Convert the selected group of lines into a solid "
             "3D leader line."),
            ("Create 3D Measurements",
             lambda: create_measurements(app),
             "Create GLB-exportable 3D length, area, and volume "
             "measurements from the current selection, using the "
             "Dimensions 3D panel settings."),
            ("Create 3D Callout",
             lambda: create_callouts(app),
             "Create editable, GLB-exportable text callouts, "
             "using the Dimensions 3D panel settings."),
            ("Drag Leader / Callout / Dimension Text",
             lambda: activate_drag_text(app),
             "Drag a generated leader, callout or dimension text in the "
             "viewport; the position is stored on the leader."),
            ("Drag Leader / Callout Start Point",
             lambda: activate_drag_start_point(app),
             "Drag the start arrow of a generated leader, callout or "
             "measurement leader along the reference object; the "
             "position is stored on the leader."),
            ("Edit Selected Leader / Callout Text...",
             lambda: edit_leader_text(app),
             "Change the text, several lines allowed, of the "
             "selected generated 3D leader or callout."),
            ("Update 3D Measurements",
             lambda: update_measurements(app),
             "Refresh generated 3D measurements and converted "
             "annotations.")):
        try:
            app.add_menu_action(label, action, tip=tip)
        except Exception:
            log.exception("Could not add menu action %s", label)
    log.info("Dimensions 3D loaded (key=%s)", getattr(app, "key", "?"))


class Dimensions3DTool(Tool):
    """Extensions entry that brings the pinned panel forward."""

    name = "Dimensions 3D"
    description = (
        "Convert 2D dimensions and line groups into solid 3D "
        "dimensions and leader lines.")
    uses_snap = False
    allow_inferences = False

    def on_activate(self, viewport):
        if _PANEL is not None:
            try:
                if _APP is not None and _PANEL._dock is not None:
                    _APP.show_panel(_PANEL._dock)
            except Exception:
                pass
            try:
                _PANEL.set_viewport(viewport)
                _PANEL.show()
                _PANEL.raise_()
            except Exception:
                pass
            try:
                viewport.flash_status("Dimensions 3D panel opened.", 3000)
            except Exception:
                pass
            return
        if _APP is not None:
            setup(_APP)

    def on_deactivate(self, viewport):
        pass

