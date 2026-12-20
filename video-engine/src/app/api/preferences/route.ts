import fs from "node:fs";
import path from "node:path";
import { getDataDir } from "@/lib/paths";

const allowed = /^daihuo-jianshou-(settings|characters|templates|products|brand)$/;
function target(request: Request) {
  const key = new URL(request.url).searchParams.get("key");
  return key && allowed.test(key) ? path.join(getDataDir(), "settings", key + ".json") : null;
}

export function GET(request: Request) {
  const file = target(request);
  if (!file) return new Response(null, { status: 400 });
  if (!fs.existsSync(file)) return new Response(null, { status: 204 });
  const raw = fs.readFileSync(file, "utf8");
  JSON.parse(raw);
  return new Response(raw, { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
}

export async function PUT(request: Request) {
  const file = target(request);
  if (!file) return new Response(null, { status: 400 });
  const raw = await request.text();
  if (!JSON.parse(raw)?.state) return new Response(null, { status: 400 });
  if (fs.existsSync(file)) JSON.parse(fs.readFileSync(file, "utf8"));
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  fs.writeFileSync(file + ".tmp", raw, { mode: 0o600, flush: true });
  fs.renameSync(file + ".tmp", file);
  return new Response(null, { status: 204 });
}

export function DELETE(request: Request) {
  const file = target(request);
  if (!file) return new Response(null, { status: 400 });
  fs.rmSync(file, { force: true });
  return new Response(null, { status: 204 });
}
