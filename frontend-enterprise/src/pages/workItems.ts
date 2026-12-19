import { parseBackendDateTime } from "@/lib/timezone";
import type { ScheduledTaskRunRead } from "@/types";
import { ShopPlatform } from "@/enums/shopSync";
import { reportName, type ShopRun } from "./shopSyncReports";
import { EnterpriseRoute as R } from "@/enums/routes";

export const shops = { tmall: "天猫", douyin: "抖音", jd: "京东", pinduoduo: "拼多多" };
export type WorkItem = {
  id: string;
  title: string;
  time: string;
  source: string;
  status: string;
  detail?: string;
  task?: { id: string; status: string };
  session?: string;
  href: string;
  video?: {page:string;stage:string;media?:string};
  file?: string;
  extension?: string;
};
export const states: Record<string, string> = {
  editing: "待编辑",
  queued: "排队中",
  running: "执行中",
  failed: "执行失败",
  skipped: "已跳过",
  succeeded: "已完成",
  waiting_export_password: "需导出密码",
  waiting_login: "需登录",
  waiting_platform_download: "等待下载",
};
export function group(status: string) {
  if (status === "editing") return "待编辑";
  if (status === "succeeded") return "已完成";
  return ["running", "queued", "waiting_platform_download"].includes(status) ? "进行中" : "需处理";
}
export function collect(
  runs: ScheduledTaskRunRead[],
  reports: (ShopRun & { platform: ShopPlatform; shop_name?: string })[],
) {
  // The API returns newest first. Historical runs must not offer a second retry.
  const seen = new Set<string>();
  const tasks: WorkItem[] = runs.map((run) => {
    const latest = !seen.has(run.scheduled_task_id);
    seen.add(run.scheduled_task_id);
    return {
      task:
        latest && run.task_status && run.scheduled_task_id
          ? { id: run.scheduled_task_id, status: run.task_status }
          : undefined,
      id: "run-" + run.id,
      title: run.task_title || "定时任务",
      time: run.finished_at || run.created_at,
      status: run.status,
      source: "定时任务",
      detail: run.result_summary || run.error,
      session: run.session_id,
      href: R.ScheduledTasks,
    };
  });
  const results = tasks.filter(
    (item) => item.status === "succeeded" && (item.detail || item.session),
  );
  for (const run of reports) {
    const item = {
      id: "shop-" + run.id,
      title: run.current_report_kind
        ? reportName(run.current_report_kind, run.platform)
        : "店铺数据采集",
      source: [shops[run.platform], run.shop_name].filter(Boolean).join(" · "),
      status: run.status,
      time: run.created_at || "",
      detail: run.error || run.start_date + " 至 " + run.end_date,
      href:
        R.ShopSync +
        "?platform=" +
        run.platform +
        "&store=" +
        encodeURIComponent(run.connection_id),
    };
    tasks.push(item);
    for (const report of run.reports)
      results.push({
        ...item,
        id: item.id + "-" + report.kind,
        status: "succeeded",
        title:
          reportName(report.kind, run.platform) + " · " + run.start_date + " 至 " + run.end_date,
        detail: report.row_count.toLocaleString() + " 行数据",
        extension: report.extension,
        file:
          "/api/enterprise/shop-sync/runs/" +
          encodeURIComponent(run.id) +
          "/reports/" +
          report.kind +
          "?platform=" +
          run.platform,
      });
  }
  const recent = (a: WorkItem, b: WorkItem) =>
    parseBackendDateTime(b.time).getTime() - parseBackendDateTime(a.time).getTime();
  return { tasks: tasks.sort(recent), results: results.sort(recent) };
}
export const briefs = [
  [
    "经营日报",
    "请分析昨天的店铺经营情况，对比前七天的日均销售额、订单量、退款率，列出三项优先行动。",
  ],
  [
    "商品诊断",
    "找出近七天流量或转化率下降最明显的商品，区分访客量、价格和库存影响，给出优化建议。",
  ],
  ["利润测算", "按商品计算实收、采购、运费、平台费和推广费用，标明利润率和亏损项目。"],
  ["库存预警", "按近七天销量和可用库存估算可售天数，按缺货风险排列补货清单。"],
  ["多店对比", "按店铺对比上周成交额、净销售额和退货率，列出差距最大的指标与原因。"],
  ["竞品监测", "根据我提供的竞品清单，比较售价、销量和优惠，整理价格变动及需要关注的商品。"],
  ["商品文案", "请根据产品资料和目标人群，拟定三版商品标题与卖点，避免无依据的功效和绝对化表述。"],
  ["客服复盘", "将脱敏客服记录按咨询原因归类，列出高频问题、未解决事项及推荐回复。"],
  [
    "上架检查",
    "对照我提供的平台规则和新品资料，检查标题、属性、价格、库存、物流和图片，列出上架前待办。",
  ],
  ["周报", "汇总上周的店铺表现，和前一周对比，说明异常与原因，制定下周行动计划。"],
];
