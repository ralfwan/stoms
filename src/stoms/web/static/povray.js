/* Export the current STOMS viewer scene as a self-contained .zip bundle
 * ready to render with fkraushofer/atomic-povray + POV-Ray.
 *
 * Pure JS, zero dependencies: works identically in the web viewer (viewer.js),
 * Jupyter notebook widget, and standalone exported HTML (embed.js).
 *
 * Public globals:
 *   createZipArchive(entries)            -> Uint8Array (PKZIP, store method 0)
 *   povrayBundleFiles(panel, options)    -> { filename, files, metadata }
 *   buildPovrayBundle(panel, options)    -> { filename, bytes, files, metadata }
 */

// ------------------------------------------------------------------ ZIP writer

const _ZIP_CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i += 1) {
    let c = i;
    for (let k = 0; k < 8; k += 1) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    table[i] = c >>> 0;
  }
  return table;
})();

function _zipCrc32(bytes) {
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i += 1) {
    crc = _ZIP_CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function _zipUtf8(text) {
  if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(text);
  // Fallback for minimal JS runtimes without TextEncoder.
  const encoded = unescape(encodeURIComponent(text));
  const out = new Uint8Array(encoded.length);
  for (let i = 0; i < encoded.length; i += 1) out[i] = encoded.charCodeAt(i);
  return out;
}

function _zipDosTimestamp(date = new Date()) {
  const year = Math.max(1980, date.getFullYear());
  const dosTime = ((date.getHours() & 0x1f) << 11) | ((date.getMinutes() & 0x3f) << 5) | ((date.getSeconds() >> 1) & 0x1f);
  const dosDate = (((year - 1980) & 0x7f) << 9) | (((date.getMonth() + 1) & 0x0f) << 5) | (date.getDate() & 0x1f);
  return { dosTime, dosDate };
}

/**
 * Pack `{ name, data }` entries into a standard PKZIP archive (method 0 / store).
 * Readable by Python's `zipfile`, `unzip`, macOS Archive Utility, and Windows Explorer.
 */
function createZipArchive(entries, date = new Date()) {
  const { dosTime, dosDate } = _zipDosTimestamp(date);
  const prepared = entries.map((entry) => {
    const nameBytes = _zipUtf8(String(entry.name));
    const dataBytes = entry.data instanceof Uint8Array ? entry.data : _zipUtf8(String(entry.data));
    return { nameBytes, dataBytes, crc: _zipCrc32(dataBytes), offset: 0 };
  });

  let localTotal = 0;
  let centralTotal = 0;
  for (const item of prepared) {
    item.offset = localTotal;
    localTotal += 30 + item.nameBytes.length + item.dataBytes.length;
    centralTotal += 46 + item.nameBytes.length;
  }

  const out = new Uint8Array(localTotal + centralTotal + 22);
  const view = new DataView(out.buffer);
  let pos = 0;

  // Local file headers + file payloads.
  for (const item of prepared) {
    view.setUint32(pos, 0x04034b50, true); // Local file header signature
    view.setUint16(pos + 4, 20, true); // Version needed to extract (2.0)
    view.setUint16(pos + 6, 0x0800, true); // General purpose bit flag (UTF-8)
    view.setUint16(pos + 8, 0, true); // Compression method: 0 (store)
    view.setUint16(pos + 10, dosTime, true);
    view.setUint16(pos + 12, dosDate, true);
    view.setUint32(pos + 14, item.crc, true);
    view.setUint32(pos + 18, item.dataBytes.length, true);
    view.setUint32(pos + 22, item.dataBytes.length, true);
    view.setUint16(pos + 26, item.nameBytes.length, true);
    view.setUint16(pos + 28, 0, true); // Extra field length
    pos += 30;
    out.set(item.nameBytes, pos);
    pos += item.nameBytes.length;
    out.set(item.dataBytes, pos);
    pos += item.dataBytes.length;
  }

  // Central directory headers.
  const centralOffset = pos;
  for (const item of prepared) {
    view.setUint32(pos, 0x02014b50, true); // Central file header signature
    view.setUint16(pos + 4, 20, true); // Version made by
    view.setUint16(pos + 6, 20, true); // Version needed to extract
    view.setUint16(pos + 8, 0x0800, true); // UTF-8 filename flag
    view.setUint16(pos + 10, 0, true); // Compression method: 0 (store)
    view.setUint16(pos + 12, dosTime, true);
    view.setUint16(pos + 14, dosDate, true);
    view.setUint32(pos + 16, item.crc, true);
    view.setUint32(pos + 20, item.dataBytes.length, true);
    view.setUint32(pos + 24, item.dataBytes.length, true);
    view.setUint16(pos + 28, item.nameBytes.length, true);
    view.setUint16(pos + 30, 0, true); // Extra field length
    view.setUint16(pos + 32, 0, true); // Comment length
    view.setUint16(pos + 34, 0, true); // Disk number start
    view.setUint16(pos + 36, 0, true); // Internal file attributes
    view.setUint32(pos + 38, 0, true); // External file attributes
    view.setUint32(pos + 42, item.offset, true); // Relative offset of local header
    pos += 46;
    out.set(item.nameBytes, pos);
    pos += item.nameBytes.length;
  }

  // End of central directory record.
  view.setUint32(pos, 0x06054b50, true);
  view.setUint16(pos + 4, 0, true); // Disk number
  view.setUint16(pos + 6, 0, true); // Start disk
  view.setUint16(pos + 8, prepared.length, true);
  view.setUint16(pos + 10, prepared.length, true);
  view.setUint32(pos + 12, centralTotal, true);
  view.setUint32(pos + 16, centralOffset, true);
  view.setUint16(pos + 20, 0, true); // Comment length
  return out;
}

// --------------------------------------------------------- atomic-povray export

function _povNum(value, digits = 6) {
  if (!Number.isFinite(value)) return "0.0";
  const rounded = Math.abs(value) < 1e-12 ? 0 : value;
  return Number(rounded.toFixed(digits)).toString().includes(".")
    ? Number(rounded.toFixed(digits)).toString()
    : `${Number(rounded.toFixed(digits))}.0`;
}

function _povVec(vec, digits = 6) {
  return `(${_povNum(vec[0], digits)}, ${_povNum(vec[1], digits)}, ${_povNum(vec[2], digits)})`;
}

function _povHex6(colour, fallback = "#cccccc") {
  if (typeof colour !== "string") return fallback;
  const trimmed = colour.trim();
  if (/^#[0-9a-fA-F]{6}$/.test(trimmed)) return trimmed.toLowerCase();
  if (/^#[0-9a-fA-F]{3}$/.test(trimmed)) {
    const [, r, g, b] = trimmed;
    return `#${r}${r}${g}${g}${b}${b}`.toLowerCase();
  }
  const rgb = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/.exec(trimmed);
  if (rgb) {
    const hex = (n) => Math.max(0, Math.min(255, Number(n))).toString(16).padStart(2, "0");
    return `#${hex(rgb[1])}${hex(rgb[2])}${hex(rgb[3])}`;
  }
  return fallback;
}

function _povSafeStem(value) {
  return String(value || "structure").replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._]+|[._]+$/g, "") || "structure";
}

function _povPairKey(a, b) {
  return a <= b ? `${a}-${b}` : `${b}-${a}`;
}

function _povExtxyz(atoms, symbols, cell) {
  const fmt = (v) => (Number.isFinite(v) ? v.toFixed(8) : "0.00000000");
  const hasValidCell = Array.isArray(cell) && cell.length === 3
    && cell.every((row) => Array.isArray(row) && row.length === 3 && row.every(Number.isFinite))
    && cell.some((row) => Math.hypot(row[0], row[1], row[2]) > 1e-8);
  const header = [
    hasValidCell ? `Lattice="${cell.flat().map(fmt).join(" ")}"` : null,
    "Properties=species:S:1:pos:R:3",
    'pbc="F F F"',
  ].filter(Boolean).join(" ");
  const rows = atoms.map((atom) => {
    const sym = symbols[atom.index] ?? "X";
    const [x, y, z] = atom.position;
    return `${sym} ${fmt(x)} ${fmt(y)} ${fmt(z)}`;
  });
  return `${atoms.length}\n${header}\n${rows.join("\n")}${rows.length ? "\n" : ""}`;
}

function _povCamera(scene, view, viewportWidth, viewportHeight, renderWidth, renderHeight) {
  const R = view?.R ?? [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const scale = Number.isFinite(view?.scale) && view.scale > 0 ? view.scale : 25;
  const pan = Array.isArray(view?.pan) && view.pan.length === 2 ? view.pan : [0, 0];
  const centre = Array.isArray(scene?.centre) && scene.centre.length === 3 ? scene.centre : [0, 0, 0];

  // In STOMS projector:
  //   screen_x = dot(R[0], p - c) * s + width / 2 + px
  //   screen_y = height / 2 - dot(R[1], p - c) * s + py
  //   screen_z = dot(R[2], p - c)  (out of screen toward viewer)
  // World point projecting to screen centre (width/2, height/2):
  const dx = -pan[0] / scale;
  const dy = pan[1] / scale;
  const target = [
    centre[0] + dx * R[0][0] + dy * R[1][0],
    centre[1] + dx * R[0][1] + dy * R[1][1],
    centre[2] + dx * R[0][2] + dy * R[1][2],
  ];

  // Bound the scene radius around target so the orthographic camera stays well
  // outside the structure (and get_default_light places the key light cleanly).
  let maxRadius = 10.0;
  const visit = (p) => {
    const d = Math.hypot(p[0] - target[0], p[1] - target[1], p[2] - target[2]);
    if (d > maxRadius) maxRadius = d;
  };
  for (const atom of scene.atoms ?? []) visit(atom.position);
  for (const [a, b] of scene.cellEdges ?? []) { visit(a); visit(b); }
  for (const plane of scene.planes ?? []) for (const p of plane.polygon ?? []) visit(p);

  const distance = Math.max(50.0, 4.0 * maxRadius);
  // atomic-povray Camera.orthographic(direction, target, up, width):
  //   location = target - direction  (camera sits at +distance * R[2])
  //   view = normalize(direction) = -R[2]  (looking into the screen)
  //   right = cross(view, up) = cross(-R[2], R[1]) = +R[0]
  const direction = [-distance * R[2][0], -distance * R[2][1], -distance * R[2][2]];
  const up = [R[1][0], R[1][1], R[1][2]];
  const cameraWidth = viewportWidth / scale;

  return {
    direction,
    target,
    up,
    width: cameraWidth,
    renderWidth,
    renderHeight,
  };
}

function _povShownCell(scene) {
  const structure = scene.structure;
  if (!structure?.cell || !Array.isArray(structure.cell) || structure.cell.length !== 3) return null;
  const [A, B, C] = structure.cell;
  if (!scene.transform?.matrix) {
    // Check if repeat expanded the cell; cellEdges or structure.cell is available.
    return structure.cell;
  }
  return scene.transform.matrix.map((row) => [
    A[0] * row[0] + B[0] * row[1] + C[0] * row[2],
    A[1] * row[0] + B[1] * row[1] + C[1] * row[2],
    A[2] * row[0] + B[2] * row[1] + C[2] * row[2],
  ]);
}

function _povCollectStyles(scene, symbols) {
  const atoms = scene.atoms ?? [];
  // Determine a baseline (radius, colour) for each element present in the scene
  // using the first non-hidden-centre atom (or first atom) of that element.
  const elementStyles = new Map();
  for (const atom of atoms) {
    const sym = symbols[atom.index] ?? "X";
    if (!elementStyles.has(sym) || (!atom.hiddenCentre && elementStyles.get(sym).fromHidden)) {
      elementStyles.set(sym, {
        radius: Number(atom.radius) || 0.4,
        colour: _povHex6(atom.colour),
        fromHidden: Boolean(atom.hiddenCentre),
      });
    }
  }

  // Any atom whose colour, radius, or visibility differs from its element baseline
  // gets an explicit source_atom_overrides entry keyed by its exported 0-based index.
  const overrides = [];
  atoms.forEach((atom, exportedIdx) => {
    const sym = symbols[atom.index] ?? "X";
    const base = elementStyles.get(sym);
    const hex = _povHex6(atom.colour);
    const radius = Number(atom.radius) || base.radius;
    const diffColour = hex !== base.colour;
    const diffRadius = Math.abs(radius - base.radius) > 1e-4;
    if (atom.hiddenCentre) {
      overrides.push({ index: exportedIdx, visible: false, colour: null, radius: null });
    } else if (diffColour || diffRadius) {
      overrides.push({
        index: exportedIdx,
        visible: null,
        colour: diffColour ? hex : null,
        radius: diffRadius ? radius : null,
      });
    }
  });

  return {
    elements: [...elementStyles.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([symbol, style]) => ({ symbol, radius: style.radius, colour: style.colour })),
    overrides,
  };
}

function _povCollectBonds(scene, prefs, symbols, presentElements) {
  const style = scene.style ?? prefs?.style ?? "ball-and-stick";
  const drawBonds = style !== "space-filling" && (prefs?.bonds !== false);
  const drawPolyhedra = style !== "space-filling" && style !== "wireframe"
    && Boolean(prefs?.polyhedra) && (scene.polyhedra?.length ?? 0) > 0;
  const needBondRules = drawBonds || drawPolyhedra;
  const rules = [];
  if (needBondRules) {
    const cutoffs = prefs?.cutoffs ?? {};
    const minimums = prefs?.bondMinimums ?? {};
    const cutoffFn = typeof defaultCutoff === "function" ? defaultCutoff : null;
    for (let i = 0; i < presentElements.length; i += 1) {
      for (let j = i; j < presentElements.length; j += 1) {
        const a = presentElements[i];
        const b = presentElements[j];
        const key = _povPairKey(a, b);
        const maxD = Number.isFinite(cutoffs[key]) ? cutoffs[key] : (cutoffFn ? cutoffFn(a, b) : 0);
        const minD = Number.isFinite(minimums[key]) ? Math.max(0, minimums[key]) : 0;
        if (maxD > minD && maxD > 0) {
          rules.push({ elementA: a, elementB: b, minDistance: minD, maxDistance: maxD });
        }
      }
    }
  }

  const polyhedronRules = [];
  if (drawPolyhedra) {
    const nonmetals = typeof NONMETALS !== "undefined" ? NONMETALS : new Set(["H", "B", "C", "N", "O", "F", "Si", "P", "S", "Cl", "As", "Se", "Br", "Te", "I"]);
    const tm = typeof TRANSITION_METALS !== "undefined" ? TRANSITION_METALS : new Set();
    const configuredCentres = Array.isArray(prefs?.polyCenters)
      ? new Set(prefs.polyCenters)
      : new Set(symbols.filter((s) => tm.has(s)));
    const ligandElements = presentElements.filter((el) => nonmetals.has(el));
    if (ligandElements.length) {
      for (const el of presentElements) {
        if (configuredCentres.has(el)) {
          polyhedronRules.push({ centerElement: el, ligandElements });
        }
      }
    }
  }

  return {
    drawBonds,
    drawPolyhedra: drawPolyhedra && polyhedronRules.length > 0,
    bondRadius: Number(scene.bondRadius ?? prefs?.appearance?.bondRadius ?? 0.08),
    rules,
    polyhedronRules,
    polyAlpha: Number(scene.appearance?.polyAlpha ?? prefs?.appearance?.polyAlpha ?? 0.45),
    polyEdges: Boolean(scene.appearance?.polyEdges ?? prefs?.appearance?.polyEdges ?? true),
  };
}

function _povCollectPlanes(scene, prefs) {
  const alpha = Number(scene.appearance?.planeAlpha ?? prefs?.appearance?.planeAlpha ?? 0.2);
  const planes = [];
  for (const plane of scene.planes ?? []) {
    const poly = plane?.polygon;
    if (!Array.isArray(poly) || poly.length < 3) continue;
    const faces = [];
    for (let k = 1; k < poly.length - 1; k += 1) faces.push([0, k, k + 1]);
    planes.push({
      colour: _povHex6(plane.colour, "#4a78c2"),
      alpha: Math.max(0, Math.min(1, alpha)),
      vertices: poly.map((p) => [Number(p[0]), Number(p[1]), Number(p[2])]),
      faces,
    });
  }
  return planes;
}

function _povCollectCellEdges(scene) {
  const edges = [];
  for (const edge of scene.cellEdges ?? []) {
    if (!Array.isArray(edge) || edge.length !== 2) continue;
    const [a, b] = edge;
    const len = Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
    if (len > 1e-6) edges.push([a, b]);
  }
  return edges;
}

function _povRenderScript(config) {
  const {
    stem,
    camera,
    styles,
    bonds,
    planes,
    cellEdges,
    background,
    drawAtoms,
    cellColour,
  } = config;

  const imports = [
    "AtomStyle",
    ...(styles.overrides.length ? ["AtomStyleOverride"] : []),
    "Background",
    ...(bonds.rules.length ? ["BondRule"] : []),
    "BondStyle",
    "Camera",
    "Color",
    ...(bonds.polyhedronRules.length ? ["CoordinationPolyhedronRule"] : []),
    ...(cellEdges.length ? ["CylinderPrimitive"] : []),
    "DisplayBounds",
    ...((planes.length || cellEdges.length) ? ["Material"] : []),
    ...(bonds.drawPolyhedra ? ["PolyhedronEdgeStyle", "PolyhedronStyle"] : []),
    "RenderConfig",
    "StyleConfig",
    ...(planes.length ? ["TriangleMeshPrimitive"] : []),
    "apply_styles",
    "build_geometry",
    "get_default_light",
    "load_structure",
    "make_scene",
    "render_scene",
    "write_ini",
    "write_scene",
  ];

  const lines = [
    `"""Render ${stem} with atomic-povray + POV-Ray.`,
    "",
    "Generated by STOMS. Run with:",
    "",
    "    python render.py",
    "",
    "To generate standalone .pov and .ini files without invoking POV-Ray:",
    "",
    "    python render.py --pov-only",
    '"""',
    "",
    "from __future__ import annotations",
    "",
    "import argparse",
    "from os import environ",
    "from pathlib import Path",
    "from shutil import which",
    "",
    "import numpy as np",
    "from atomic_povray import (",
    ...imports.map((name) => `    ${name},`),
    ")",
    "",
    "HERE = Path(__file__).resolve().parent",
    'INPUT = HERE / "structure.extxyz"',
    `OUTPUT = HERE / "${stem}.png"`,
    "",
    "# Render settings (adjust quality=3 for quick previews, quality=9+ for final figures).",
    `RENDER_WIDTH = ${camera.renderWidth}`,
    `RENDER_HEIGHT = ${camera.renderHeight}`,
    "QUALITY = 5",
    `TRANSPARENT_BACKGROUND = ${background.transparent ? "True" : "False"}`,
    `BACKGROUND_HEX = "${background.hex}"`,
  ];

  if (cellEdges.length) {
    lines.push("SHOW_CELL_EDGES = True");
    lines.push(`CELL_EDGE_COLOR = "${cellColour}"`);
    lines.push("CELL_EDGE_RADIUS = 0.025");
  }
  if (planes.length) {
    lines.push("SHOW_PLANES = True");
  }

  lines.push(
    "",
    '# POV-Ray executable (set the POVRAY env var or edit this path if needed).',
    'POVRAY = environ.get("POVRAY", "povray")',
    "",
    "# Camera exported from STOMS (orthographic projection matching viewport framing).",
    `CAMERA_DIRECTION = ${_povVec(camera.direction)}`,
    `CAMERA_TARGET = ${_povVec(camera.target)}`,
    `CAMERA_UP = ${_povVec(camera.up)}`,
    `CAMERA_WIDTH = ${_povNum(camera.width)}`,
    "",
    "# Element colours and effective radii (Angstrom) from STOMS.",
    "ELEMENT_STYLES = {",
    ...styles.elements.map(
      (e) => `    "${e.symbol}": AtomStyle(radius=${_povNum(e.radius, 4)}, color=Color.from_hex("${e.colour}")),`,
    ),
    "}",
  );

  if (styles.overrides.length) {
    lines.push("", "# Per-atom overrides (selection paint/scale, property colouring, or hidden polyhedron centres).");
    lines.push("ATOM_OVERRIDES = {");
    for (const ov of styles.overrides) {
      const parts = [];
      if (ov.visible === false) parts.push("visible=False");
      if (ov.colour) parts.push(`color=Color.from_hex("${ov.colour}")`);
      if (ov.radius !== null) parts.push(`radius=${_povNum(ov.radius, 4)}`);
      lines.push(`    ${ov.index}: AtomStyleOverride(${parts.join(", ")}),`);
    }
    lines.push("}");
  }

  lines.push("", "# Bond cutoffs from STOMS (extension_mode='none': repeat/slice/hidden are already baked in).");
  if (bonds.rules.length) {
    lines.push("BOND_RULES = (");
    for (const rule of bonds.rules) {
      lines.push(
        `    BondRule("${rule.elementA}", "${rule.elementB}", ${_povNum(rule.minDistance, 4)}, ${_povNum(rule.maxDistance, 4)}, extension_mode="none"),`,
      );
    }
    lines.push(")");
  } else {
    lines.push("BOND_RULES = ()");
  }

  if (bonds.polyhedronRules.length) {
    lines.push("", "# Coordination polyhedra from STOMS.");
    lines.push("POLYHEDRON_RULES = (");
    for (const pr of bonds.polyhedronRules) {
      const ligands = pr.ligandElements.map((s) => `"${s}"`).join(", ");
      lines.push(
        `    CoordinationPolyhedronRule(center_element="${pr.centerElement}", ligand_elements=frozenset((${ligands}${pr.ligandElements.length === 1 ? "," : ""})), boundary_mode="visible"),`,
      );
    }
    lines.push(")");
  }

  if (planes.length) {
    lines.push("", "# Crystal / atom planes exported from STOMS as double-illuminated triangle meshes.");
    lines.push("PLANE_SPECS = (");
    for (const plane of planes) {
      const verts = plane.vertices.map((v) => _povVec(v, 5)).join(", ");
      const faces = plane.faces.map((f) => `(${f[0]}, ${f[1]}, ${f[2]})`).join(", ");
      lines.push(`    ("${plane.colour}", ${_povNum(plane.alpha, 4)}, (${verts}), (${faces}${plane.faces.length === 1 ? "," : ""})),`);
    }
    lines.push(")");
  }

  if (cellEdges.length) {
    lines.push("", "# Unit-cell outline edges from STOMS.");
    lines.push("CELL_EDGES = (");
    for (const [a, b] of cellEdges) {
      lines.push(`    (${_povVec(a, 5)}, ${_povVec(b, 5)}),`);
    }
    lines.push(")");
  }

  lines.push(
    "",
    "",
    "def _bounds_for_exported_atoms(atoms) -> DisplayBounds:",
    '    """Keep every exported atom exactly once without periodic replication."""',
    "    if len(atoms) == 0:",
    "        return DisplayBounds()",
    "    span = np.ptp(atoms.positions, axis=0)",
    "    # Use a padded orthorhombic box wider than 2*span so all fractional",
    "    # coordinates lie within a <0.5 range and only image shift (0, 0, 0) matches.",
    "    atoms.set_cell(np.diag(np.maximum(span, 1.0) * 2.0 + 10.0))",
    "    atoms.set_pbc(False)",
    "    frac = atoms.get_scaled_positions(wrap=False)",
    "    eps = 1e-3",
    "    return DisplayBounds(",
    "        fractional_ranges=tuple(",
    "            (float(frac[:, axis].min() - eps), float(frac[:, axis].max() + eps))",
    "            for axis in range(3)",
    "        ),",
    "        lower_allow_bond_extensions=(False, False, False),",
    "        upper_allow_bond_extensions=(False, False, False),",
    "    )",
    "",
    "",
    "def build_scene():",
    "    structure = load_structure(INPUT)",
    "    bounds = _bounds_for_exported_atoms(structure.atoms)",
    "    geometry = build_geometry(",
    "        structure,",
    "        bounds=bounds,",
    "        bond_rules=BOND_RULES,",
    ...(bonds.polyhedronRules.length ? ["        polyhedron_rules=POLYHEDRON_RULES,"] : []),
    "    )",
    "    style = StyleConfig(",
    "        atom_size_scale=1.0,",
    "        bond_size_scale=1.0,",
    `        draw_atoms=${drawAtoms ? "True" : "False"},`,
    `        draw_bonds=${bonds.drawBonds ? "True" : "False"},`,
    `        draw_polyhedra=${bonds.drawPolyhedra ? "True" : "False"},`,
    "        elements=ELEMENT_STYLES,",
    ...(styles.overrides.length ? ["        source_atom_overrides=ATOM_OVERRIDES,"] : []),
    `        default_bond=BondStyle(radius=${_povNum(bonds.bondRadius, 4)}, split_by_atom_color=True),`,
    ...(bonds.drawPolyhedra
      ? [
        `        default_polyhedron=PolyhedronStyle(alpha=${_povNum(bonds.polyAlpha, 4)}, edges=PolyhedronEdgeStyle(visible=${bonds.polyEdges ? "True" : "False"})),`,
      ]
      : []),
    "    )",
    "    styled = apply_styles(geometry, style)",
    "    extra_primitives = []",
  );

  if (cellEdges.length) {
    lines.push(
      "    if SHOW_CELL_EDGES:",
      "        cell_material = Material(color=Color.from_hex(CELL_EDGE_COLOR))",
      "        for start, end in CELL_EDGES:",
      "            extra_primitives.append(",
      "                CylinderPrimitive(start=start, end=end, radius=CELL_EDGE_RADIUS, material=cell_material)",
      "            )",
    );
  }
  if (planes.length) {
    lines.push(
      "    if SHOW_PLANES:",
      "        for hex_colour, alpha, vertices, faces in PLANE_SPECS:",
      "            extra_primitives.append(",
      "                TriangleMeshPrimitive(",
      "                    vertices=vertices,",
      "                    faces=faces,",
      "                    material=Material(color=Color.from_hex(hex_colour, alpha=alpha)),",
      "                    two_sided_lighting=True,",
      "                )",
      "            )",
    );
  }

  lines.push(
    "    camera = Camera.orthographic(",
    "        direction=CAMERA_DIRECTION,",
    "        target=CAMERA_TARGET,",
    "        up=CAMERA_UP,",
    "        width=CAMERA_WIDTH,",
    "    )",
    "    return make_scene(",
    "        styled.primitives,",
    "        camera=camera,",
    "        lights=(get_default_light(camera),),",
    "        background=Background(Color.from_hex(BACKGROUND_HEX)),",
    "        extra_primitives=tuple(extra_primitives),",
    "    )",
    "",
    "",
    "def main() -> None:",
    '    parser = argparse.ArgumentParser(description="Render STOMS scene with atomic-povray.")',
    '    parser.add_argument("--pov-only", action="store_true", help="Write .pov and .ini files without running POV-Ray.")',
    "    args = parser.parse_args()",
    "",
    "    scene = build_scene()",
    "    povray_executable = None if args.pov_only else which(POVRAY)",
    "    config = RenderConfig(",
    "        width=RENDER_WIDTH,",
    "        height=RENDER_HEIGHT,",
    "        quality=QUALITY,",
    "        transparent=TRANSPARENT_BACKGROUND,",
    '        executable=povray_executable or POVRAY,',
    "    )",
    "    if povray_executable is None:",
    '        scene_path = OUTPUT.with_suffix(".pov")',
    "        write_scene(scene, scene_path, width=config.width, height=config.height)",
    "        ini_path = write_ini(scene_path, OUTPUT, config)",
    "        if args.pov_only:",
    '            print(f"Wrote {scene_path.name} and {ini_path.name}")',
    "        else:",
    "            print(",
    '                f"POV-Ray executable {POVRAY!r} not found on PATH; "',
    '                f"wrote {scene_path.name} and {ini_path.name} instead. "',
    '                "Install POV-Ray 3.7+ or set POVRAY=/path/to/povray and re-run."',
    "            )",
    "        return",
    "",
    "    result = render_scene(scene, OUTPUT, config)",
    '    print(f"Rendered {result.image_path}")',
    "",
    "",
    'if __name__ == "__main__":',
    "    main()",
    "",
  );
  return lines.join("\n");
}

function _povReadme(config) {
  const { stem, atomCount, styles, bonds, planes, cellEdges, camera, skipped } = config;
  const carried = [
    `- **Structure (\`structure.extxyz\`):** ${atomCount} visible atom${atomCount === 1 ? "" : "s"} (${styles.elements.map((e) => e.symbol).join(", ") || "none"}) with STOMS supercell repeat, cell transform, slice, and hidden elements/atoms already applied.`,
    `- **Camera:** orthographic projection matching the STOMS orientation, zoom, pan, and aspect ratio (${camera.renderWidth} × ${camera.renderHeight} px).`,
    `- **Atoms:** element colours and effective radii${styles.overrides.length ? ` plus ${styles.overrides.length} per-atom override(s)` : ""}.`,
    `- **Bonds:** ${bonds.drawBonds ? `${bonds.rules.length} pair cutoff rule(s), radius ${_povNum(bonds.bondRadius, 3)} Å` : "disabled"}.`,
    `- **Polyhedra:** ${bonds.drawPolyhedra ? `${bonds.polyhedronRules.length} coordination polyhedron rule(s) (alpha ${_povNum(bonds.polyAlpha, 2)}, edges ${bonds.polyEdges ? "on" : "off"})` : "disabled"}.`,
    `- **Planes:** ${planes.length ? `${planes.length} plane mesh(es) rendered via atomic-povray extra_primitives (double-illuminated)` : "none"}.`,
    `- **Unit-cell outline:** ${cellEdges.length ? `${cellEdges.length} edge(s) rendered via extra_primitives (toggle SHOW_CELL_EDGES in render.py)` : "off"}.`,
  ];

  const notes = [
    "- Interactive 2D overlays (axis tripod, annotations, measurement labels, and selection rings) are not part of the 3D ray-traced scene.",
    "- Web-viewer shading presets (ambient occlusion, cartoon/toon, glass) are not mapped 1:1; customize `Finish`, `Radiosity`, or `DepthShading` in `render.py` using `atomic-povray`.",
    ...skipped.map((item) => `- ${item}`),
  ];

  return [
    `# STOMS -> atomic-povray bundle (${stem})`,
    "",
    "This self-contained bundle was exported from STOMS for publication-grade ray tracing",
    "with [fkraushofer/atomic-povray](https://github.com/fkraushofer/atomic-povray) and POV-Ray 3.7+.",
    "",
    "## Quick start",
    "",
    "1. Install `atomic-povray` (and `ase`, `numpy` if not already installed):",
    "",
    "   ```bash",
    "   pip install git+https://github.com/fkraushofer/atomic-povray.git",
    "   ```",
    "",
    "2. Install [POV-Ray 3.7+](https://www.povray.org/) and ensure `povray` is on `PATH`",
    "   (or set the `POVRAY` environment variable to the executable path).",
    "",
    "3. Render the image:",
    "",
    "   ```bash",
    "   python render.py",
    "   ```",
    "",
    "   To write standalone `.pov` + `.ini` files without invoking POV-Ray:",
    "",
    "   ```bash",
    "   python render.py --pov-only",
    "   ```",
    "",
    "## Carried over from STOMS",
    "",
    ...carried,
    "",
    "## Not carried over / notes",
    "",
    ...notes,
    "",
  ].join("\n");
}

/**
 * Generate the text contents of the atomic-povray export bundle from a STOMS panel.
 * Accepts optional overrides (`view`, `prefs`, `background`, `viewport`, `stem`) for
 * headless/unit testing as well as live browser exports.
 */
function povrayBundleFiles(panel, options = {}) {
  const scene = panel?.scene ?? options.scene;
  if (!scene) throw new Error("No structure scene is ready to export.");
  const structure = scene.structure;
  const symbols = structure?.symbols ?? [];
  const prefs = options.prefs ?? (typeof viewerPrefs !== "undefined" ? viewerPrefs : {});
  const view = options.view ?? (typeof sharedView !== "undefined" ? sharedView : {});

  const stageRect = panel?.stage?.getBoundingClientRect?.();
  const canvas = panel?.canvas ?? panel?.stage?.querySelector?.("canvas");
  const viewportWidth = Math.max(
    1,
    Number(options.viewport?.width)
      || Math.round(stageRect?.width || canvas?.clientWidth || canvas?.width || 800),
  );
  const viewportHeight = Math.max(
    1,
    Number(options.viewport?.height)
      || Math.round(stageRect?.height || canvas?.clientHeight || canvas?.height || 600),
  );

  const exportFrame = prefs?.exportFrame ?? {};
  const aspect = viewportWidth / viewportHeight;
  let renderWidth;
  let renderHeight;
  if (Number.isFinite(exportFrame.width) && exportFrame.width > 0 && Number.isFinite(exportFrame.height) && exportFrame.height > 0) {
    renderWidth = Math.round(exportFrame.width);
    renderHeight = Math.round(exportFrame.height);
  } else if (Number.isFinite(exportFrame.width) && exportFrame.width > 0) {
    renderWidth = Math.round(exportFrame.width);
    renderHeight = Math.max(1, Math.round(renderWidth / aspect));
  } else if (Number.isFinite(exportFrame.height) && exportFrame.height > 0) {
    renderHeight = Math.round(exportFrame.height);
    renderWidth = Math.max(1, Math.round(renderHeight * aspect));
  } else {
    const scaleFactor = 2;
    renderWidth = Math.max(400, Math.round(viewportWidth * scaleFactor));
    renderHeight = Math.max(300, Math.round(viewportHeight * scaleFactor));
  }

  let bgHex = "#ffffff";
  let bgTransparent = false;
  if (options.background) {
    bgTransparent = Boolean(options.background.transparent || options.background.alpha === 0);
    bgHex = _povHex6(options.background.fill || options.background.colour, "#ffffff");
  } else if (typeof exportBackground === "function" && panel?.stage) {
    const bg = exportBackground(panel.stage, typeof imageBackground === "function" ? imageBackground() : null);
    bgTransparent = bg.alpha === 0;
    bgHex = _povHex6(bg.fill, "#ffffff");
  }

  const stem = _povSafeStem(options.stem ?? structure?.formula ?? structure?.id ?? "structure");
  const camera = _povCamera(scene, view, viewportWidth, viewportHeight, renderWidth, renderHeight);
  const styles = _povCollectStyles(scene, symbols);
  const presentElements = styles.elements.map((e) => e.symbol);
  const bonds = _povCollectBonds(scene, prefs, symbols, presentElements);
  const planes = _povCollectPlanes(scene, prefs);
  const cellEdges = _povCollectCellEdges(scene);
  const shownCell = _povShownCell(scene);
  const drawAtoms = (scene.style ?? prefs?.style) !== "wireframe";
  const cellColour = _povHex6(scene.appearance?.cellColour ?? prefs?.appearance?.cellColour, "#555555");

  const skipped = [];
  if (scene.hbonds?.length) skipped.push(`Hydrogen bonds (${scene.hbonds.length}) are not auto-exported; add a dashed BondStyle rule in render.py if desired.`);
  if (scene.arrows?.length) skipped.push(`Force/displacement arrows (${scene.arrows.length}) are not auto-exported; they can be added as CylinderPrimitive/extra_primitives in render.py.`);
  if (scene.rings?.length) skipped.push(`Ring highlights (${scene.rings.length}) are not auto-exported.`);
  if (scene.orbitals?.surfaces?.length) skipped.push("Orbital isosurfaces are not auto-exported (see atomic-povray's TriangleMeshPrimitive / plugins/vasp_isosurfaces.py).");

  const config = {
    stem,
    atomCount: (scene.atoms ?? []).length,
    camera,
    styles,
    bonds,
    planes,
    cellEdges,
    background: { hex: bgHex, transparent: bgTransparent },
    drawAtoms,
    cellColour,
    skipped,
  };

  const files = {
    "structure.extxyz": _povExtxyz(scene.atoms ?? [], symbols, shownCell),
    "render.py": _povRenderScript(config),
    "README.md": _povReadme(config),
  };

  return {
    filename: `${stem}-povray.zip`,
    files,
    metadata: config,
  };
}

function buildPovrayBundle(panel, options = {}) {
  const bundle = povrayBundleFiles(panel, options);
  const bytes = createZipArchive(
    Object.entries(bundle.files).map(([name, data]) => ({ name, data })),
  );
  return { ...bundle, bytes };
}
