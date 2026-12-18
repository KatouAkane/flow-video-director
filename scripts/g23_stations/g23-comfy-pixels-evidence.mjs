#!/usr/bin/env node
/** G23 synthetic-only Comfy witness. Node 22 + locked esbuild; no Krita/ComfyUI or remote calls. */
import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, mkdir, open, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deepStrictEqual } from 'node:assert/strict';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url)), checkout = resolve(here, '..'), req = createRequire(import.meta.url);
const ROLES = ['iris', 'twin'], LAYER = 'Mouth_half_a_e', B = 'character_puppet_pack.json';
const FPS = 24, TOTAL = 288, SHOT = 48, MSG = 'G23 Comfy evidence: ';
const mouth = new Set(['closed', 'half_a_e', 'open_a_o']);
const sha = b => createHash('sha256').update(b).digest('hex');
const json = v => Buffer.from(JSON.stringify(v, null, 2) + '\n', 'utf8');
const eq = (a, b) => Buffer.compare(a, b) === 0;
function need(v, why) { if (!v) throw new Error(MSG + why); }
function parse(b) { return JSON.parse(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(b)); }

async function load() {
  const packed = await build({ absWorkingDir: checkout, bundle: true, write: false, platform: 'node', format: 'cjs',
    target: 'node22', logLevel: 'silent',
    stdin: { resolveDir: checkout, loader: 'ts', contents: [
      "export { encodePsdV1, decodePsdV1 } from './src/host/psd-v1.ts'",
      "export { importPsdToPuppetPack, getPsdRoundtripRefs } from './src/host/psd-puppet-roundtrip.ts'",
      "export { decodePngToRgba } from './src/host/xy-grid-compositor.ts'",
      "export { exportProductionTimesheet } from './src/shared/production-timesheet.ts'",
    ].join(';\n') } });
  // Evaluates only this pinned checkout's fixed module bundle, never input manifest contents.
  const box = { exports: {} };
  new Function('module', 'exports', 'require', '__filename', '__dirname', packed.outputFiles[0].text)(
    box, box.exports, req, fileURLToPath(import.meta.url), here);
  return box.exports;
}

async function read(root, ref, cap) {
  need(typeof ref === 'string' && ref.split('/').every(p => /^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(p)), 'nonportable fixture path');
  const path = join(root, ...ref.split('/'));
  const before = await lstat(path);
  need(before.isFile() && await realpath(path) === path && before.size > 0 && before.size <= cap, 'fixture path or byte budget');
  const f = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0));
  try {
    const start = await f.stat();
    need(start.isFile() && start.ino === before.ino && start.dev === before.dev && start.size === before.size, 'fixture race');
    const out = Buffer.alloc(start.size + 1);
    let at = 0;
    while (at < out.length) {
      const { bytesRead } = await f.read(out, at, out.length - at, at);
      if (!bytesRead) break;
      at += bytesRead;
    }
    const end = await f.stat();
    need(at === start.size && end.size === start.size && end.mtimeMs === start.mtimeMs && end.ctimeMs === start.ctimeMs, 'fixture changed');
    return out.subarray(0, at);
  } finally { await f.close(); }
}

function entries(pack) {
  const [w, h] = pack.canvas_size;
  return [['Char_Body_RGBA', pack.body_base_rgba, [0, 0, w, h]],
    ...['open', 'half', 'closed'].map(s => ['Eye_' + s, pack.eye_layers[s], pack.eye_roi]),
    ...['closed', 'half_a_e', 'open_a_o'].map(s => ['Mouth_' + s, pack.mouth_layers[s], pack.mouth_roi])];
}

function toLayer(d, name, bytes, [left, top, r, b]) {
  const image = d.decodePngToRgba(bytes);
  need(bytes[24] === 8 && bytes[25] === 6 && bytes[28] === 0
    && image.width === r - left && image.height === b - top, 'noncanonical frozen B PNG');
  return { ...image, name, left, top, visible: ['Char_Body_RGBA', 'Eye_open', 'Mouth_closed'].includes(name),
    blendMode: 'norm', opacity: 255 };
}

async function character(d, root, id) {
  const dir = 'bunko/roles/' + id + '/';
  const raw = await read(root, dir + B, 16 * 1024), pack = parse(raw);
  const { artwork } = d.getPsdRoundtripRefs('puppet', raw);
  need(pack.character_id === id && pack.canvas_size[0] === 1280 && pack.canvas_size[1] === 720 && artwork.length === 7, 'wrong G19 role');
  const pngs = new Map(), art = entries(pack), layers = [];
  for (const [name, ref, bounds] of art) {
    const png = await read(root, dir + ref, 8 * 1024 * 1024);
    pngs.set(ref, png);
    layers.push(toLayer(d, name, png, bounds));
  }
  return { raw, pack, pngs, layers, art };
}

function shotRows(universe, timing, dialogue) {
  need(universe.schema_version === '1.0' && universe.fps === FPS && universe.cuts?.length === 6
    && timing.schema_version === '1.0' && timing.fps === FPS && Math.abs(timing.duration_sec * FPS - TOTAL) < .00002
    && dialogue.schema_version === '1.0' && dialogue.fps === FPS, 'wrong 12s six-cut input');
  const byRole = Object.fromEntries(ROLES.map(role => {
    const values = dialogue.tracks?.[role]?.mouth_track_24fps;
    need(Array.isArray(values) && values.length === TOTAL && values.every(v => mouth.has(v)), 'invalid actual Muse D lip track');
    return [role, values];
  }));
  const halfExposed = [];
  const cuts = universe.cuts.map((cut, index) => {
    const start = index * SHOT, cutId = 'cut_' + String(index + 1).padStart(4, '0');
    need(cut.cut_id === cutId && cut.duration_frames === SHOT && cut.recipe?.start_frame === start
      && typeof cut.recipe?.framing === 'string' && cut.assets && Object.keys(cut.assets).length > 0
      && Object.entries(cut.assets).every(([id, hash]) => ROLES.includes(id) && typeof hash === 'string' && /^[0-9a-f]{64}$/.test(hash)),
      'G19 cut schedule changed');
    const exposures = [{ column: 'BG', start_frame: 0, end_frame_exclusive: SHOT, drawing: cutId + '_plate' }];
    for (const [i, role] of ROLES.entries()) if (Object.hasOwn(cut.assets, role)) {
      for (let frame = 0; frame < SHOT; frame += 2) {
        const state = byRole[role][start + frame];
        if (role === 'iris' && state === 'half_a_e') halfExposed.push(start + frame, start + frame + 1);
        exposures.push({ column: i === 0 ? 'A' : 'B', start_frame: frame, end_frame_exclusive: frame + 2, drawing: role + ':' + state });
      }
    }
    return { cut_id: cutId, start_frame: start, end_frame_exclusive: start + SHOT, exposures,
      cues: [{ frame_index: 0, camera: cut.recipe.framing }] };
  });
  need(halfExposed.length > 0, 'edited Iris mouth state never exposed in actual cut/dialogue schedule');
  return { request: { fps: FPS, total_frames: TOTAL, cuts }, halfExposed };
}

async function main(base) {
  const root = await realpath(resolve(base)), out = join(root, 'comfy');
  const rel = relative(await realpath(checkout), root);
  need(isAbsolute(rel) || rel === '..' || rel.startsWith('../') || rel.startsWith('..\\'), 'evidence directory must be outside Comfy checkout');
  const d = await load();
  const [universeRaw, timingRaw, dialogueRaw] = await Promise.all([
    read(root, 'bunko/universe.json', 512 * 1024), read(root, 'muse/C/anime_timing_grid.json', 128 * 1024),
    read(root, 'muse/D/dialogue_mix_manifest.json', 512 * 1024),
  ]);
  const { request, halfExposed } = shotRows(parse(universeRaw), parse(timingRaw), parse(dialogueRaw));
  const iris = await character(d, root, 'iris'), twin = await character(d, root, 'twin');
  need(!eq(iris.layers[0].rgba, twin.layers[0].rgba), 'G19 roles did not carry distinct artwork');
  const [width, height] = iris.pack.canvas_size;
  const before = d.encodePsdV1({ width, height, layers: iris.layers });
  let changedPixels = 0;
  const edited = iris.layers.map(layer => {
    if (layer.name !== LAYER) return layer;
    const rgba = layer.rgba.slice();
    for (let at = 0; at < rgba.length; at += 4) if (rgba[at + 3] > 2) {
      // Clearly distinguish the single edited cel in synthetic compositing; alpha/ROI unchanged.
      rgba[at] ^= 255;
      rgba[at + 1] = (rgba[at + 1] + 64) & 255;
      rgba[at + 2] = (rgba[at + 2] + 80) & 255;
      ++changedPixels;
    }
    return { ...layer, rgba };
  });
  need(changedPixels > 0, 'no raster pixel actually edited');
  const after = d.encodePsdV1({ width, height, layers: edited });
  const left = d.decodePsdV1(before).layers, right = d.decodePsdV1(after).layers;
  deepStrictEqual(left.filter((layer, i) => !eq(layer.rgba, right[i].rgba)).map(layer => layer.name), [LAYER]);
  const changed = d.importPsdToPuppetPack({ mode: 'puppet', sourceDocument: iris.raw, sourceArtwork: iris.pngs, baselinePsd: before, editedPsd: after });
  need(changed.changes.length === 1 && changed.changes[0].role === LAYER && changed.newPngs.size === 1, 'real G20 did not return exactly one changed layer');
  const newB = parse(changed.document);
  deepStrictEqual(newB, { ...iris.pack, mouth_layers: { ...iris.pack.mouth_layers, half_a_e: changed.changes[0].to } });

  const files = new Map([['iris.before.psd', before], ['iris.after.psd', after]]);
  const roles = {};
  for (const id of ROLES) {
    const src = id === 'iris' ? iris : twin, outgoing = id === 'iris' ? changed.document : src.raw, dst = 'roles/' + id + '/';
    const afterPack = parse(outgoing), plan = entries(afterPack), layers = {};
    files.set(dst + B, outgoing);
    for (const [i, [name, from, bounds]] of src.art.entries()) {
      const to = plan[i][1], oldPng = src.pngs.get(from);
      const newPng = (id === 'iris' && changed.newPngs.get(to)) || src.pngs.get(to);
      const oldRgba = src.layers[i].rgba, newRgba = toLayer(d, name, newPng, bounds).rgba;
      const editedLayer = id === 'iris' && name === LAYER;
      need(editedLayer ? from !== to && !eq(oldPng, newPng) && eq(newRgba, right[i].rgba)
        : from === to && eq(oldPng, newPng) && eq(oldRgba, newRgba), 'role pixel or PNG immutability witness failed');
      files.set(dst + to, newPng);
      layers[name] = { before_ref: from, after_ref: to, before_png_sha256: sha(oldPng), after_png_sha256: sha(newPng),
        before_rgba_sha256: sha(oldRgba), after_rgba_sha256: sha(newRgba) };
    }
    roles[id] = { before_manifest_sha256: sha(src.raw), after_manifest_sha256: sha(outgoing), layers };
  }
  need(roles.twin.before_manifest_sha256 === roles.twin.after_manifest_sha256, 'other actor B bytes changed');
  const sheet = d.exportProductionTimesheet(request), xJson = Buffer.from(sheet['x-sheet.json']), xCsv = Buffer.from(sheet['x-sheet.csv']);
  const rows = parse(xJson).rows;
  need(rows.length === TOTAL && rows.every((row, i) => row.global_frame === i && row.cut_frame_index === i % SHOT
    && row.cut_id === request.cuts[Math.floor(i / SHOT)].cut_id) && halfExposed.every(i => rows[i].cells.A.drawing === 'iris:half_a_e'),
    'G20 did not export the exact X-sheet clock or edited cel');
  files.set('x-sheet.json', xJson); files.set('x-sheet.csv', xCsv);

  const receipt = { schema_version: '1.0', case_id: 'g23_six_cut_two_role', method: 'synthetic-psd-raster-edit',
    desktop_krita_verified: false, edited_role: 'iris', edited_layer: LAYER, changed_pngs: 1, changed_pixels: changedPixels,
    universe_sha256: sha(universeRaw), timing_c_sha256: sha(timingRaw), dialogue_d_sha256: sha(dialogueRaw),
    before_psd_sha256: sha(before), after_psd_sha256: sha(after), roles,
    x_sheet: { json_sha256: sha(xJson), csv_sha256: sha(xCsv), fps: FPS, frame_count: TOTAL },
    files: Object.fromEntries([...files].map(([path, value]) => [path, sha(value)])) };
  await mkdir(out, { mode: 0o700 }); // Never overwrite; incomplete folders lack the final receipt.
  for (const [path, value] of files) {
    const leaf = join(out, ...path.split('/'));
    await mkdir(dirname(leaf), { recursive: true, mode: 0o700 });
    await writeFile(leaf, value, { flag: 'wx', mode: 0o600 });
  }
  await writeFile(join(out, 'comfy_receipt.json'), json(receipt), { flag: 'wx', mode: 0o600 });
  console.log(MSG + 'Iris one edited PNG, 13 unchanged PNGs; Twin B exact; G20 X-sheet 288 rows; desktop Krita unverified');
}

if (process.argv.length !== 3) {
  console.error('Usage: node scripts/g23-comfy-pixels-evidence.mjs <evidence-root-containing-bunko-and-muse>');
  process.exitCode = 2;
} else {
  try { await main(process.argv[2]); }
  catch (error) {
    console.error(error instanceof SyntaxError ? MSG + 'invalid JSON' : error?.code ?? error.message);
    process.exitCode = 1;
  }
}
