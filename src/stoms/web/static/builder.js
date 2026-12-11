"use strict";

// Pure interactive structure builder ("btoms") engine.
//
// Hard invariants:
// 1. Never mutates original structure objects or files; every operation
//    produces a new immutable snapshot on an explicit working copy.
// 2. Strips all DFT/MLIP evaluations (energies, forces, stresses, velocities,
//    charges, magmoms, info/arrays evaluations) when forking a working copy,
//    and all serializers output geometry-only files.

const BUILDER = (() => {
  // Periodic table symbols (Z = 1..118).
  const ELEMENT_SYMBOLS = [
    "",
    "H", "He", "Li", "Be", "B", "C", "N", "O", "F", "Ne",
    "Na", "Mg", "Al", "Si", "P", "S", "Cl", "Ar",
    "K", "Ca", "Sc", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu", "Zn",
    "Ga", "Ge", "As", "Se", "Br", "Kr",
    "Rb", "Sr", "Y", "Zr", "Nb", "Mo", "Tc", "Ru", "Rh", "Pd", "Ag", "Cd",
    "In", "Sn", "Sb", "Te", "I", "Xe",
    "Cs", "Ba", "La", "Ce", "Pr", "Nd", "Pm", "Sm", "Eu", "Gd", "Tb", "Dy",
    "Ho", "Er", "Tm", "Yb", "Lu", "Hf", "Ta", "W", "Re", "Os", "Ir", "Pt",
    "Au", "Hg", "Tl", "Pb", "Bi", "Po", "At", "Rn",
    "Fr", "Ra", "Ac", "Th", "Pa", "U", "Np", "Pu", "Am", "Cm", "Bk", "Cf",
    "Es", "Fm", "Md", "No", "Lr", "Rf", "Db", "Sg", "Bh", "Hs", "Mt", "Ds",
    "Rg", "Cn", "Nh", "Fl", "Mc", "Lv", "Ts", "Og",
  ];

  const ATOMIC_NUMBERS = Object.freeze(
    Object.fromEntries(ELEMENT_SYMBOLS.slice(1).map((sym, idx) => [sym, idx + 1])),
  );

  // Fallback covalent radii (Å, Cordero et al. 2008) used when no custom
  // covalentRadius callback is supplied to nearestNeighbourGuides.
  const DEFAULT_COVALENT_RADII = Object.freeze({
    H: 0.31, He: 0.28, Li: 1.28, Be: 0.96, B: 0.84, C: 0.76, N: 0.71, O: 0.66,
    F: 0.57, Ne: 0.58, Na: 1.66, Mg: 1.41, Al: 1.21, Si: 1.11, P: 1.07, S: 1.05,
    Cl: 1.02, Ar: 1.06, K: 2.03, Ca: 1.76, Sc: 1.70, Ti: 1.60, V: 1.53, Cr: 1.39,
    Mn: 1.39, Fe: 1.32, Co: 1.26, Ni: 1.24, Cu: 1.32, Zn: 1.22, Ga: 1.22, Ge: 1.20,
    As: 1.19, Se: 1.20, Br: 1.20, Kr: 1.16, Rb: 2.20, Sr: 1.95, Y: 1.90, Zr: 1.75,
    Nb: 1.64, Mo: 1.54, Ru: 1.46, Rh: 1.42, Pd: 1.39, Ag: 1.45, Cd: 1.44, In: 1.42,
    Sn: 1.39, Sb: 1.39, Te: 1.38, I: 1.39, Xe: 1.40, Cs: 2.44, Ba: 2.15, La: 2.07,
    Hf: 1.75, Ta: 1.70, W: 1.62, Re: 1.51, Os: 1.44, Ir: 1.41, Pt: 1.36, Au: 1.36,
    Hg: 1.32, Pb: 1.46, Bi: 1.48,
  });

  function defaultCovalentRadius(symbol) {
    const sym = normalizeSymbol(symbol);
    return (sym && DEFAULT_COVALENT_RADII[sym]) ?? 1.5;
  }

  function normalizeSymbol(input) {
    if (typeof input !== "string") return null;
    const trimmed = input.trim();
    if (!trimmed) return null;
    const canonical = trimmed[0].toUpperCase() + trimmed.slice(1).toLowerCase();
    return Object.hasOwn(ATOMIC_NUMBERS, canonical) ? canonical : null;
  }

  function atomicNumber(symbol) {
    const sym = normalizeSymbol(symbol);
    return sym ? ATOMIC_NUMBERS[sym] : 0;
  }

  // Hill-system chemical formula (C, then H if C present, else alphabetical).
  function computeFormula(symbols) {
    if (!symbols || !symbols.length) return "Empty";
    const counts = new Map();
    for (const sym of symbols) counts.set(sym, (counts.get(sym) ?? 0) + 1);
    const keys = [...counts.keys()];
    let order;
    if (counts.has("C")) {
      order = ["C"];
      if (counts.has("H")) order.push("H");
      order.push(...keys.filter((k) => k !== "C" && k !== "H").sort());
    } else {
      order = keys.sort();
    }
    return order.map((sym) => {
      const n = counts.get(sym);
      return n === 1 ? sym : `${sym}${n}`;
    }).join("");
  }

  // ---- 3D vector & cell helpers ----

  const add3 = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  const sub3 = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const mul3 = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
  const dot3 = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross3 = (a, b) => [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
  const norm3 = (a) => Math.hypot(a[0], a[1], a[2]);

  function normalize3(a) {
    const n = norm3(a);
    return n > 1e-12 ? [a[0] / n, a[1] / n, a[2] / n] : null;
  }

  function cellVolume(cell) {
    if (!Array.isArray(cell) || cell.length !== 3) return 0;
    return Math.abs(dot3(cell[0], cross3(cell[1], cell[2])));
  }

  function hasCell(cell) {
    return cellVolume(cell) > 1e-9;
  }

  function hasNonZeroCell(cell) {
    return Array.isArray(cell) && cell.length === 3 && cell.some((row) => norm3(row) > 1e-9);
  }

  function reciprocal3(cell) {
    if (!Array.isArray(cell) || cell.length !== 3) return null;
    const [A, B, C] = cell;
    const bc = cross3(B, C);
    const vol = dot3(A, bc);
    if (Math.abs(vol) < 1e-12) return null;
    return [mul3(bc, 1 / vol), mul3(cross3(C, A), 1 / vol), mul3(cross3(A, B), 1 / vol)];
  }

  function fractionalToCartesian(cell, frac) {
    if (!Array.isArray(cell) || cell.length !== 3) {
      throw new Error("Cell is required for fractional coordinates");
    }
    const [fa, fb, fc] = frac;
    const [A, B, C] = cell;
    return [
      fa * A[0] + fb * B[0] + fc * C[0],
      fa * A[1] + fb * B[1] + fc * C[1],
      fa * A[2] + fb * B[2] + fc * C[2],
    ];
  }

  function cartesianToFractional(cell, cart) {
    const recip = reciprocal3(cell);
    if (!recip) throw new Error("Non-degenerate 3D cell is required for fractional coordinates");
    return [dot3(recip[0], cart), dot3(recip[1], cart), dot3(recip[2], cart)];
  }

  function resolveVector(vec, cell, fractional) {
    if (!Array.isArray(vec) || vec.length !== 3 || vec.some((v) => !Number.isFinite(Number(v)))) {
      throw new Error("Expected a 3-component finite vector");
    }
    const clean = [Number(vec[0]), Number(vec[1]), Number(vec[2])];
    return fractional ? fractionalToCartesian(cell, clean) : clean;
  }

  function validUniqueIndices(indices, length) {
    const out = [];
    const seen = new Set();
    for (const raw of indices ?? []) {
      const idx = Number(raw);
      if (Number.isInteger(idx) && idx >= 0 && idx < length && !seen.has(idx)) {
        seen.add(idx);
        out.push(idx);
      }
    }
    return out.sort((a, b) => a - b);
  }

  // ---- Geometry snapshot cloning & evaluation stripping ----

  function makeCleanSnapshot(source, overrides = {}) {
    const rawSymbols = overrides.symbols ?? source.symbols ?? [];
    const symbols = rawSymbols.map((s) => {
      const norm = normalizeSymbol(s);
      return norm ?? String(s);
    });
    const numbers = overrides.numbers
      ? overrides.numbers.map((n) => Number(n))
      : symbols.map((s, i) => atomicNumber(s) || Number(source.numbers?.[i] ?? 0));
    const positions = (overrides.positions ?? source.positions ?? []).map((p) => [
      Number(p[0]),
      Number(p[1]),
      Number(p[2]),
    ]);
    const rawCell = overrides.cell ?? source.cell;
    const cell = Array.isArray(rawCell) && rawCell.length === 3
      ? rawCell.map((row) => [Number(row[0]), Number(row[1]), Number(row[2])])
      : [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
    const rawPbc = overrides.pbc ?? source.pbc;
    const pbc = Array.isArray(rawPbc) && rawPbc.length === 3
      ? [Boolean(rawPbc[0]), Boolean(rawPbc[1]), Boolean(rawPbc[2])]
      : [false, false, false];
    const originalId = overrides.originalId ?? source.originalId ?? source.id ?? null;
    const originalName = overrides.originalName ?? source.originalName
      ?? source.file ?? source.formula ?? source.id ?? "structure";

    // Strictly geometry + clean non-evaluation metadata only.
    // All evaluation fields (evaluations, forces, energy, stress, velocities,
    // charges, magmoms, info, arrays, metadata) are intentionally stripped.
    return {
      id: originalId ? `${originalId}:edit` : "edit",
      originalId,
      originalName,
      formula: computeFormula(symbols),
      source: `Edited copy of ${originalName}`,
      file: null,
      tags: [],
      symbols,
      numbers,
      positions,
      cell,
      pbc,
      mass: null,
      evaluations: [],
      arrays: {},
      info: {},
      metadata: {},
      linked_pages: [],
      has_modes: false,
      has_phonons: false,
      has_orbitals: false,
      symmetry_available: false,
    };
  }

  function forkForEdit(structure, { name = null } = {}) {
    if (!structure || !Array.isArray(structure.positions) || !Array.isArray(structure.symbols)) {
      throw new Error("Cannot fork structure: missing symbols or positions");
    }
    const originalName = name || structure.file || structure.formula || structure.id || "structure";
    const present = makeCleanSnapshot(structure, {
      originalId: structure.id ?? null,
      originalName,
    });
    return {
      originalId: present.originalId,
      originalName,
      past: [],
      present,
      future: [],
      dirty: false,
      lastAction: null,
    };
  }

  function commit(session, nextSnapshot, actionLabel) {
    return {
      ...session,
      past: [...session.past, session.present],
      present: nextSnapshot,
      future: [],
      dirty: true,
      lastAction: actionLabel,
    };
  }

  // ---- Editing operations ----

  function deleteAtoms(session, indices) {
    const n = session.present.positions.length;
    const targets = validUniqueIndices(indices, n);
    if (!targets.length) return session;
    const drop = new Set(targets);
    const symbols = [];
    const numbers = [];
    const positions = [];
    for (let i = 0; i < n; i++) {
      if (drop.has(i)) continue;
      symbols.push(session.present.symbols[i]);
      numbers.push(session.present.numbers[i]);
      positions.push([...session.present.positions[i]]);
    }
    const next = makeCleanSnapshot(session.present, { symbols, numbers, positions });
    return commit(session, next, `Delete ${targets.length} atom${targets.length === 1 ? "" : "s"}`);
  }

  function moveAtomsPreview(snapshot, indices, delta, { fractional = false } = {}) {
    const n = snapshot.positions.length;
    const targets = validUniqueIndices(indices, n);
    if (!targets.length) return snapshot;
    const dCart = resolveVector(delta, snapshot.cell, fractional);
    if (Math.hypot(dCart[0], dCart[1], dCart[2]) === 0) return snapshot;
    const targetSet = new Set(targets);
    const positions = snapshot.positions.map((p, i) => (
      targetSet.has(i) ? add3(p, dCart) : [...p]
    ));
    return makeCleanSnapshot(snapshot, { positions });
  }

  function moveAtoms(session, indices, delta, { fractional = false } = {}) {
    const n = session.present.positions.length;
    const targets = validUniqueIndices(indices, n);
    if (!targets.length) return session;
    const dCart = resolveVector(delta, session.present.cell, fractional);
    if (Math.hypot(dCart[0], dCart[1], dCart[2]) === 0) return session;
    const next = moveAtomsPreview(session.present, targets, dCart, { fractional: false });
    return commit(session, next, `Move ${targets.length} atom${targets.length === 1 ? "" : "s"}`);
  }

  function changeSpecies(session, indices, newSymbol) {
    const sym = normalizeSymbol(newSymbol);
    if (!sym) throw new Error(`Unknown element symbol: "${newSymbol}"`);
    const n = session.present.positions.length;
    const targets = validUniqueIndices(indices, n);
    if (!targets.length) return session;
    const z = ATOMIC_NUMBERS[sym];
    const symbols = [...session.present.symbols];
    const numbers = [...session.present.numbers];
    let changed = 0;
    for (const i of targets) {
      if (symbols[i] !== sym) {
        symbols[i] = sym;
        numbers[i] = z;
        changed += 1;
      }
    }
    if (!changed) return session;
    const next = makeCleanSnapshot(session.present, { symbols, numbers });
    return commit(session, next, `Change ${changed} atom${changed === 1 ? "" : "s"} to ${sym}`);
  }

  function addAtom(session, symbol, position, { fractional = false, relativeTo = null } = {}) {
    const sym = normalizeSymbol(symbol);
    if (!sym) throw new Error(`Unknown element symbol: "${symbol}"`);
    let pos = resolveVector(position, session.present.cell, fractional);
    if (relativeTo !== null && relativeTo !== undefined) {
      const idx = Number(relativeTo);
      if (!Number.isInteger(idx) || idx < 0 || idx >= session.present.positions.length) {
        throw new Error(`Invalid reference atom index: ${relativeTo}`);
      }
      pos = add3(session.present.positions[idx], pos);
    }
    const symbols = [...session.present.symbols, sym];
    const numbers = [...session.present.numbers, ATOMIC_NUMBERS[sym]];
    const positions = [...session.present.positions.map((p) => [...p]), pos];
    const next = makeCleanSnapshot(session.present, { symbols, numbers, positions });
    return commit(session, next, `Add ${sym} atom`);
  }

  function duplicateAtoms(session, indices, offset = [1.5, 0, 0], { fractional = false } = {}) {
    const n = session.present.positions.length;
    const targets = validUniqueIndices(indices, n);
    if (!targets.length) return session;
    const dCart = resolveVector(offset, session.present.cell, fractional);
    const symbols = [...session.present.symbols];
    const numbers = [...session.present.numbers];
    const positions = session.present.positions.map((p) => [...p]);
    for (const i of targets) {
      symbols.push(session.present.symbols[i]);
      numbers.push(session.present.numbers[i]);
      positions.push(add3(session.present.positions[i], dCart));
    }
    const next = makeCleanSnapshot(session.present, { symbols, numbers, positions });
    return commit(session, next, `Duplicate ${targets.length} atom${targets.length === 1 ? "" : "s"}`);
  }

  function canUndo(session) {
    return Boolean(session && session.past.length > 0);
  }

  function canRedo(session) {
    return Boolean(session && session.future.length > 0);
  }

  function undo(session) {
    if (!canUndo(session)) return session;
    const previous = session.past[session.past.length - 1];
    const nextPast = session.past.slice(0, -1);
    return {
      ...session,
      past: nextPast,
      present: previous,
      future: [session.present, ...session.future],
      dirty: nextPast.length > 0,
      lastAction: "Undo",
    };
  }

  function redo(session) {
    if (!canRedo(session)) return session;
    const next = session.future[0];
    return {
      ...session,
      past: [...session.past, session.present],
      present: next,
      future: session.future.slice(1),
      dirty: true,
      lastAction: "Redo",
    };
  }

  // ---- Pure 3D projection helpers ----

  function axisUnitVector(axisLock, cell) {
    if (axisLock === "x") return [1, 0, 0];
    if (axisLock === "y") return [0, 1, 0];
    if (axisLock === "z") return [0, 0, 1];
    if (axisLock === "a" && cell?.[0]) return normalize3(cell[0]);
    if (axisLock === "b" && cell?.[1]) return normalize3(cell[1]);
    if (axisLock === "c" && cell?.[2]) return normalize3(cell[2]);
    return null;
  }

  // Whether the locked axis is pointing nearly straight at/away from the camera.
  function isAxisEndOn(axisLock, camera, cell = null) {
    if (!axisLock || axisLock === "none" || !camera?.R) return false;
    const axisDir = axisUnitVector(axisLock, cell);
    if (!axisDir) return false;
    const sx = dot3(camera.R[0], axisDir);
    const sy = -dot3(camera.R[1], axisDir);
    return Math.hypot(sx, sy) < 0.15;
  }

  // Map a 2D screen pixel delta (dx, dy) to a 3D world displacement (Å),
  // optionally constrained to a Cartesian (x/y/z) or lattice (a/b/c) axis.
  // camera: { R: 3x3 rotation rows [right, up, towardsViewer], scale: px/Å }
  function screenDeltaToWorld(dx, dy, camera, { axisLock = "none", cell = null } = {}) {
    if (!camera || !camera.R || !(camera.scale > 0)) return [0, 0, 0];
    const { R, scale } = camera;
    if (!axisLock || axisLock === "none") {
      return add3(mul3(R[0], dx / scale), mul3(R[1], -dy / scale));
    }
    const axisDir = axisUnitVector(axisLock, cell);
    if (!axisDir) return [0, 0, 0];
    // Screen projection of 1 Å along axisDir (screen y points down).
    const sxAxis = dot3(R[0], axisDir);
    const syAxis = -dot3(R[1], axisDir);
    const len = Math.hypot(sxAxis, syAxis);
    // When looking nearly straight down the locked axis (e.g. Lock Z in top-down
    // view), map vertical mouse drag (-dy) smoothly along the axis so the user
    // can still move atoms along depth instead of getting stuck at [0, 0, 0].
    if (len < 0.15) {
      const sign = dot3(R[2], axisDir) >= 0 ? 1 : -1;
      return mul3(axisDir, (-dy / scale) * sign);
    }
    // Clamp foreshortening at shallow viewing angles so drag stays controllable.
    const ux = sxAxis / len;
    const uy = syAxis / len;
    const projectedPx = dx * ux + dy * uy;
    const effLen = Math.max(len, 0.35);
    const t = projectedPx / (scale * effLen);
    return mul3(axisDir, t);
  }

  // Intersect an orthographic camera ray at screen pixel (screenX, screenY)
  // with a 3D reference plane { point, normal }.
  // camera: { R, scale, pan: [px, py], centre: [cx, cy, cz], width, height }
  function rayPlaneIntersect(screenX, screenY, camera, plane) {
    const { R, scale, pan = [0, 0], centre = [0, 0, 0], width, height } = camera;
    const u = (screenX - width / 2 - pan[0]) / scale;
    const v = (height / 2 + pan[1] - screenY) / scale;
    const rayOrigin = add3(centre, add3(mul3(R[0], u), mul3(R[1], v)));
    const rayDir = R[2];
    const point = plane?.point ?? centre;
    const normal = normalize3(plane?.normal ?? R[2]) ?? R[2];
    const denom = dot3(rayDir, normal);
    if (Math.abs(denom) < 1e-6) {
      // Plane is edge-on to camera; fall back to screen-parallel plane through point.
      const tFallback = dot3(sub3(point, rayOrigin), rayDir);
      return add3(rayOrigin, mul3(rayDir, tFallback));
    }
    const t = dot3(sub3(point, rayOrigin), normal) / denom;
    return add3(rayOrigin, mul3(rayDir, t));
  }

  // Choose the reference depth plane for click-to-place:
  // "selected" (centroid of selected atoms, else centre), "slice" (active slice plane),
  // or "centre" (centroid of all atoms in structure).
  function referenceDepthPlane(structure, { mode = "auto", selectedIndices = [], slicePlane = null, camera = null } = {}) {
    const positions = structure?.positions ?? [];
    const defaultNormal = camera?.R?.[2] ? [...camera.R[2]] : [0, 0, 1];
    const centroidOf = (indices) => {
      if (!indices.length) return [0, 0, 0];
      const sum = [0, 0, 0];
      for (const i of indices) {
        const p = positions[i];
        if (!p) continue;
        sum[0] += p[0]; sum[1] += p[1]; sum[2] += p[2];
      }
      return mul3(sum, 1 / indices.length);
    };
    const validSel = validUniqueIndices(selectedIndices, positions.length);
    if (mode === "slice" && slicePlane?.point && slicePlane?.normal) {
      return { point: [...slicePlane.point], normal: [...slicePlane.normal] };
    }
    if ((mode === "selected" || mode === "auto") && validSel.length > 0) {
      return { point: centroidOf(validSel), normal: defaultNormal };
    }
    if (mode === "auto" && slicePlane?.point && slicePlane?.normal) {
      return { point: [...slicePlane.point], normal: [...slicePlane.normal] };
    }
    const allIdx = positions.map((_, i) => i);
    return { point: centroidOf(allIdx), normal: defaultNormal };
  }

  // ---- Neighbour-distance & steric-clash guides ----

  function isOrthogonalCell(cell) {
    return (
      Math.abs(dot3(cell[0], cell[1])) < 1e-9
      && Math.abs(dot3(cell[0], cell[2])) < 1e-9
      && Math.abs(dot3(cell[1], cell[2])) < 1e-9
    );
  }

  function micVector(cell, pbc, recip, orthogonal, rawVec) {
    if (!recip || !(pbc[0] || pbc[1] || pbc[2])) return rawVec;
    const baseFrac = [
      dot3(recip[0], rawVec),
      dot3(recip[1], rawVec),
      dot3(recip[2], rawVec),
    ];
    if (pbc[0]) baseFrac[0] -= Math.round(baseFrac[0]);
    if (pbc[1]) baseFrac[1] -= Math.round(baseFrac[1]);
    if (pbc[2]) baseFrac[2] -= Math.round(baseFrac[2]);
    let bestVec = fractionalToCartesian(cell, baseFrac);
    if (orthogonal) return bestVec;
    // Non-orthogonal cell: check adjacent periodic shifts around rounded fractional image.
    let bestD2 = dot3(bestVec, bestVec);
    const daRange = pbc[0] ? [-1, 0, 1] : [0];
    const dbRange = pbc[1] ? [-1, 0, 1] : [0];
    const dcRange = pbc[2] ? [-1, 0, 1] : [0];
    for (const da of daRange) {
      for (const db of dbRange) {
        for (const dc of dcRange) {
          if (da === 0 && db === 0 && dc === 0) continue;
          const cand = fractionalToCartesian(cell, [
            baseFrac[0] + da,
            baseFrac[1] + db,
            baseFrac[2] + dc,
          ]);
          const d2 = dot3(cand, cand);
          if (d2 < bestD2) {
            bestD2 = d2;
            bestVec = cand;
          }
        }
      }
    }
    return bestVec;
  }

  function nearestNeighbourGuides(
    structure,
    probePos,
    probeSymbol,
    { excludeIndices = [], maxCount = 3, maxDist = 4.5, covalentRadius = null } = {},
  ) {
    if (
      !structure
      || !Array.isArray(structure.positions)
      || !Array.isArray(probePos)
      || probePos.length !== 3
      || !(maxCount > 0)
      || !(maxDist > 0)
    ) {
      return [];
    }
    const positions = structure.positions;
    const symbols = structure.symbols ?? [];
    const excluded = new Set((excludeIndices ?? []).map((i) => Number(i)));
    const rCov = typeof covalentRadius === "function" ? covalentRadius : defaultCovalentRadius;
    const probeR = Number(rCov(probeSymbol)) || 1.5;

    const cell = structure.cell;
    const pbc = Array.isArray(structure.pbc) && structure.pbc.length === 3
      ? [Boolean(structure.pbc[0]), Boolean(structure.pbc[1]), Boolean(structure.pbc[2])]
      : [false, false, false];
    const useMic = hasCell(cell) && (pbc[0] || pbc[1] || pbc[2]);
    const recip = useMic ? reciprocal3(cell) : null;
    const orthogonal = useMic && recip ? isOrthogonalCell(cell) : true;

    const guides = [];
    for (let i = 0; i < positions.length; i++) {
      if (excluded.has(i)) continue;
      const p = positions[i];
      if (!Array.isArray(p) || p.length !== 3) continue;
      const raw = sub3(p, probePos);
      const vec = useMic ? micVector(cell, pbc, recip, orthogonal, raw) : raw;
      const distance = norm3(vec);
      if (distance > maxDist) continue;
      const symbol = symbols[i] ?? "X";
      const nbR = Number(rCov(symbol)) || 1.5;
      const covSum = probeR + nbR;
      const status = distance < 0.7 * covSum
        ? "clash"
        : distance <= 1.25 * covSum
          ? "bonded"
          : "near";
      guides.push({
        index: i,
        symbol,
        targetPos: add3(probePos, vec),
        distance,
        covSum,
        status,
      });
    }
    guides.sort((a, b) => (a.distance - b.distance) || (a.index - b.index));
    return guides.slice(0, maxCount);
  }

  function selectionNeighbourGuides(
    structure,
    indices,
    { maxCount = 3, maxDist = 4.5, covalentRadius = null } = {},
  ) {
    const positions = structure?.positions ?? [];
    const symbols = structure?.symbols ?? [];
    const valid = validUniqueIndices(indices, positions.length);
    if (!valid.length) return { guides: [], hasClash: false, centroid: [0, 0, 0] };
    const sum = [0, 0, 0];
    const all = [];
    let hasClash = false;
    for (const idx of valid) {
      const p = positions[idx];
      sum[0] += p[0]; sum[1] += p[1]; sum[2] += p[2];
      const local = nearestNeighbourGuides(structure, p, symbols[idx], {
        excludeIndices: valid,
        maxCount,
        maxDist,
        covalentRadius,
      });
      for (const g of local) {
        if (g.status === "clash") hasClash = true;
        all.push({ ...g, fromIndex: idx, fromPos: [...p] });
      }
    }
    all.sort((a, b) => {
      const ca = a.status === "clash" ? 0 : 1;
      const cb = b.status === "clash" ? 0 : 1;
      if (ca !== cb) return ca - cb;
      return (a.distance - b.distance) || (a.fromIndex - b.fromIndex) || (a.index - b.index);
    });
    return {
      guides: all.slice(0, maxCount),
      hasClash,
      centroid: mul3(sum, 1 / valid.length),
    };
  }

  function formatGhostHud(symbol, position) {
    const [x, y, z] = position;
    return `${symbol}  (${x.toFixed(2)}, ${y.toFixed(2)}, ${z.toFixed(2)}) Å`;
  }

  function formatDragHud(delta) {
    const [dx, dy, dz] = delta;
    const dr = Math.hypot(dx, dy, dz);
    return `Δr = ${dr.toFixed(2)} Å  (${dx.toFixed(2)}, ${dy.toFixed(2)}, ${dz.toFixed(2)})`;
  }

  // ---- Pure geometry-only serialization ----

  function fmtCoord(v) {
    const clean = Math.abs(v) < 1e-12 ? 0 : v;
    return clean.toFixed(8);
  }

  function serializeExtxyz(structure) {
    const symbols = structure.symbols ?? [];
    const positions = structure.positions ?? [];
    const cell = structure.cell;
    const pbc = structure.pbc ?? [false, false, false];
    const parts = [];
    if (hasNonZeroCell(cell)) {
      const flat = [...cell[0], ...cell[1], ...cell[2]].map((v) => fmtCoord(v)).join(" ");
      parts.push(`Lattice="${flat}"`);
    }
    parts.push("Properties=species:S:1:pos:R:3");
    parts.push(`pbc="${pbc.map((b) => (b ? "T" : "F")).join(" ")}"`);
    const lines = [String(positions.length), parts.join(" ")];
    for (let i = 0; i < positions.length; i++) {
      const [x, y, z] = positions[i];
      lines.push(`${symbols[i]} ${fmtCoord(x)} ${fmtCoord(y)} ${fmtCoord(z)}`);
    }
    return `${lines.join("\n")}\n`;
  }

  function serializePoscar(structure, { title = null } = {}) {
    const cell = structure.cell;
    if (!hasCell(cell)) {
      throw new Error("POSCAR export requires a non-zero 3D unit cell (use extxyz for non-periodic molecules)");
    }
    const symbols = structure.symbols ?? [];
    const positions = structure.positions ?? [];
    const speciesOrder = [];
    const grouped = new Map();
    for (let i = 0; i < symbols.length; i++) {
      const sym = symbols[i];
      if (!grouped.has(sym)) {
        speciesOrder.push(sym);
        grouped.set(sym, []);
      }
      grouped.get(sym).push(positions[i]);
    }
    const header = (title || structure.formula || "STOMS edited structure").replace(/[\r\n]+/g, " ");
    const lines = [
      header,
      "1.00000000",
      ...cell.map((row) => `  ${fmtCoord(row[0])} ${fmtCoord(row[1])} ${fmtCoord(row[2])}`),
      speciesOrder.join(" "),
      speciesOrder.map((sym) => grouped.get(sym).length).join(" "),
      "Cartesian",
    ];
    for (const sym of speciesOrder) {
      for (const [x, y, z] of grouped.get(sym)) {
        lines.push(`  ${fmtCoord(x)} ${fmtCoord(y)} ${fmtCoord(z)}`);
      }
    }
    return `${lines.join("\n")}\n`;
  }

  function serializeCif(structure, { name = null } = {}) {
    const cell = structure.cell;
    if (!hasCell(cell)) {
      throw new Error("CIF export requires a non-zero 3D unit cell (use extxyz for non-periodic molecules)");
    }
    const [A, B, C] = cell;
    const a = norm3(A), b = norm3(B), c = norm3(C);
    const angleDeg = (u, v, nu, nv) => {
      const cos = Math.max(-1, Math.min(1, dot3(u, v) / (nu * nv)));
      return (Math.acos(cos) * 180) / Math.PI;
    };
    const alpha = angleDeg(B, C, b, c);
    const beta = angleDeg(A, C, a, c);
    const gamma = angleDeg(A, B, a, b);
    const safeBlock = (name || structure.formula || "stoms_edit").replace(/[^A-Za-z0-9_]+/g, "_");
    const lines = [
      `data_${safeBlock}`,
      "_symmetry_space_group_name_H-M   'P 1'",
      `_cell_length_a   ${a.toFixed(6)}`,
      `_cell_length_b   ${b.toFixed(6)}`,
      `_cell_length_c   ${c.toFixed(6)}`,
      `_cell_angle_alpha   ${alpha.toFixed(4)}`,
      `_cell_angle_beta   ${beta.toFixed(4)}`,
      `_cell_angle_gamma   ${gamma.toFixed(4)}`,
      "loop_",
      "  _atom_site_label",
      "  _atom_site_type_symbol",
      "  _atom_site_fract_x",
      "  _atom_site_fract_y",
      "  _atom_site_fract_z",
    ];
    const counts = new Map();
    const symbols = structure.symbols ?? [];
    const positions = structure.positions ?? [];
    for (let i = 0; i < positions.length; i++) {
      const sym = symbols[i];
      const count = (counts.get(sym) ?? 0) + 1;
      counts.set(sym, count);
      const [fx, fy, fz] = cartesianToFractional(cell, positions[i]);
      lines.push(`  ${sym}${count} ${sym} ${fx.toFixed(6)} ${fy.toFixed(6)} ${fz.toFixed(6)}`);
    }
    return `${lines.join("\n")}\n`;
  }

  function cleanStem(rawName, fallback = "structure") {
    const leaf = String(rawName || fallback).split(/[\\/]/).pop() || fallback;
    const noCopy = leaf.replace(/\s*\(\d+\)\s*$/, "");
    const noExt = noCopy.replace(/\.[^.]+$/, "");
    const safe = noExt
      .replace(/[^A-Za-z0-9._+-]+/g, "_")
      .replace(/^[._]+|[._]+$/g, "")
      .replace(/_edited$/i, "")
      .slice(0, 80);
    return safe || fallback;
  }

  function exportGeometry(structure, format = "extxyz", { stem = null } = {}) {
    const base = cleanStem(stem || structure.formula || "structure");
    const fmt = String(format || "extxyz").toLowerCase();
    if (fmt === "extxyz") {
      return { content: serializeExtxyz(structure), filename: `${base}_edited.extxyz`, mime: "text/plain" };
    }
    if (fmt === "vasp" || fmt === "poscar") {
      return { content: serializePoscar(structure, { title: base }), filename: `${base}_edited.vasp`, mime: "text/plain" };
    }
    if (fmt === "cif") {
      return { content: serializeCif(structure, { name: base }), filename: `${base}_edited.cif`, mime: "chemical/x-cif" };
    }
    throw new Error(`Unsupported export format: ${format}`);
  }

  return {
    ELEMENT_SYMBOLS,
    ATOMIC_NUMBERS,
    normalizeSymbol,
    atomicNumber,
    computeFormula,
    hasCell,
    fractionalToCartesian,
    cartesianToFractional,
    forkForEdit,
    deleteAtoms,
    moveAtoms,
    moveAtomsPreview,
    changeSpecies,
    addAtom,
    duplicateAtoms,
    canUndo,
    canRedo,
    undo,
    redo,
    axisUnitVector,
    isAxisEndOn,
    screenDeltaToWorld,
    rayPlaneIntersect,
    referenceDepthPlane,
    nearestNeighbourGuides,
    selectionNeighbourGuides,
    formatGhostHud,
    formatDragHud,
    serializeExtxyz,
    serializePoscar,
    serializeCif,
    cleanStem,
    exportGeometry,
  };
})();

if (typeof module === "object" && module.exports) {
  module.exports = BUILDER;
}
