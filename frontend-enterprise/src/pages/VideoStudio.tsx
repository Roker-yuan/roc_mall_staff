import { useEffect, useRef, useState } from "react";
import { Clapperboard, FileVideo, Plus, RefreshCw, Scan, Shrink, X, Video } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { Button } from "@/components/ui/button";
import { notify } from "@/components/ui/app-toast";
import { EnterpriseRoute } from "@/enums/routes";
import { useDrafts } from "./SessionDrafts";
import { getConnection, originFor, createStoryboard, type Connection } from "./clipforge";

export function VideoTransfer({
  content,
  title = "",
  compact = false,
  disabled = false,
  label = "转为视频脚本",
  className,
}: {
  content: string;
  title?: string;
  compact?: boolean;
  disabled?: boolean;
  label?: string;
  className?: string;
}) {
  const drafts = useDrafts();
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState(false);
  const narration =
    content.match(/【旁白开始】([\s\S]+?)【旁白结束】/)?.[1].trim() || content.trim();
  const nextTitle = (title || narration.split("\n")[0]).slice(0, 80);
  const previous = drafts.video;
  function transfer() {
    drafts.video = {
      ...drafts.video,
      script: narration,
      title: nextTitle,
      panel: true,
      project: "",
    };
    setConfirm(false);
    navigate(EnterpriseRoute.Video);
  }
  return (
    <>
      <button
        type="button"
        disabled={disabled}
        aria-label={label}
        title={label}
        className={className}
        onClick={() =>
          previous.project ||
          ((previous.script || previous.title) &&
            (previous.script !== narration || previous.title !== nextTitle))
            ? setConfirm(true)
            : transfer()
        }
      >
        {compact ? <Video size={16} /> : label}
      </button>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="替换视频脚本草稿？"
        description="当前还有未导入的文案。替换仅影响知鹭中的草稿，不改动已创建的视频项目。"
        confirmText="替换草稿"
        cancelText="保留原稿"
        onConfirm={transfer}
      />
    </>
  );
}

export default function VideoStudio({ tenant }: { tenant: string }) {
  const drafts = useDrafts();
  const [draft, setDraft] = useState(drafts.video);
  const [state, connect] = useState<Connection>({ state: "starting" });
  const [attempt, retry] = useState(0);
  const [full, expand] = useState(false);
  const [busy, working] = useState(false);
  const [error, warn] = useState("");
  const [revision, reload] = useState(0);
  const lock = useRef(false);
  const origin = originFor(state);
  function update(changes: Partial<typeof draft>) {
    drafts.video = { ...drafts.video, ...changes };
    setDraft(drafts.video);
  }
  const frame = useRef<HTMLIFrameElement>(null);
  useEffect(() => {
    let live = true;
    connect({ state: "starting" });
    getConnection(tenant, true)
      .then(next => { if (live) connect(next); })
      .catch(() => { if (live) connect({ state: "offline" }); });
    return () => { live = false; };
  }, [tenant, attempt]);
  useEffect(() => {
    const remember = (event: MessageEvent) => {
      if (!origin || event.origin !== origin || event.source !== frame.current?.contentWindow) return;
      const { type, path } = event.data ?? {};
      if (type === "zheron:video-page" && typeof path === "string" && /^\/[\w/-]+$/.test(path)) {
        // Save the location without reloading the editor while the user is typing.
        drafts.video.page = path;
      }
    };
    window.addEventListener("message", remember);
    return () => window.removeEventListener("message", remember);
  }, [origin, drafts]);
  async function create() {
    if (
      lock.current ||
      !origin ||
      draft.project ||
      !draft.title.trim() ||
      draft.script.trim().length < 2
    )
      return;
    lock.current = true;
    working(true);
    warn("");
    try {
      const result = await createStoryboard(
        tenant,
        origin,
        draft.title.trim(),
        draft.script.trim(),
        (id) => update({ project: id }),
      );
      update({
        page: "/project/" + result.id + "/script",
        title: "",
        script: "",
        panel: false,
        project: "",
      });
      reload((v) => v + 1);
      notify.success("已创建 " + result.shots + " 个分镜");
    } catch (e) {
      warn(e instanceof Error ? e.message : "创建失败，请检查本机连接。");
    } finally {
      working(false);
      lock.current = false;
    }
  }
  const action =
    "inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-45";
  return (
    <div
      className={
        full ? "fixed inset-0 z-40 flex flex-col bg-white" : "flex h-full min-h-0 flex-col bg-white"
      }
    >
      <header className="flex flex-wrap items-center gap-1 border-b px-4 py-2">
        <div className="mr-auto flex items-center gap-2 pr-2">
          <Clapperboard className="size-5 text-teal-700" />
          <h1 className="font-semibold">视频创作</h1>
        </div>
        <button
          className={action}
          disabled={!origin || busy}
          onClick={() => {
            update({ page: "/project/new", panel: false });
            reload((v) => v + 1);
          }}
        >
          <Plus size={15} />
          新建视频
        </button>
        <Button size="sm" disabled={busy} onClick={() => update({ panel: !draft.panel })}>
          <FileVideo size={16} />
          文案转分镜
        </Button>
        <button
          className={action}
          title="刷新视频库"
          aria-label="刷新视频库"
          disabled={busy || state.state === "starting"}
          onClick={() => retry(Date.now())}
        >
          <RefreshCw size={16} />
        </button>
        <button
          className={action}
          title={full ? "退出宽屏" : "宽屏编辑"}
          aria-label={full ? "退出宽屏" : "宽屏编辑"}
          onClick={() => expand(!full)}
        >
          {full ? <Shrink size={16} /> : <Scan size={16} />}
        </button>
      </header>
      <div className="relative min-h-0 flex-1">
        {origin ? (
          <iframe
            ref={frame}
            key={revision}
            src={origin + draft.page}
            name="zheron-video-editor"
            title="视频编辑器"
            className="h-full w-full border-0"
            referrerPolicy="no-referrer"
            sandbox="allow-same-origin allow-scripts allow-forms allow-downloads allow-modals"
            allow="fullscreen"
          />
        ) : (
          <div className="mx-auto flex h-full max-w-lg flex-col items-center justify-center gap-4 px-5 text-center">
            <Clapperboard className="size-10 text-teal-700" />
            <h2 className="text-xl font-semibold">
              {state.state === "starting"
                ? "正在准备视频工作区…"
                : state.state === "database_error"
                  ? "视频项目库暂不可用"
                  : "视频工作区暂不可用"}
            </h2>
            {state.state !== "starting" && (
              <>
                <p className="text-sm leading-6 text-slate-600">
                  {state.state === "busy"
                    ? "视频库正在被另一个知鹭实例使用。请关闭重复打开的工作台后重试。"
                    : state.state === "unavailable"
                      ? "此版本缺少视频组件，请使用完整版本的知鹭修复安装。"
                      : state.state === "database_error"
                        ? "无法读取视频库，请检查磁盘空间和目录权限。原有文件已保留。"
                        : "暂时无法打开视频库，文案草稿会保留。"}
                </p>
                <div className="flex gap-3">
                  <Button variant="outline" onClick={() => retry(Date.now())}>
                    重试
                  </Button>
                </div>
              </>
            )}
          </div>
        )}
        {draft.panel && (
          <aside
            className="absolute inset-y-0 right-0 flex w-full max-w-[440px] flex-col gap-4 overflow-y-auto border-l bg-white p-6 shadow-2xl"
            aria-label="文案转分镜"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold">文案转分镜</h2>
              <button
                aria-label="收起文案"
                disabled={busy}
                onClick={() => update({ panel: false })}
              >
                <X size={18} />
              </button>
            </div>
            <p className="text-sm leading-6 text-slate-600">
              按句子拆分旁白，生成可编辑的分镜。创建时只将以下内容写入知鹭视频库，不调用模型、不渲染或发布。
            </p>
            <label className="text-sm font-medium">
              项目名称
              <input
                className="mt-2 block w-full rounded-lg border p-2.5"
                placeholder="例如，夏季新品介绍"
                maxLength={80}
                value={draft.title}
                disabled={busy}
                onChange={(e) => update({ title: e.target.value })}
              />
            </label>
            <label className="flex min-h-44 flex-1 flex-col text-sm font-medium">
              旁白文案
              <textarea
                className="mt-2 block w-full flex-1 resize-none rounded-lg border p-3 leading-6"
                placeholder="粘贴旁白，或从员工回复、工作成果中转入。"
                value={draft.script}
                disabled={busy}
                onChange={(e) => update({ script: e.target.value })}
              />
            </label>
            {error && (
              <p role="alert" className="text-sm text-amber-800">
                {error}
              </p>
            )}
            {!origin && (
              <p className="text-sm text-slate-500">收起后草稿将保留，视频库就绪后即可创建。</p>
            )}
            {draft.project && !busy && (
              <button
                className="text-sm text-slate-600 underline"
                onClick={() => {
                  warn("");
                  update({ project: "", script: "", title: "" });
                }}
              >
                清空草稿，保留已建项目
              </button>
            )}
            {draft.project && !busy ? (
              <Button
                disabled={!origin}
                onClick={() => {
                  update({ page: "/project/" + draft.project + "/script", panel: false });
                  reload((v) => v + 1);
                }}
              >
                打开已有项目核对
              </Button>
            ) : (
              <Button
                disabled={busy || !origin || !draft.title.trim() || draft.script.trim().length < 2}
                onClick={() => void create()}
              >
                {busy ? "正在创建…" : "创建项目并导入分镜"}
              </Button>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}
