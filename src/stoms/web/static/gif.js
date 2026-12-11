"use strict";

// Self-contained GIF89a encoder and trajectory movie helpers for the STOMS
// viewers (web structure page and Jupyter/standalone embed). No external
// dependencies; works completely offline.

// ---------------------------------------------------------------- sequence & timing

// Ordered frame indices (0-based into a list of `count` frames) for a
// trajectory movie export:
//   start, end: 0-based inclusive bounds (clamped to [0, count - 1]);
//   stride: positive integer step (>= 1);
//   pingPong: append the interior frames in reverse (A, B, C -> A, B, C, B)
//     so looping back-and-forth has no duplicate endpoint holds.
function gifSequence(count, { start = 0, end = count - 1, stride = 1, pingPong = false } = {}) {
  if (!(count > 0)) return [];
  const lo = Math.max(0, Math.min(count - 1, Math.round(Number(start)) || 0));
  const hi = Math.max(lo, Math.min(count - 1, Number.isFinite(Number(end)) ? Math.round(Number(end)) : count - 1));
  const step = Math.max(1, Math.round(Number(stride)) || 1);
  const forward = [];
  for (let i = lo; i <= hi; i += step) forward.push(i);
  if (pingPong && forward.length >= 3) {
    for (let i = forward.length - 2; i >= 1; i--) forward.push(forward[i]);
  }
  return forward;
}

// Per-frame delays in GIF centiseconds (1/100 s) for `frameCount` frames at
// `fps` frames per second. Cumulative rounding distributes fractional
// centiseconds across frames so the total duration matches `frameCount / fps`.
function gifDelaysCs(frameCount, fps) {
  const rate = Math.max(1, Math.min(60, Number(fps) || 10));
  const delays = [];
  let prev = 0;
  for (let i = 1; i <= frameCount; i++) {
    const next = Math.round((i * 100) / rate);
    delays.push(Math.max(1, next - prev));
    prev = next;
  }
  return delays;
}

// Draw an optional frame-number / label badge in the top-left corner of an
// export canvas (away from the bottom-left axis tripod).
function drawFrameOverlay(ctx, text, width, height, theme) {
  if (!text) return;
  const label = String(text);
  const fontSize = Math.max(12, Math.min(20, Math.round(Math.min(width, height) * 0.032)));
  ctx.save();
  ctx.font = `600 ${fontSize}px system-ui, -apple-system, sans-serif`;
  ctx.textBaseline = "top";
  ctx.textAlign = "left";
  const padX = Math.round(fontSize * 0.55);
  const padY = Math.round(fontSize * 0.35);
  const margin = Math.max(8, Math.round(fontSize * 0.65));
  const metrics = ctx.measureText(label);
  const boxW = Math.ceil(metrics.width) + padX * 2;
  const boxH = Math.ceil(fontSize * 1.25) + padY * 2;
  ctx.fillStyle = theme?.halo ?? "#ffffff";
  ctx.globalAlpha = 0.86;
  ctx.fillRect(margin, margin, boxW, boxH);
  ctx.globalAlpha = 1;
  ctx.strokeStyle = theme?.cell ?? "#888888";
  ctx.lineWidth = 1;
  ctx.strokeRect(margin + 0.5, margin + 0.5, boxW - 1, boxH - 1);
  ctx.fillStyle = theme?.text ?? "#1c1c1c";
  ctx.fillText(label, margin + padX, margin + padY + 1);
  ctx.restore();
}

// ---------------------------------------------------------------- quantization (6-bit median-cut + Floyd-Steinberg dithering)

// Quantize an RGBA framebuffer of width × height into at most 256 colours.
// Preserves the dominant background colour exactly (no background speckling)
// and applies Floyd-Steinberg error diffusion with perceptual RGB distance
// so shaded atom spheres render smoothly without colour banding. With
// `mask` (1: a transparent pixel), the other pixels get at most 255 colours
// and the masked ones one more index, `transparentIndex` (else -1).
function quantizeFrameRgba(rgba, width, height, { mask = null } = {}) {
  const maxColours = mask ? 255 : 256;
  const pixelCount = width * height;
  const BINS = 262144; // 64 * 64 * 64 (6 bits per channel)
  const counts = new Uint32Array(BINS);
  const sumR = new Uint32Array(BINS);
  const sumG = new Uint32Array(BINS);
  const sumB = new Uint32Array(BINS);

  for (let p = 0, o = 0; p < pixelCount; p++, o += 4) {
    if (mask && mask[p]) continue;
    const r = rgba[o], g = rgba[o + 1], b = rgba[o + 2];
    const bin = ((r >> 2) << 12) | ((g >> 2) << 6) | (b >> 2);
    counts[bin] += 1;
    sumR[bin] += r;
    sumG[bin] += g;
    sumB[bin] += b;
  }

  const used = [];
  let maxCount = 0;
  let bgIdxInUsed = -1;
  for (let bin = 0; bin < BINS; bin++) {
    const c = counts[bin];
    if (c > 0) {
      if (c > maxCount) { maxCount = c; bgIdxInUsed = used.length; }
      used.push({
        count: c,
        r: sumR[bin] / c,
        g: sumG[bin] / c,
        b: sumB[bin] / c,
      });
    }
  }
  if (!used.length) {
    return { palette: new Uint8Array(12), colorBits: 2, indices: new Uint8Array(pixelCount), transparentIndex: mask ? 0 : -1 };
  }

  function makeBox(items) {
    let minR = 255, maxR = 0, minG = 255, maxG = 0, minB = 255, maxB = 0;
    let total = 0;
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      total += it.count;
      if (it.r < minR) minR = it.r;
      if (it.r > maxR) maxR = it.r;
      if (it.g < minG) minG = it.g;
      if (it.g > maxG) maxG = it.g;
      if (it.b < minB) minB = it.b;
      if (it.b > maxB) maxB = it.b;
    }
    const dr = (maxR - minR) * 2;
    const dg = (maxG - minG) * 4;
    const db = (maxB - minB) * 3;
    const channel = dg >= dr && dg >= db ? "g" : dr >= db ? "r" : "b";
    const range = Math.max(dr, dg, db);
    // Weight range mildly by population so small high-contrast features (bonds,
    // labels, minority elements) keep dedicated colours while large shaded
    // spheres still get smooth gradients.
    const score = items.length > 1 ? range * Math.pow(total, 0.25) : 0;
    return { items, total, channel, score };
  }

  // Keep the dominant flat background colour in its own unsplit palette slot
  // so flat background pixels have zero quantization error.
  const boxes = [];
  if (used.length > maxColours && bgIdxInUsed >= 0 && maxCount > pixelCount * 0.05) {
    const [bgItem] = used.splice(bgIdxInUsed, 1);
    boxes.push({ items: [bgItem], total: bgItem.count, channel: "r", score: 0 });
  }
  if (used.length) boxes.push(makeBox(used));

  while (boxes.length < maxColours) {
    let bestIdx = -1, bestScore = 0;
    for (let i = 0; i < boxes.length; i++) {
      if (boxes[i].score > bestScore) {
        bestScore = boxes[i].score;
        bestIdx = i;
      }
    }
    if (bestIdx < 0) break;
    const box = boxes[bestIdx];
    const ch = box.channel;
    box.items.sort((a, b) => a[ch] - b[ch]);
    const half = box.total / 2;
    let acc = 0, split = 1;
    for (let i = 0; i < box.items.length - 1; i++) {
      acc += box.items[i].count;
      split = i + 1;
      if (acc >= half) break;
    }
    boxes[bestIdx] = makeBox(box.items.slice(0, split));
    boxes.push(makeBox(box.items.slice(split)));
  }

  const palLen = boxes.length;
  const transparentIndex = mask ? palLen : -1;
  let colorBits = 2;
  while ((1 << colorBits) < palLen + (mask ? 1 : 0) && colorBits < 8) colorBits += 1;
  const tableSize = 1 << colorBits;
  const palette = new Uint8Array(tableSize * 3);
  const palR = new Uint8Array(palLen);
  const palG = new Uint8Array(palLen);
  const palB = new Uint8Array(palLen);

  for (let idx = 0; idx < palLen; idx++) {
    const items = boxes[idx].items;
    let r = 0, g = 0, b = 0, total = 0;
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      r += it.r * it.count;
      g += it.g * it.count;
      b += it.b * it.count;
      total += it.count;
    }
    const pr = Math.round(r / total);
    const pg = Math.round(g / total);
    const pb = Math.round(b / total);
    palR[idx] = pr; palG[idx] = pg; palB[idx] = pb;
    palette[idx * 3] = pr;
    palette[idx * 3 + 1] = pg;
    palette[idx * 3 + 2] = pb;
  }

  // Lazy 6-bit nearest-palette cache (perceptual RGB weights 2:4:3).
  const lut = new Int16Array(BINS).fill(-1);
  function nearest(r, g, b) {
    const key = ((r >> 2) << 12) | ((g >> 2) << 6) | (b >> 2);
    const cached = lut[key];
    if (cached !== -1) return cached;
    let best = 0;
    let bestDist = Infinity;
    for (let i = 0; i < palLen; i++) {
      const dr = r - palR[i];
      const dg = g - palG[i];
      const db = b - palB[i];
      const dist = 2 * dr * dr + 4 * dg * dg + 3 * db * db;
      if (dist < bestDist) {
        bestDist = dist;
        best = i;
        if (dist === 0) break;
      }
    }
    lut[key] = best;
    return best;
  }

  // Floyd-Steinberg error-diffusion dithering with two rolling row buffers.
  const indices = new Uint8Array(pixelCount);
  let curErr = new Float32Array((width + 2) * 3);
  let nxtErr = new Float32Array((width + 2) * 3);
  const clamp255 = (v) => (v < 0 ? 0 : v > 255 ? 255 : v);

  for (let y = 0; y < height; y++) {
    nxtErr.fill(0);
    const rowPix = y * width;
    for (let x = 0; x < width; x++) {
      const p = rowPix + x;
      if (mask && mask[p]) { indices[p] = transparentIndex; continue; }
      const o = p * 4;
      const eOff = (x + 1) * 3;
      const r = clamp255(Math.round(rgba[o] + curErr[eOff]));
      const g = clamp255(Math.round(rgba[o + 1] + curErr[eOff + 1]));
      const b = clamp255(Math.round(rgba[o + 2] + curErr[eOff + 2]));
      const idx = nearest(r, g, b);
      indices[p] = idx;

      // Damped slightly (0.85) to avoid speckle bleed off sharp edges/text.
      const er = (r - palR[idx]) * 0.85;
      const eg = (g - palG[idx]) * 0.85;
      const eb = (b - palB[idx]) * 0.85;
      if (er === 0 && eg === 0 && eb === 0) continue;

      const rOff = eOff + 3;
      curErr[rOff] += er * (7 / 16);
      curErr[rOff + 1] += eg * (7 / 16);
      curErr[rOff + 2] += eb * (7 / 16);

      const dlOff = eOff - 3;
      nxtErr[dlOff] += er * (3 / 16);
      nxtErr[dlOff + 1] += eg * (3 / 16);
      nxtErr[dlOff + 2] += eb * (3 / 16);

      nxtErr[eOff] += er * (5 / 16);
      nxtErr[eOff + 1] += eg * (5 / 16);
      nxtErr[eOff + 2] += eb * (5 / 16);

      nxtErr[rOff] += er * (1 / 16);
      nxtErr[rOff + 1] += eg * (1 / 16);
      nxtErr[rOff + 2] += eb * (1 / 16);
    }
    const tmp = curErr; curErr = nxtErr; nxtErr = tmp;
  }

  return { palette, colorBits, indices, transparentIndex };
}

// ---------------------------------------------------------------- LZW compression (GIF89a)

function lzwEncode(indices, minCodeSize) {
  const clearCode = 1 << minCodeSize;
  const eoiCode = clearCode + 1;
  const MAX_CODE = 4096;
  const TABLE_SIZE = 8192; // power of 2, > 2 * MAX_CODE for fast open addressing
  const TABLE_MASK = TABLE_SIZE - 1;
  const keys = new Int32Array(TABLE_SIZE).fill(-1);
  const vals = new Int16Array(TABLE_SIZE);

  const out = [];
  const block = new Uint8Array(256);
  let blockLen = 0;
  let bitBuf = 0;
  let bitCount = 0;

  function flushBlock() {
    if (!blockLen) return;
    const chunk = new Uint8Array(blockLen + 1);
    chunk[0] = blockLen;
    chunk.set(block.subarray(0, blockLen), 1);
    out.push(chunk);
    blockLen = 0;
  }

  function emit(code, codeSize) {
    bitBuf |= code << bitCount;
    bitCount += codeSize;
    while (bitCount >= 8) {
      block[blockLen++] = bitBuf & 0xff;
      bitBuf >>= 8;
      bitCount -= 8;
      if (blockLen === 255) flushBlock();
    }
  }

  let codeSize = minCodeSize + 1;
  let nextCode = eoiCode + 1;
  let limit = 1 << codeSize;

  function resetTable() {
    keys.fill(-1);
    codeSize = minCodeSize + 1;
    nextCode = eoiCode + 1;
    limit = 1 << codeSize;
  }

  emit(clearCode, codeSize);
  if (indices.length > 0) {
    let prefix = indices[0];
    for (let i = 1; i < indices.length; i++) {
      const k = indices[i];
      const key = (prefix << 8) | k;
      let slot = ((prefix << 5) ^ k) & TABLE_MASK;
      let found = -1;
      while (keys[slot] !== -1) {
        if (keys[slot] === key) { found = vals[slot]; break; }
        slot = (slot + 1) & TABLE_MASK;
      }
      if (found !== -1) {
        prefix = found;
      } else {
        emit(prefix, codeSize);
        if (nextCode < MAX_CODE) {
          keys[slot] = key;
          vals[slot] = nextCode++;
          if (nextCode > limit && codeSize < 12) {
            codeSize += 1;
            limit = 1 << codeSize;
          }
        } else {
          emit(clearCode, codeSize);
          resetTable();
        }
        prefix = k;
      }
    }
    emit(prefix, codeSize);
  }
  emit(eoiCode, codeSize);
  if (bitCount > 0) {
    block[blockLen++] = bitBuf & 0xff;
    if (blockLen === 255) flushBlock();
  }
  flushBlock();
  out.push(new Uint8Array([0])); // block terminator
  return out;
}

// ---------------------------------------------------------------- GIF89a stream encoder

function createGifEncoder(width, height, { loop = 0 } = {}) {
  const w = Math.max(1, Math.min(65535, Math.round(width)));
  const h = Math.max(1, Math.min(65535, Math.round(height)));
  const pixelCount = w * h;
  let chunks = [];
  let finished = false;

  // Header + Logical Screen Descriptor (no Global Color Table; each frame
  // carries its own Local Color Table so RGBA frames are never buffered).
  chunks.push(new Uint8Array([
    0x47, 0x49, 0x46, 0x38, 0x39, 0x61, // "GIF89a"
    w & 0xff, (w >> 8) & 0xff,
    h & 0xff, (h >> 8) & 0xff,
    0x70, // GCT=0, color resolution=7 (8-bit), sort=0, size=0
    0x00, // background colour index
    0x00, // pixel aspect ratio
  ]));

  if (loop !== null && loop !== undefined) {
    const loops = Math.max(0, Math.min(65535, Math.round(Number(loop)) || 0));
    chunks.push(new Uint8Array([
      0x21, 0xff, 0x0b,
      0x4e, 0x45, 0x54, 0x53, 0x43, 0x41, 0x50, 0x45, 0x32, 0x2e, 0x30, // "NETSCAPE2.0"
      0x03, 0x01,
      loops & 0xff, (loops >> 8) & 0xff,
      0x00,
    ]));
  }

  return {
    width: w,
    height: h,
    // With `transparent`, pixels less than half opaque are transparent (and
    // each frame replaces the previous one: disposal 2).
    addFrame(rgba, delayCs = 10, { transparent = false } = {}) {
      if (finished) throw new Error("GIF encoder already finished.");
      if (!rgba || rgba.length < pixelCount * 4) {
        throw new Error(`Expected RGBA buffer of at least ${pixelCount * 4} bytes.`);
      }
      const delay = Math.max(1, Math.min(65535, Math.round(Number(delayCs)) || 10));
      let mask = null;
      if (transparent) {
        mask = new Uint8Array(pixelCount);
        for (let q = 0; q < pixelCount; q++) mask[q] = rgba[q * 4 + 3] < 128 ? 1 : 0;
      }
      const { palette, colorBits, indices, transparentIndex } = quantizeFrameRgba(rgba, w, h, { mask });
      const minCodeSize = Math.max(2, colorBits);

      // Graphic Control Extension: disposal 1 (do not dispose) for opaque
      // frames; disposal 2 (restore to background) and a transparent index.
      chunks.push(new Uint8Array([
        0x21, 0xf9, 0x04,
        transparent ? 0x09 : 0x04,
        delay & 0xff, (delay >> 8) & 0xff,
        transparent ? transparentIndex : 0x00,
        0x00,
      ]));

      // Image Descriptor with Local Color Table.
      chunks.push(new Uint8Array([
        0x2c,
        0x00, 0x00, 0x00, 0x00,
        w & 0xff, (w >> 8) & 0xff,
        h & 0xff, (h >> 8) & 0xff,
        0x80 | (colorBits - 1),
      ]));
      chunks.push(palette);
      chunks.push(new Uint8Array([minCodeSize]));
      for (const part of lzwEncode(indices, minCodeSize)) chunks.push(part);
    },
    finish() {
      if (finished) throw new Error("GIF encoder already finished.");
      finished = true;
      chunks.push(new Uint8Array([0x3b])); // GIF trailer
      let total = 0;
      for (const c of chunks) total += c.length;
      const bytes = new Uint8Array(total);
      let offset = 0;
      for (const c of chunks) { bytes.set(c, offset); offset += c.length; }
      chunks = [];
      return bytes;
    },
    dispose() {
      finished = true;
      chunks = [];
    },
  };
}
