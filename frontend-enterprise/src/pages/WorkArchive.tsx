import { useRef, useState } from "react";
import { parseBackendDateTime } from "@/lib/timezone";
import { exportWork } from "./exportWork";
import type { WorkItem } from "./workItems";

const format = "zheron.work-text.v1";
const maxBytes = 16 * 1024 * 1024;
type Entry = { title: string; source: string; time: string; detail: string };
const oversize = "备份超过 16 MB，请缩小筛选范围后分批导出。";

export function encodeArchive(items: WorkItem[]) {
  const entries = items
    .filter((item) => !item.video && !item.file && item.detail?.trim())
    .map(({ title, time, source, detail }) => ({ title, time, source, detail }));
  const json = JSON.stringify({ format, entries });
  if (new Blob([json]).size > maxBytes) throw new Error(oversize);
  return json;
}

export function readArchive(text: string): Entry[] {
  const data = JSON.parse(text.replace(/^\uFEFF/, ""));
  if (
    data?.format !== format ||
    !Array.isArray(data.entries) ||
    !data.entries.length ||
    data.entries.length > 200
  )
    throw new Error();
  return data.entries.map((row: Entry) => {
    const { title, source, time, detail } = row;
    if (
      typeof title !== "string" ||
      typeof source !== "string" ||
      typeof detail !== "string" ||
      !detail.trim() ||
      typeof time !== "string" ||
      !Number.isFinite(parseBackendDateTime(time).getTime())
    )
      throw new Error();
    return { title, source, time, detail };
  });
}

export default function WorkArchive({ items }: { items: WorkItem[] }) {
  const input = useRef<HTMLInputElement>(null);
  const [entries, open] = useState<Entry[]>([]);
  const [needle, find] = useState("");
  const [error, show] = useState("");
  const [busy, loading] = useState(false);
  const count = items.filter((item) => !item.video && !item.file && item.detail?.trim()).length;
  const matches = entries.filter((e) =>
    [e.title, e.detail, e.source].join(" ").toLowerCase().includes(needle.trim().toLowerCase()),
  );
  async function load(file: File) {
    show("");
    if (file.size > maxBytes) {
      show("请选择不超过 16 MB 的知鹭文字备份。");
      return;
    }
    loading(true);
    try {
      open(readArchive(await file.text()));
      find("");
    } catch {
      show("无法读取文件，请选择知鹭导出的文字备份（JSON）。");
    } finally {
      loading(false);
    }
  }
  return (
    <details className="wd-archive">
      <summary>文字成果备份</summary>
      <p className="wd-help">
        仅备份当前筛选的员工回复和任务摘要。文件为明文，请妥善保存。采集报表需单独下载。
      </p>
      <div className="flex flex-wrap gap-4">
        <button
          disabled={!count}
          onClick={() => {
            try {
              exportWork("知鹭文字成果", encodeArchive(items), "json");
              show("");
            } catch {
              show(oversize);
            }
          }}
        >
          导出文字备份（{count} 条）
        </button>
        <button disabled={busy} onClick={() => input.current?.click()}>
          打开本机备份
        </button>
        <input
          type="file"
          ref={input}
          className="hidden"
          aria-label="选择文字备份"
          accept=".json"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void load(file);
          }}
        />
      </div>
      {error && <p role="alert">{error}</p>}
      {entries.length > 0 && (
        <div className="mt-3 border-t pt-3">
          <h2>
            备份预览 · {matches.length} / {entries.length}
            <button
              onClick={() => {
                open([]);
                find("");
                show("");
              }}
            >
              关闭备份
            </button>
          </h2>
          <p className="wd-help">仅在本机查看，不会写入当前工作区。离开此页后需重新打开文件。</p>
          <input
            type="search"
            className="w-full rounded border bg-white p-2"
            placeholder="搜索备份内容"
            value={needle}
            onChange={(e) => find(e.target.value)}
          />
          {matches.length === 0 && <p className="wd-help">备份中没有匹配内容。</p>}
          {matches.map((entry, index) => (
            <details key={index + "-" + entry.time + "-" + entry.title} className="my-2">
              <summary>
                {entry.title} · {entry.source} ·{" "}
                {parseBackendDateTime(entry.time).toLocaleString("zh-CN")}
              </summary>
              <p className="max-h-64 overflow-auto whitespace-pre-wrap py-3">{entry.detail}</p>
              <button onClick={() => exportWork(entry.title, entry.detail)}>导出文本</button>
            </details>
          ))}
        </div>
      )}
    </details>
  );
}
