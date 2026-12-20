import { useDrafts, draftPath } from "./SessionDrafts";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import VideoBrief, { producerRole } from "./VideoBrief";
import { videoWork } from "./videoWork";
import { VideoTransfer } from "./VideoStudio";
import WorkArchive from "./WorkArchive";
import ProfitPreview from "./ProfitPreview";
import { exportWork } from "./exportWork";
import { parseBackendDateTime } from "@/lib/timezone";
import RunActions from "./RunActions";
import ShopBrief from "./ShopBrief";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  Clapperboard,
  ArrowUpRight,
  ChevronRight,
  Download,
  FileText,
  RefreshCw,
  Search,
  Star,
  X,
  Check,
  Clock3,
  CircleAlert,
} from "lucide-react";
import { api, TENANT_ID } from "@/api/client";
import { getEnterpriseAuthSession, isEnterpriseAdmin } from "@/auth";
import { employeeProfile, visibleChatEmployees } from "@/employee";
import EmployeeAvatar from "@/components/EmployeeAvatar";
import { notify } from "@/components/ui/app-toast";
import { EnterpriseRoute as R } from "@/enums/routes";
import { ShopPlatform } from "@/enums/shopSync";
import type { AgentProfileRead, ScheduledTaskRunRead } from "@/types";
import type { Subscription } from "@/lib/subscription";
import type { ShopRun } from "./shopSyncReports";
import type { useChatSession } from "./chat/useChatSession";
import { sessionHasUnreadReply } from "./chat/chatHelpers";
import { collect, group, states, shops, briefs, type WorkItem } from "./workItems";
import "./workbench.css";

type Props = {
  chat: ReturnType<typeof useChatSession>;
  start: (agent: AgentProfileRead, prompt?: string) => Promise<void>;
};
const paths: Record<string, string> = {
  [R.Tasks]: "任务中心",
  [R.Results]: "工作成果",
  [R.Messages]: "消息中心",
};
const localDate = (date: string) =>
  parseBackendDateTime(date).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
type StoreRun = ShopRun & { platform: ShopPlatform };

function stored(key: string) {
  try {
    const value = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}
async function download(item: WorkItem, query: string) {
  if (!item.file) return;
  try {
    const blob = await api.blob(item.file + "&" + query);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = (item.source + "-" + item.title).replace(/[\\/:*?"<>|]/g, "-") + item.extension;
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch {
    notify.error("下载失败，请在店铺管理中检查源文件是否仍可用。");
  }
}

export default function Workbench({ chat, start }: Props) {
  const { pathname: path, state } = useLocation();
  const home = path === R.Workspace;
  const results = path === R.Results;
  const messages = path === R.Messages;
  const navigate = useNavigate();
  const user = getEnterpriseAuthSession()?.user;
  const admin = isEnterpriseAdmin(user);
  const tenant = user?.tenant_id || TENANT_ID;
  const query = "tenant_id=" + encodeURIComponent(tenant);
  const key = "zheron.desk." + tenant + "." + user?.id;
  const [product, setProduct] = useState<string>();
  const [videoOnline, setVideoOnline] = useState(false);
  const [stars, setStars] = useState<string[]>(() => stored(key));
  const noticeKey = "zheron.notifications." + tenant + "." + user?.id;
  const [alerts, setAlerts] = useState(
    () =>
      typeof Notification !== "undefined" &&
      Notification.permission === "granted" &&
      localStorage.getItem(noticeKey) === "yes",
  );
  async function toggleAlerts() {
    try {
      if (!alerts && (await Notification.requestPermission()) !== "granted") {
        notify.info("系统未允许通知，仍会保留应用内提醒。");
        return;
      }
      localStorage.setItem(noticeKey, alerts ? "no" : "yes");
      setAlerts(!alerts);
    } catch {
      notify.error("无法更改系统通知，请检查本机设置。");
    }
  }
  const [guide, setGuide] = useState(() => !stored(key + ".guide").length);
  const [work, setWork] = useState(() => collect([], []));
  const [subscription, setSubscription] = useState<Subscription>();
  const [errors, setErrors] = useState<string[]>([]);
  const [version, refresh] = useState(0);
  const [busy, setBusy] = useState(true);
  const [sending, setSending] = useState(false);
  const [industry, setIndustry] = useState(() => stored(key + ".industry")[0] || "电商零售");
  const drafts = useDrafts();
  const [desk, update] = useState(() => drafts.desk);
  const { employee, profit, text, values, edited, linked } = desk;
  const stale = !!linked && linked !== JSON.stringify(values);
  const [pendingChange, confirm] = useState<{ description: string; apply: () => void }>();
  function patch(changes: Partial<typeof desk>) {
    drafts.desk = { ...drafts.desk, ...changes };
    update(drafts.desk);
  }
  function choose(id: string) {
    patch({ employee: id });
  }
  function fill(next: string, show = false, fromProfit = false) {
    const apply = () => {
      patch({
        text: next,
        profit: show,
        edited: false,
        linked: fromProfit ? JSON.stringify(values) : "",
      });
      composer.current?.focus();
      composer.current?.scrollIntoView?.({ block: "center" });
    };
    if (text.trim() && text !== next && (edited || (!!linked && !fromProfit))) {
      confirm({ description: "交办框中还有未发送的内容。替换后，原内容将丢失。", apply });
    } else apply();
  }
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("全部");
  const [limit, setLimit] = useState(20);
  const [expanded, expand] = useState("");
  const searchBox = useRef<HTMLInputElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const employees = visibleChatEmployees(chat.agents, user);
  const preference =
    industry === "财务服务"
      ? /财务|会计/
      : industry === "企业管理"
        ? /行政|人事|法务/
        : /运营|分析/;
  const ranked = [...employees].sort((a, b) => {
    const rank = (person: AgentProfileRead) =>
      (preference.test(person.name + employeeProfile(person).roleName) ? 100 : 0) +
      chat.sessions.filter((s) => s.agent_id === person.id).length;
    return rank(b) - rank(a);
  });
  const producer =
    employees.find((a) => a.metadata?.role_key === "short_video_producer") ??
    employees.find((a) => a.name === producerRole);
  const selected = employees.find((agent) => agent.id === employee) ?? ranked[0];

  useEffect(() => {
    setSearch("");
    setFilter(path === R.Tasks ? state?.filter || "全部" : "全部");
    setLimit(20);
    expand("");
  }, [path, state]);
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchBox.current?.focus();
      }
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    let live = true;
    let timer: number;
    async function load() {
      const failed: string[] = [];
      async function read<T>(name: string, url: string, fallback: T): Promise<T> {
        try {
          return await api.get<T>(url);
        } catch {
          failed.push(name);
          return fallback;
        }
      }
      const [scheduled, stores, plan, replies, videos] = await Promise.all([
        read<ScheduledTaskRunRead[]>(
          "定时任务",
          "/api/enterprise/scheduled-tasks/runs?" + query + "&limit=100",
          [],
        ),
        Promise.all(
          (admin ? Object.values(ShopPlatform) : []).map((platform) =>
            read<StoreRun[]>(
              shops[platform],
              "/api/enterprise/shop-sync/runs?" + query + "&platform=" + platform,
              [],
            ),
          ),
        ),
        admin
          ? read<Subscription | undefined>(
              "订阅",
              "/api/enterprise/subscription?" + query,
              undefined,
            )
          : undefined,
        read<WorkItem[]>("员工回复", "/api/chat/results?" + query, []),
        admin && !messages
          ? videoWork(tenant, controller.signal, !home).catch(() => undefined)
          : undefined,
      ]);
      if (!live) return;
      const next = collect(
        scheduled.map((run) =>
          run.user_id === user?.id ? run : { ...run, session_id: undefined },
        ),
        stores.flat(),
      );
      setVideoOnline(!!videos?.connected);
      if (videos?.partial) failed.push("部分视频");
      if (videos) {
        next.tasks.push(...videos.tasks);
        next.results.push(...videos.results);
      }
      next.results.push(
        ...replies.map((item) => ({
          ...item,
          id: "reply-" + item.id,
          source: "员工回复",
          status: "succeeded",
          href: R.Chat,
        })),
      );
      next.results.sort(
        (a, b) => parseBackendDateTime(b.time).getTime() - parseBackendDateTime(a.time).getTime(),
      );
      setWork(next);
      setSubscription(plan);
      setErrors(failed);
      setBusy(false);
      schedule(next.tasks.some((item) => group(item.status) === "进行中") ? 10000 : 60000);
    }
    function schedule(delay: number) {
      timer = window.setTimeout(refresh, delay);
    }
    function refresh() {
      if (live && !document.hidden) {
        timer = 0;
        void load();
      }
    }
    function onVisibility() {
      if (!document.hidden && timer) {
        window.clearTimeout(timer);
        timer = 0;
        refresh();
      }
    }
    document.addEventListener("visibilitychange", onVisibility);
    setBusy(true);
    void load();
    return () => {
      controller.abort();
      live = false;
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearTimeout(timer);
    };
  }, [version, admin, query, user?.id, messages, tenant, home]);

  const needle = search.trim().toLowerCase();
  const matches = (value: string) => value.toLowerCase().includes(needle);
  const sessions = chat.sessions.filter((s) =>
    matches([s.title, s.summary, employees.find((a) => a.id === s.agent_id)?.name].join(" ")),
  );
  const unread = (s: (typeof sessions)[number]) =>
    sessionHasUnreadReply(s, chat.sessionReadTimes, chat.sessionId);
  const tasks: WorkItem[] = [
    ...work.tasks,
    ...chat.sessions
      .filter((s) => !s.is_scheduled && ["running", "executing"].includes(s.status))
      .map((s) => ({
        id: "chat-" + s.id,
        title: s.title || "员工会话",
        session: s.id,
        source: "员工对话",
        href: R.Chat,
        time: s.updated_at,
        status: "running",
      })),
  ].sort((a, b) => parseBackendDateTime(b.time).getTime() - parseBackendDateTime(a.time).getTime());
  const list = (results ? work.results : tasks).filter(
    (item) =>
      matches([item.title, item.source, item.detail].join(" ")) &&
      (filter === "全部" ||
        (filter === "视频创作" || filter === "视频成片"
          ? !!item.video
          : results
            ? filter === "收藏"
              ? stars.includes(item.id)
              : filter === "采集报表"
                ? !!item.file
                : filter === "员工回复"
                  ? item.source === filter
                  : item.source === "定时任务"
            : filter === "今日完成"
              ? item.status === "succeeded" &&
                parseBackendDateTime(item.time).toDateString() === new Date().toDateString()
              : group(item.status) === filter)),
  );
  const visibleSessions = sessions.filter((s) => filter !== "未读" || unread(s));
  const now = new Date();
  const today = work.tasks.filter(
    (t) => parseBackendDateTime(t.time).toDateString() === now.toDateString(),
  );
  const handoffs = chat.handoffs.length;
  const pending = work.tasks.filter((t) => group(t.status) === "需处理");
  const running = tasks.filter((t) => group(t.status) === "进行中");
  const finished = today.filter((t) => group(t.status) === "已完成");
  const filters = messages
    ? ["全部", "未读"]
    : results
      ? ["全部", "采集报表", "任务报告", "员工回复", "收藏"]
      : ["全部", "进行中", "需处理", "今日完成", "已完成"];
  if (admin && !messages) filters.splice(1, 0, results ? "视频成片" : "视频创作");
  const needsPlan = subscription && ["expired", "unbound", "invalid"].includes(subscription.state);
  const manageGuide = (show: boolean) => {
    setGuide(show);
    try {
      localStorage.setItem(key + ".guide", JSON.stringify(show ? [] : ["done"]));
    } catch {
      /* session only */
    }
  };
  function favorite(id: string) {
    const next = stars.includes(id) ? stars.filter((item) => item !== id) : [...stars, id];
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setStars(next);
    } catch {
      notify.error("无法保存收藏，请检查本机存储空间。");
    }
  }
  async function submit(agent = selected, prompt = text.trim(), replace = false) {
    if (!agent || sending) return;
    const previous = drafts.read(draftPath(agent.id));
    if (!replace && prompt && previous && previous.trim() !== prompt.trim()) {
      confirm({
        description: agent.name + " 的新会话里已有未发送的草稿。替换后，原草稿将丢失。",
        apply: () => void submit(agent, prompt, true),
      });
      return;
    }
    setSending(true);
    try {
      await start(agent, prompt);
    } finally {
      setSending(false);
    }
  }
  function openItem(item: WorkItem) {
    if (item.video) drafts.video = { ...drafts.video, page: item.video.page, panel: false };
    if (item.session) chat.openSession(item.session);
    else navigate(item.href);
  }
  function rows(items: WorkItem[], asResult = false) {
    return items.map((item) => (
      <div key={item.id} className="wd-entry">
        <div className="wd-line">
          <button
            className="wd-body"
            aria-expanded={expanded === item.id}
            onClick={() => expand(expanded === item.id ? "" : item.id)}
          >
            <span className="wd-symbol" data-kind={asResult ? "成果" : group(item.status)}>
              {item.video ? (
                <Clapperboard />
              ) : asResult ? (
                <FileText />
              ) : group(item.status) === "需处理" ? (
                <CircleAlert />
              ) : item.status === "succeeded" ? (
                <Check />
              ) : (
                <Clock3 />
              )}
            </span>
            <span className="min-w-0">
              <b>{item.title}</b>
              <small>
                {item.source} {item.video && "· " + item.video.stage} · {localDate(item.time)}
              </small>
            </span>
          </button>
          {asResult ? (
            <>
              <button
                className="wd-icon"
                aria-label={stars.includes(item.id) ? "取消收藏" : "收藏"}
                aria-pressed={stars.includes(item.id)}
                onClick={() => favorite(item.id)}
              >
                <Star fill={stars.includes(item.id) ? "#efb33d" : "none"} />
              </button>
              {item.file && (
                <button
                  className="wd-icon"
                  aria-label="下载报表"
                  onClick={() => void download(item, query)}
                >
                  <Download />
                </button>
              )}
            </>
          ) : (
            <span className="wd-state" data-kind={group(item.status)}>
              {item.video?.stage || states[item.status] || item.status}
            </span>
          )}
          <button
            className="wd-icon"
            aria-label={"打开" + item.title}
            onClick={() => openItem(item)}
          >
            <ChevronRight />
          </button>
        </div>
        {expanded === item.id && (
          <div className="wd-details">
            {asResult && item.video?.media && (
              <video
                className="mb-3 max-h-80 w-full rounded-lg bg-black"
                aria-label={item.title}
                controls
                preload="metadata"
                crossOrigin="use-credentials"
                src={item.video.media}
              />
            )}
            <p>{item.detail || "暂无摘要，可打开原任务查看进度。"}</p>
            <button onClick={() => openItem(item)}>
              {item.video
                ? asResult || item.status === "succeeded"
                  ? "打开成片页"
                  : "继续制作"
                : item.session
                  ? "继续对话"
                  : item.href.startsWith(R.ShopSync)
                    ? "进入店铺管理"
                    : "管理定时任务"}
            </button>
            {!asResult && item.task && (
              <RunActions
                key={[item.id, item.task.status, item.status, version].join(":")}
                item={item}
                tenant={tenant}
                blocked={!!needsPlan || busy}
                reload={() => refresh((v) => v + 1)}
              />
            )}
            {asResult && !item.video && !item.file && item.detail && employees.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-2">
                <select
                  aria-label="接手员工"
                  value={selected?.id}
                  onChange={(e) => choose(e.target.value)}
                >
                  {ranked.map((agent) => (
                    <option key={agent.id} value={agent.id}>
                      {agent.name}
                    </option>
                  ))}
                </select>
                <button
                  disabled={sending}
                  onClick={() =>
                    void submit(
                      selected,
                      "请根据以下已有成果继续完善，先列出还缺少的资料。\n\n" + item.detail,
                    )
                  }
                >
                  交给员工继续处理
                </button>
              </div>
            )}
            {asResult && !item.video && !item.file && item.detail && (
              <>
                {admin && <VideoTransfer content={item.detail} title={item.title} />}
                <button onClick={() => exportWork(item.title, item.detail!)}>导出文本</button>
                <button onClick={() => exportWork(item.title, item.detail!, "md")}>
                  导出 Markdown
                </button>
              </>
            )}
          </div>
        )}
      </div>
    ));
  }
  function conversations(count: number) {
    return visibleSessions.slice(0, count).map((s) => (
      <button
        key={s.id}
        className="wd-line w-full text-left"
        onClick={() => chat.openSession(s.id)}
      >
        <span className="min-w-0 flex-1">
          <b>
            {unread(s) && <i className="mr-2 inline-block size-2 rounded-full bg-teal-600" />}
            {s.title || "新会话"}
          </b>
          <small>
            {employees.find((a) => a.id === s.agent_id)?.name || "员工会话"} ·{" "}
            {localDate(s.updated_at)}
          </small>
        </span>
        <ChevronRight />
      </button>
    ));
  }
  const empty = (
    <p className="wd-empty">
      {busy
        ? "正在读取工作记录…"
        : needle || filter !== "全部"
          ? "没有匹配的记录，试试其他条件。"
          : "暂无记录，完成任务后会在这里显示。"}
    </p>
  );
  return (
    <div className="wd">
      {admin && product !== undefined && (
        <VideoBrief
          tenant={tenant}
          product={product}
          agent={producer}
          close={() => setProduct(undefined)}
          refresh={chat.refreshAgents}
          submit={(person, prompt) => void submit(person, prompt)}
        />
      )}
      <ConfirmDialog
        open={!!pendingChange}
        title="替换未发送的草稿？"
        description={pendingChange?.description}
        confirmText="替换草稿"
        cancelText="保留原稿"
        onOpenChange={(open) => {
          if (!open) confirm(undefined);
        }}
        onConfirm={() => {
          confirm(undefined);
          pendingChange?.apply();
        }}
      />
      <header>
        <div>
          <h1>{paths[path] || "工作台"}</h1>
          <p>
            {now.toLocaleDateString("zh-CN", { month: "long", day: "numeric", weekday: "long" })}
          </p>
        </div>
        <label className="wd-search">
          <Search />
          <input
            ref={searchBox}
            type="search"
            placeholder={home ? "搜索员工、会话、任务和成果" : "搜索当前列表"}
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setLimit(20);
            }}
          />
          <kbd>Ctrl K</kbd>
        </label>
        <button
          className="wd-icon"
          title="刷新"
          aria-label="刷新"
          disabled={busy}
          onClick={() => refresh((v) => v + 1)}
        >
          <RefreshCw className={busy ? "animate-spin" : ""} />
        </button>
      </header>
      {errors.length > 0 && (
        <p className="wd-warning">
          {errors.join("、")} 暂未加载，部分记录可能缺失。
          <button onClick={() => refresh((v) => v + 1)}>重试</button>
        </p>
      )}
      {needsPlan && (
        <Link to={R.Membership} className="wd-warning">
          {subscription.state === "expired"
            ? "订阅已到期，历史成果仍可查看。购买或兑换会员后继续执行任务。"
            : subscription.state === "unbound"
              ? "新企业首次激活可体验团队版 14 天。"
              : "本机授权需要更新。"}
          <strong>前往会员中心 ›</strong>
        </Link>
      )}
      {home && !needle && (
        <>
          <div className="wd-banner" data-guide-target="desk-brief">
            <div className="wd-lead">
              <div>
                <h2>今天要交办什么？</h2>
                <p>选择员工和任务，在会话中核对后发送。</p>
              </div>
              <select
                aria-label="选择数字员工"
                value={selected?.id || ""}
                onChange={(e) => choose(e.target.value)}
              >
                {!employees.length && <option value="">请先添加员工</option>}
                {employees.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="wd-compose">
              <textarea
                ref={composer}
                aria-label="任务要求"
                value={text}
                onChange={(e) =>
                  patch({
                    text: e.target.value,
                    edited: true,
                    ...(!e.target.value.trim() ? { linked: "" } : {}),
                  })
                }
                placeholder="例如，整理昨天的订单和退款，找出需要跟进的问题…"
              />
              {selected ? (
                <button
                  className="wd-primary"
                  disabled={sending || stale}
                  onClick={() => void submit()}
                >
                  {sending ? "正在打开" : "去交办"}
                  <ArrowUpRight />
                </button>
              ) : (
                <Link className="wd-primary" to={R.Gallery}>
                  选员工
                </Link>
              )}
            </div>
            {stale && (
              <div role="alert" className="wd-warning">
                金额已变更。请重新填入测算结果，或确认继续使用原稿。
                <button onClick={() => patch({ linked: "", edited: true })}>使用原稿</button>
              </div>
            )}
            <div className="wd-chips">
              {admin && (
                <button onClick={() => setProduct("")}>
                  <Clapperboard size={14} />
                  商品短视频
                </button>
              )}
              {briefs.map(([name, brief]) => (
                <button
                  key={name}
                  aria-expanded={name === "利润测算" ? profit : undefined}
                  onClick={() => {
                    if (name === "利润测算" && (profit || text.trim())) {
                      patch({ profit: !profit });
                      return;
                    }
                    fill(
                      brief + " 请先核对可用数据，缺少资料时先向我索取，不要编造数据。",
                      name === "利润测算",
                    );
                  }}
                >
                  {name}
                </button>
              ))}
            </div>
          </div>
          {profit && (
            <ProfitPreview
              values={values}
              set={(v) => patch({ values: v })}
              review={(draft) => fill(draft, true, true)}
            />
          )}
          <div className="wd-stats" data-guide-target="desk-stats">
            {[
              ["今日完成", finished.length, R.Tasks],
              ["进行中", running.length, R.Tasks],
              ["待我回答", handoffs, R.Messages],
              ["需处理", pending.length, R.Tasks],
            ].map(([name, count, to]) => (
              <button
                key={name}
                onClick={() =>
                  name === "待我回答"
                    ? chat.openHandoffInbox()
                    : navigate(to as string, { state: { filter: name } })
                }
              >
                <span>{name}</span>
                <strong>{busy && name !== "待我回答" ? "—" : count}</strong>
              </button>
            ))}
          </div>
        </>
      )}
      {home ? (
        <div className="wd-grid">
          <div>
            <section>
              <h2>
                数字员工
                <Link to={R.Gallery}>
                  <span>员工广场 ›</span>
                </Link>
              </h2>
              <div className="wd-team">
                {ranked
                  .filter((a) => matches(a.name + employeeProfile(a).roleName))
                  .map((a) => (
                    <button key={a.id} disabled={sending} onClick={() => void submit(a, "")}>
                      <EmployeeAvatar agent={a} size={44} radius={14} />
                      <span>
                        <b>{a.name}</b>
                        <small>{employeeProfile(a).roleName}</small>
                      </span>
                    </button>
                  ))}
              </div>
              {admin && (
                <Link className="wd-action" to={R.Agents}>
                  创建或管理员工
                  <ChevronRight />
                </Link>
              )}
              {!employees.length && (
                <Link className="wd-empty" to={R.Gallery}>
                  去员工广场选择第一位员工 ›
                </Link>
              )}
            </section>
            {admin && !needle && (
              <ShopBrief
                onVideo={setProduct}
                query={query}
                onReview={(summary) => {
                  fill(
                    "请分析以下店铺汇总，区分已确认的异常和数据缺口，给出三项建议。\n" + summary,
                  );
                }}
              />
            )}
            <section>
              <h2>
                近期任务<Link to={R.Tasks}>全部任务 ›</Link>
              </h2>
              {list.length ? rows(list.slice(0, needle ? 30 : 5)) : empty}
            </section>
            <section>
              <h2>
                员工会话<Link to={R.Messages}>消息中心 ›</Link>
              </h2>
              {sessions.length ? conversations(needle ? 30 : 4) : empty}
            </section>
          </div>
          <div>
            {!needle && (
              <section>
                <h2>
                  {guide ? "开始使用" : "快捷入口"}
                  <button onClick={() => manageGuide(!guide)}>
                    {guide ? <X aria-label="收起指引" /> : "新手指引"}
                  </button>
                </h2>
                {guide && (
                  <p className="wd-help">
                    先选员工，再交办任务。没有接入店铺时，可以在会话里上传自己的表格。
                  </p>
                )}
                {guide && (
                  <label className="wd-action">
                    所在行业
                    <select
                      value={industry}
                      onChange={(e) => {
                        setIndustry(e.target.value);
                        choose("");
                        try {
                          localStorage.setItem(key + ".industry", JSON.stringify([e.target.value]));
                        } catch {
                          /* session only */
                        }
                      }}
                    >
                      <option>电商零售</option>
                      <option>财务服务</option>
                      <option>企业管理</option>
                    </select>
                  </label>
                )}
                {admin && (
                  <Link className="wd-action" to={R.Membership}>
                    {needsPlan ? "激活或续费会员" : "查看会员权益"}
                    <ChevronRight />
                  </Link>
                )}
                {chat.showModelSetupNotice &&
                  (admin ? (
                    <button className="wd-action" onClick={() => chat.setModelSetupOpen(true)}>
                      配置套餐或自备模型
                      <ChevronRight />
                    </button>
                  ) : (
                    <p className="wd-help">请联系管理员配置模型。仍可使用本机利润测算。</p>
                  ))}
                <Link className="wd-action" to={R.Gallery}>
                  选择数字员工
                  <ChevronRight />
                </Link>
                {admin && (
                  <Link className="wd-action" to={R.ShopSync}>
                    接入店铺（可选）
                    <ChevronRight />
                  </Link>
                )}
                <button
                  className="wd-action"
                  onClick={() => {
                    composer.current?.focus();
                    composer.current?.scrollIntoView?.({ block: "center" });
                  }}
                >
                  交办任务
                  <ChevronRight />
                </button>
              </section>
            )}
            <section>
              <h2>
                工作成果<Link to={R.Results}>全部成果 ›</Link>
              </h2>
              {work.results.some((x) => matches(x.title + x.source + x.detail))
                ? rows(
                    work.results
                      .filter((x) => matches(x.title + x.source + x.detail))
                      .slice(0, needle ? 30 : 5),
                    true,
                  )
                : empty}
            </section>
          </div>
        </div>
      ) : (
        <>
          <div className="wd-tabs">
            {filters.map((name) => (
              <button
                key={name}
                aria-pressed={filter === name}
                onClick={() => {
                  setFilter(name);
                  setLimit(20);
                }}
              >
                {name}
              </button>
            ))}
            {messages ? (
              <button onClick={chat.openHandoffInbox}>待我回答（{handoffs}）</button>
            ) : (
              !results && <Link to={R.ScheduledTasks}>管理定时任务 ›</Link>
            )}
          </div>
          {admin && filter.startsWith("视频") && (
            <p className="wd-help">
              {videoOnline
                ? "与视频创作中的项目和成片同步。"
                : "视频库暂不可用。"}{" "}
              <Link className="text-teal-700" to={R.Video}>
                进入视频创作 ›
              </Link>
            </p>
          )}
          {results && <WorkArchive items={list} />}
          {messages && typeof Notification !== "undefined" && (
            <button className="wd-action" onClick={() => void toggleAlerts()} aria-pressed={alerts}>
              后台定时任务消息提醒<span>{alerts ? "已开启，点击关闭" : "开启系统通知"}</span>
            </button>
          )}
          <section>
            {messages
              ? visibleSessions.length
                ? conversations(limit)
                : empty
              : list.length
                ? rows(list.slice(0, limit), results)
                : empty}
            {(messages ? visibleSessions.length : list.length) > limit && (
              <button className="wd-action" onClick={() => setLimit(limit + 20)}>
                显示更多
              </button>
            )}
          </section>
          {!messages && (
            <p className="wd-help">
              展示最近 100 次定时任务{admin ? "及各平台最近 30 次采集" : ""}。
              {results &&
                "在对话中点书签可保存员工回复，展示最近 100 条。收藏保存在本机，源记录删除后将不再显示。"}
            </p>
          )}
        </>
      )}
    </div>
  );
}
