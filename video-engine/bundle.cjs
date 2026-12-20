// Stage the traced server, never the developer checkout or its data directory.
const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const out = path.resolve(process.argv[2]);
const ext = process.platform === "win32" ? ".exe" : "";
if (fs.existsSync(out)) throw Error("Use a fresh video engine staging directory");
function copy(source, name) {
  fs.cpSync(path.resolve(__dirname, source), path.join(out, name), {
    recursive: true, dereference: true,
    filter: file => !/^(\.env($|\.)|sqlite\.db|.*\.pem$|.*\.key$)/i.test(path.basename(file)),
  });
}
copy(".next/standalone", ".");
for (const name of ["public", "drizzle", ".next/static", "host.cjs", "LICENSE", "UPSTREAM"]) copy(name, name);
copy(process.execPath, "node" + ext);
const ffmpeg = require("ffmpeg-static");
copy(ffmpeg, "ffmpeg" + ext);
if (fs.existsSync(ffmpeg + ".LICENSE")) copy(ffmpeg + ".LICENSE", "FFMPEG-LICENSE");
copy(require("@ffprobe-installer/ffprobe").path, "ffprobe" + ext);
for (const file of ["server.js", "drizzle/meta/_journal.json"]) fs.accessSync(path.join(out, file));
for (const tool of ["ffmpeg", "ffprobe"]) {
  if (!ext) fs.chmodSync(path.join(out, tool), 0o755);
  execFileSync(path.join(out, tool + ext), ["-version"], { windowsHide: true });
}
execFileSync(path.join(out, "node" + ext), ["-e",
  "new (require('better-sqlite3'))(':memory:').close();require('next')"], {cwd: out, windowsHide: true});
console.log("Bundled video engine, SQLite and media tools verified");
