import { api } from "@/api/client";

export type Connection = {
  state: "offline" | "starting" | "database_error" | "ready";
  port?: number;
  can_launch?: boolean;
};

export function getConnection(tenant: string, launch = false) {
  const url =
    "/api/enterprise/clipforge/" +
    (launch ? "launch" : "status") +
    "?tenant_id=" +
    encodeURIComponent(tenant);
  return launch ? api.post<Connection>(url, {}) : api.get<Connection>(url);
}

export function originFor(connection: Connection) {
  const port = connection.port;
  if (
    connection.state !== "ready" ||
    typeof port !== "number" ||
    !Number.isInteger(port) ||
    port < 1024 ||
    port > 65535
  )
    return "";
  return "http://127.0.0.1:" + port;
}

export async function createStoryboard(
  tenant: string,
  origin: string,
  name: string,
  script: string,
  onProject: (id: string) => void,
) {
  const current = originFor(await getConnection(tenant));
  if (!current || current !== origin) throw new Error("ClipForge 连接已变更，请重新连接后再创建。");
  // Never forward the ZHERON bearer token or cookies to another application.
  async function post(path: string, body: object) {
    const response = await fetch(current + path, {
      method: "POST",
      credentials: "omit",
      redirect: "error",
      referrerPolicy: "no-referrer",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(20000),
    });
    if (!response.ok) throw new Error();
    return response.json();
  }
  let id: string;
  try {
    const project = await post("/api/project", { name, productName: name });
    if (typeof project.id !== "string" || !/^[A-Za-z0-9-]{1,128}$/.test(project.id))
      throw new Error();
    id = project.id;
    onProject(id);
  } catch {
    throw new Error("未确认新建结果，请先查看项目库，避免重复创建。");
  }
  try {
    const result = await post("/api/project/" + id + "/import-script", { title: name, script });
    if (!result.scriptId || !Number.isInteger(result.shots) || result.shots < 1) throw new Error();
    return { id, shots: result.shots as number };
  } catch {
    throw new Error("项目已创建，未确认分镜导入结果。请打开项目核对，文案仍保留在这里。");
  }
}
