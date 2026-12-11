"use strict";

// Pure structural difference engine for side-by-side comparison.
// Supports index-based matching and nearest-neighbour spatial matching with
// minimum-image convention (MIC) for periodic cells.

const COMPARE_DIFF = (() => {
  const DEFAULT_COMPARE_DIFF = {
    mode: "auto",
    cutoff: 2.0,
    threshold: 0.05,
    dimUnchanged: true,
    dimOpacity: 0.22,
    showArrows: false,
  };

  // High-contrast accent colours distinct from the displacement heatmap ramp.
  const DIFF_COLOURS = {
    added: "#16a34a",
    removed: "#dc2626",
    substituted: "#9333ea",
  };

  const sub3 = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const add3 = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  const mul3 = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
  const dot3 = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross3 = (a, b) => [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
  const norm3 = (a) => Math.hypot(a[0], a[1], a[2]);
  const cellVolume = (cell) => (cell ? Math.abs(dot3(cell[0], cross3(cell[1], cell[2]))) : 0);

  function reciprocal3(cell) {
    const [A, B, C] = cell;
    const bc = cross3(B, C);
    const vol = dot3(A, bc);
    if (Math.abs(vol) < 1e-12) return null;
    return [mul3(bc, 1 / vol), mul3(cross3(C, A), 1 / vol), mul3(cross3(A, B), 1 / vol)];
  }

  function fractional3(recip, p) {
    return [dot3(recip[0], p), dot3(recip[1], p), dot3(recip[2], p)];
  }

  function isCellOrthogonal(cell, periodic) {
    const pairs = [[0, 1], [0, 2], [1, 2]];
    for (const [i, j] of pairs) {
      if (!periodic[i] || !periodic[j]) continue;
      if (Math.abs(dot3(cell[i], cell[j])) > 1e-6) return false;
    }
    return true;
  }

  function prepareCellContext(left, right) {
    const periodic = [0, 1, 2].map((k) => Boolean(left.pbc?.[k] && right.pbc?.[k]));
    const hasPeriodic = periodic.some(Boolean);
    const usable = hasPeriodic && cellVolume(left.cell) > 1e-9 && cellVolume(right.cell) > 1e-9;
    const cellsDiffer = usable && right.cell.some((row, k) => periodic[k]
      && row.some((v, j) => Math.abs(v - left.cell[k][j]) > 1e-6));
    const recipRight = usable ? reciprocal3(right.cell) : null;
    const recipLeft = cellsDiffer ? reciprocal3(left.cell) : null;
    const orthogonal = usable ? isCellOrthogonal(right.cell, periodic) : true;
    const ranges = periodic.map((isP) => (isP ? [-1, 0, 1] : [0]));
    return { periodic, usable: Boolean(usable && recipRight), cellsDiffer, recipRight, recipLeft, orthogonal, ranges };
  }

  // Minimum-image displacement vector pointing from left position -> right position.
  function micDelta(pLeft, pRight, left, right, ctx) {
    let q = pLeft;
    if (!ctx.usable) {
      const d = sub3(pRight, q);
      return { vector: d, distance: norm3(d) };
    }
    if (ctx.cellsDiffer && ctx.recipLeft) {
      const g = fractional3(ctx.recipLeft, q);
      for (let k = 0; k < 3; k++) {
        if (ctx.periodic[k]) q = add3(q, mul3(sub3(right.cell[k], left.cell[k]), g[k]));
      }
    }
    let d = sub3(pRight, q);
    const f = fractional3(ctx.recipRight, d);
    for (let k = 0; k < 3; k++) {
      if (ctx.periodic[k]) {
        const shift = Math.round(f[k]);
        if (shift) d = sub3(d, mul3(right.cell[k], shift));
      }
    }
    if (ctx.orthogonal) {
      return { vector: d, distance: norm3(d) };
    }
    // For non-orthogonal cells, check the 27 neighbouring images to guarantee
    // the true Euclidean minimum-image vector.
    let bestD = d;
    let bestDist2 = dot3(d, d);
    const [A, B, C] = right.cell;
    for (const i of ctx.ranges[0]) {
      const dA = i ? sub3(d, mul3(A, i)) : d;
      for (const j of ctx.ranges[1]) {
        const dAB = j ? sub3(dA, mul3(B, j)) : dA;
        for (const k of ctx.ranges[2]) {
          if (i === 0 && j === 0 && k === 0) continue;
          const cand = k ? sub3(dAB, mul3(C, k)) : dAB;
          const dist2 = dot3(cand, cand);
          if (dist2 < bestDist2) {
            bestDist2 = dist2;
            bestD = cand;
          }
        }
      }
    }
    return { vector: bestD, distance: Math.sqrt(bestDist2) };
  }

  function micDisplacement(pLeft, pRight, left, right) {
    return micDelta(pLeft, pRight, left, right, prepareCellContext(left, right));
  }

  function normalizeOptions(options = {}) {
    const mode = ["auto", "index", "nearest"].includes(options.mode) ? options.mode : DEFAULT_COMPARE_DIFF.mode;
    const cutoff = Number.isFinite(options.cutoff) && options.cutoff > 0 ? options.cutoff : DEFAULT_COMPARE_DIFF.cutoff;
    const threshold = Number.isFinite(options.threshold) && options.threshold >= 0 ? options.threshold : DEFAULT_COMPARE_DIFF.threshold;
    return { mode, cutoff, threshold };
  }

  function classifyPair(symLeft, symRight, distance, threshold) {
    if (symLeft !== symRight) return "substituted";
    return distance >= threshold ? "moved" : "unchanged";
  }

  function compareStructures(left, right, options = {}) {
    const { mode, cutoff, threshold } = normalizeOptions(options);
    const leftSymbols = left?.symbols ?? [];
    const rightSymbols = right?.symbols ?? [];
    const leftPositions = left?.positions ?? [];
    const rightPositions = right?.positions ?? [];
    const nLeft = leftSymbols.length;
    const nRight = rightSymbols.length;

    const sameOrder = nLeft === nRight && leftSymbols.every((s, i) => s === rightSymbols[i]);
    const effectiveMode = mode === "auto" ? (sameOrder ? "index" : "nearest") : mode;
    const ctx = prepareCellContext(left, right);

    const pairs = [];
    const leftMatch = new Array(nLeft).fill(null);
    const rightMatch = new Array(nRight).fill(null);

    if (effectiveMode === "index") {
      const nCommon = Math.min(nLeft, nRight);
      for (let i = 0; i < nCommon; i++) {
        const { vector, distance } = micDelta(leftPositions[i], rightPositions[i], left, right, ctx);
        const status = classifyPair(leftSymbols[i], rightSymbols[i], distance, threshold);
        const pair = { leftIndex: i, rightIndex: i, status, vector, magnitude: distance };
        pairs.push(pair);
        leftMatch[i] = pair;
        rightMatch[i] = pair;
      }
    } else {
      // Nearest-neighbour greedy spatial matching within cutoff (using MIC).
      const candidates = [];
      for (let i = 0; i < nLeft; i++) {
        const pL = leftPositions[i];
        const symL = leftSymbols[i];
        for (let j = 0; j < nRight; j++) {
          const { vector, distance } = micDelta(pL, rightPositions[j], left, right, ctx);
          if (distance <= cutoff) {
            candidates.push({
              leftIndex: i,
              rightIndex: j,
              vector,
              distance,
              sameSpecies: symL === rightSymbols[j],
            });
          }
        }
      }
      // Sort by ascending distance; break near-ties by preferring same-species matches,
      // then deterministic index order.
      candidates.sort((a, b) => {
        if (Math.abs(a.distance - b.distance) > 1e-6) return a.distance - b.distance;
        if (a.sameSpecies !== b.sameSpecies) return a.sameSpecies ? -1 : 1;
        if (a.leftIndex !== b.leftIndex) return a.leftIndex - b.leftIndex;
        return a.rightIndex - b.rightIndex;
      });
      const usedLeft = new Uint8Array(nLeft);
      const usedRight = new Uint8Array(nRight);
      for (const c of candidates) {
        if (usedLeft[c.leftIndex] || usedRight[c.rightIndex]) continue;
        usedLeft[c.leftIndex] = 1;
        usedRight[c.rightIndex] = 1;
        const status = classifyPair(leftSymbols[c.leftIndex], rightSymbols[c.rightIndex], c.distance, threshold);
        const pair = {
          leftIndex: c.leftIndex,
          rightIndex: c.rightIndex,
          status,
          vector: c.vector,
          magnitude: c.distance,
        };
        pairs.push(pair);
        leftMatch[c.leftIndex] = pair;
        rightMatch[c.rightIndex] = pair;
      }
      pairs.sort((a, b) => a.leftIndex - b.leftIndex || a.rightIndex - b.rightIndex);
    }

    const leftAtoms = leftSymbols.map((symbol, i) => {
      const m = leftMatch[i];
      if (!m) {
        return { index: i, matchIndex: null, status: "removed", vector: [0, 0, 0], magnitude: 0, symbol, otherSymbol: null };
      }
      return {
        index: i,
        matchIndex: m.rightIndex,
        status: m.status,
        vector: m.vector,
        magnitude: m.magnitude,
        symbol,
        otherSymbol: rightSymbols[m.rightIndex],
      };
    });

    const rightAtoms = rightSymbols.map((symbol, j) => {
      const m = rightMatch[j];
      if (!m) {
        return { index: j, matchIndex: null, status: "added", vector: [0, 0, 0], magnitude: 0, symbol, otherSymbol: null };
      }
      return {
        index: j,
        matchIndex: m.leftIndex,
        status: m.status,
        // Point from this right atom back toward its matched left atom (opposite of left -> right).
        vector: [-m.vector[0] || 0, -m.vector[1] || 0, -m.vector[2] || 0],
        magnitude: m.magnitude,
        symbol,
        otherSymbol: leftSymbols[m.leftIndex],
      };
    });

    let unchangedCount = 0;
    let movedCount = 0;
    let substitutedCount = 0;
    let sumSq = 0;
    let maxDisplacement = 0;
    let maxIndex = null;
    for (const pair of pairs) {
      if (pair.status === "unchanged") unchangedCount += 1;
      else if (pair.status === "moved") movedCount += 1;
      else if (pair.status === "substituted") substitutedCount += 1;
      sumSq += pair.magnitude * pair.magnitude;
      if (maxIndex === null || pair.magnitude > maxDisplacement) {
        maxDisplacement = pair.magnitude;
        maxIndex = { left: pair.leftIndex, right: pair.rightIndex };
      }
    }
    const matchedCount = pairs.length;
    const removedCount = nLeft - matchedCount;
    const addedCount = nRight - matchedCount;
    const rmsd = matchedCount > 0 ? Math.sqrt(sumSq / matchedCount) : 0;

    return {
      mode,
      effectiveMode,
      cutoff,
      threshold,
      cellsDiffer: ctx.cellsDiffer,
      left: leftAtoms,
      right: rightAtoms,
      pairs,
      stats: {
        matchedCount,
        unchangedCount,
        movedCount,
        substitutedCount,
        addedCount,
        removedCount,
        maxDisplacement,
        rmsd,
        maxIndex,
      },
    };
  }

  return {
    DEFAULT_COMPARE_DIFF,
    DIFF_COLOURS,
    micDisplacement,
    compareStructures,
  };
})();

function compareStructures(left, right, options) {
  return COMPARE_DIFF.compareStructures(left, right, options);
}
