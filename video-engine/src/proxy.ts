import { NextRequest, NextResponse } from "next/server";

// Only the owning workbench and its isolated editor can access this library.
export function proxy(req: NextRequest) {
  const port = process.env.PORT;
  const host = "127.0.0.1:" + port;
  const owner = process.env.ZHERON_OWNER;
  const secret = process.env.ZHERON_SESSION;
  const origin = req.headers.get("origin");
  const reject = () => new NextResponse(null, { status: 403 });
  if (!secret || !owner || req.headers.get("host") !== host ||
      (origin && origin !== owner && origin !== "http://" + host)) return reject();
  const cors = {
    "Access-Control-Allow-Origin": owner,
    "Access-Control-Allow-Credentials": "true",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    Vary: "Origin",
  };
  if (req.method === "OPTIONS" && origin === owner) {
    return new NextResponse(null, { status: 204, headers: cors });
  }
  if (req.cookies.get("zh_video_" + port)?.value !== secret &&
      req.headers.get("x-video-health") !== secret) return reject();
  const res = NextResponse.next();
  if (origin === owner) {
    for (const [key, value] of Object.entries(cors)) res.headers.set(key, value);
  }
  res.headers.set("Content-Security-Policy", "frame-ancestors " + owner);
  res.headers.set("Referrer-Policy", "no-referrer");
  return res;
}

export const config = { matcher: ["/api/:path*", "/((?!_next/static|_next/image|fonts/).*)"] };
