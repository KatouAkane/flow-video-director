import { createHash } from "node:crypto";
import { lstat, mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const root = fileURLToPath(new URL("../", import.meta.url));
const web = join(root, "skills", "flow-director", "studio_web");
const src = join(web, "src");
const styles = join(src, "styles");
const dist = join(web, "dist");
const styleNames = ["tokens.css", "board.css", "monitor.css", "responsive.css"];
const args = process.argv.slice(2);
if (args.length !== 1 || !["--write", "--check", "--stage"].includes(args[0])) {
  throw new Error("Expected exactly --write, --check or --stage");
}

const lf = text => text.replace(/\r\n/g, "\n");
const sha = value => createHash("sha256").update(value).digest("hex");
const pathKey = path => relative(root, path).split(sep).join("/");
const inside = (base, absolute) => {
  const local = relative(base, absolute);
  return local !== "" && local !== ".." && !isAbsolute(local) && !local.startsWith(".." + sep);
};

async function input(path) {
  if (!(await lstat(path)).isFile()) throw new Error("Expected a regular build input: " + pathKey(path));
  return lf(await readFile(path, "utf8"));
}

async function inputsUnder(dir) {
  const found = [];
  for (const it of await readdir(dir, { withFileTypes: true })) {
    if (it.isSymbolicLink() || it.name.startsWith(".")) throw new Error("Unexpected build source entry");
    const path = join(dir, it.name);
    if (it.isDirectory()) found.push(...await inputsUnder(path));
    else if (it.isFile() && /\.(?:ts|css)$/.test(it.name)) found.push(path);
    else throw new Error("Unexpected source type: " + pathKey(path));
  }
  return found;
}

async function sourceDigest() {
  const paths = [
    ...await inputsUnder(src),
    join(root, "package.json"), join(root, "package-lock.json"),
    join(root, "scripts", "build_flow_board.mjs"), join(web, "tsconfig.json"),
  ].map(pathKey).sort();
  const digest = createHash("sha256");
  for (const p of paths) {
    digest.update(p).update("\0").update(await input(join(root, p))).update("\0");
  }
  return digest.digest("hex");
}

function stamped(text, inputDigest) {
  const payload = text.endsWith("\n") ? text : text + "\n";
  return "/* flow-board-v1 source=" + inputDigest + " payload=" + sha(payload) + " */\n" + payload;
}

const styleOrder = (await input(join(styles, "index.css"))).split("\n")
  .map(line => line.trim()).filter(line => line && !/^\/\*.*\*\/$/.test(line));
const expectedOrder = styleNames.map(name => '@import "./' + name + '";');
if (JSON.stringify(styleOrder) !== JSON.stringify(expectedOrder)) throw new Error("Unexpected ordered stylesheet manifest");
const styleParts = await Promise.all(styleNames.map(name => input(join(styles, name))));
if (styleParts.some(part => !part.endsWith("\n"))) throw new Error("Styles must end in a newline");
const css = styleParts.join("");
if (/@import\b|<\/style/i.test(css)) throw new Error("Unsafe CSS in inlined distribution");
const result = await build({
  absWorkingDir: root,
  entryPoints: [join(src, "entry.ts")],
  tsconfig: join(web, "tsconfig.json"),
  bundle: true,
  write: false,
  sourcemap: false,
  minify: false,
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  charset: "utf8",
  legalComments: "inline",
  banner: { js: '"use strict";' },
  metafile: true,
  logLevel: "silent",
}).catch(err => {
  const safe = (err.errors || []).map(e => ({
    file: basename(e.location?.file || "unknown"),
    line: e.location?.line || 0,
    column: e.location?.column || 0,
  }));
  throw new Error("Frontend build failed at " + JSON.stringify(safe));
});
for (const [file, meta] of Object.entries(result.metafile.inputs)) {
  if (!inside(src, resolve(root, file)) || meta.imports.some(x => x.external)) {
    throw new Error("Non-local frontend input");
  }
}
if (result.outputFiles.length !== 1 || /<\/script/i.test(result.outputFiles[0].text)) {
  throw new Error("Expected one inline-safe JS IIFE");
}

const digest = await sourceDigest();
const assets = new Map([
  ["board.js", stamped(result.outputFiles[0].text, digest)],
  ["board.css", stamped(css, digest)],
]);
const mode = args[0];
if (mode === "--check") {
  for (const [name, text] of assets) {
    const shipped = await readFile(join(dist, name));
    if (!shipped.equals(Buffer.from(text, "utf8"))) throw new Error("Stale compiled board asset: " + name);
  }
} else {
  let target = dist;
  if (mode === "--stage") {
    if (process.env.GITHUB_ACTIONS !== "true"
        || process.env.GITHUB_REPOSITORY !== "KatouAkane/flow-video-director-dot"
        || process.env.GITHUB_REF !== "refs/heads/dot/g4-flow-f0"
        || process.env.GITHUB_EVENT_NAME !== "push"
        || !process.env.RUNNER_TEMP || !isAbsolute(process.env.RUNNER_TEMP)
        || !(await lstat(process.env.RUNNER_TEMP)).isDirectory()) {
      throw new Error("Staging is only available inside the approved CI system temp");
    }
    target = join(process.env.RUNNER_TEMP, "flow-f0-static");
    await mkdir(target);
  } else {
    await mkdir(target, { recursive: true });
    if (!(await lstat(target)).isDirectory()) throw new Error("Invalid board distribution dir");
  }
  for (const [name, text] of assets) {
    const path = join(target, name);
    if (dirname(path) !== target) throw new Error("Invalid board destination");
    try {
      if (!(await lstat(path)).isFile()) throw new Error("Invalid board output");
    } catch (err) {
      if (err.code !== "ENOENT") throw err;
    }
    await writeFile(path, text, "utf8");
  }
}
for (const [name, text] of assets) {
  console.log("FLOW_BOARD_ASSET " + name + " bytes=" + Buffer.byteLength(text) + " sha256=" + sha(text));
}
