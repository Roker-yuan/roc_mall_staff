import { createJSONStorage, type StateStorage } from "zustand/middleware";

// Persist in the workbench data directory, independent of the ephemeral engine port.
// Serialize each store so that late responses cannot replace newer edits.
const pending = new Map<string, Promise<string | null>>();
function request(key: string, method: string, body?: string) {
  const last = pending.get(key) ?? Promise.resolve(null);
  const next = last.catch(() => null).then(async () => {
    const response = await fetch("/api/preferences?key=" + encodeURIComponent(key), {
      method, body, cache: "no-store", keepalive: !!body && new Blob([body]).size < 60000,
    });
    if (!response.ok) throw new Error("视频偏好设置不可用");
    return response.status === 204 ? null : response.text();
  });
  pending.set(key, next);
  next.catch(() => window.dispatchEvent(new Event("video-storage-error"))).finally(() => {
    if (pending.get(key) === next) pending.delete(key);
  });
  return next;
}
export const persistentStorage: StateStorage = {
  getItem: name => typeof window === "undefined" ? null : request(name, "GET"),
  setItem: (name, value) => request(name, "PUT", value),
  removeItem: name => request(name, "DELETE"),
};

export function createPersistentStorage<T>() {
  return createJSONStorage<T>(() => persistentStorage, {
    reviver: (key, value) => key === "createdAt" && typeof value === "string" ? new Date(value) : value,
  });
}
