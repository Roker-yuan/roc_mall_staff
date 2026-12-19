import { exportWork } from "./exportWork";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { ShopPlatform } from "@/enums/shopSync";
import { EnterpriseRoute } from "@/enums/routes";
import { shops } from "./workItems";

type Shop = { profile_id: string; shop_name: string; platform: ShopPlatform };
const units = {
  paid_amount: "实付金额",
  order_count: "订单数",
  average_order_value: "客单价",
  successful_refund_amount: "成功退款金额",
  promotion_spend: "推广花费",
  product_transaction_amount: "商品成交额",
};
type Metric = keyof typeof units;
type Brief = {
  period: {
    start_date: string;
    end_date: string;
    shops: {
      shop_id: string;
      shop_name: string;
      platform: ShopPlatform;
      warnings: string[];
      metrics_by_report: Record<
        string,
        Partial<Record<Metric, string | number | null>> & {
          complete: boolean;
          date_basis: string;
          category?: string;
          top_products?: { product: string }[];
        }
      >;
    }[];
  };
  comparisons: {
    shop_id: string;
    kind: string;
    changes: Partial<Record<Metric, { change_percent: string | null }>>;
  }[];
};
function summary(data: Brief) {
  const { start_date, end_date } = data.period;
  const lines = [start_date + " 至 " + end_date + "（上海时间）"];
  for (const shop of data.period.shops) {
    lines.push("", shops[shop.platform] + " · " + shop.shop_name);
    for (const [kind, dataRow] of Object.entries(shop.metrics_by_report)) {
      const changes = data.comparisons.find(
        (c) => c.shop_id === shop.shop_id && c.kind === kind,
      )?.changes;
      lines.push(
        dataRow.date_basis + (dataRow.complete ? "" : " · 数据不完整，以下仅为已覆盖部分"),
      );
      for (const id of Object.keys(units) as Metric[]) {
        if (dataRow[id] == null) continue;
        const percent = changes?.[id]?.change_percent;
        const comparison =
          percent == null ? "" : "，较上期 " + (Number(percent) > 0 ? "+" : "") + percent + "%";
        lines.push(
          units[id] + "  " + dataRow[id] + (id === "order_count" ? " 单" : " 元") + comparison,
        );
      }
    }
    lines.push(...shop.warnings);
  }
  return lines.join("\n");
}
function shanghaiDate(offset: number) {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(
    new Date(Date.now() - offset * 86400000),
  );
}
export default function ShopBrief({
  query,
  onReview,
  onVideo,
}: {
  query: string;
  onReview: (text: string) => void;
  onVideo: (product: string) => void;
}) {
  const [open, toggle] = useState(false);
  const [stores, setStores] = useState<Shop[]>([]);
  const [selected, select] = useState<string[]>([]);
  const [days, setDays] = useState(1);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [products, setProducts] = useState<{ shop: string; names: string[] }[]>([]);
  const [report, setReport] = useState("");
  async function show() {
    toggle(!open);
    if (open || stores.length) return;
    setBusy(true);
    setError("");
    const rows = await Promise.allSettled(
      Object.values(ShopPlatform).map(async (platform) => {
        const data = await api.get<Shop[]>(
          "/api/enterprise/shop-sync/connections?" + query + "&platform=" + platform,
        );
        return data.map((s) => ({ ...s, platform }));
      }),
    );
    const available = rows.flatMap((r) => (r.status === "fulfilled" ? r.value : []));
    if (rows.some((r) => r.status === "rejected"))
      setError("部分店铺未加载，请在店铺管理中检查连接。");
    setStores(available);
    select(available.slice(0, 1).map((s) => s.profile_id));
    setBusy(false);
  }
  async function generate() {
    setBusy(true);
    setError("");
    setReport("");
    try {
      const reply = await api.post<Brief>("/api/enterprise/shop-sync/brief?" + query, {
        shop_ids: selected,
        start_date: shanghaiDate(days),
        end_date: shanghaiDate(1),
        compare_previous: true,
      });
      setProducts(
        reply.period.shops.map((shop) => ({
          shop: shops[shop.platform] + " · " + shop.shop_name,
          names: Array.from(
            new Set(
              Object.values(shop.metrics_by_report)
                .filter((row) => row.category === "products" || row.category === "orders")
                .flatMap((row) =>
                  (row.top_products || []).map((p) => p.product.trim()).filter(Boolean),
                ),
            ),
          ),
        })),
      );
      setReport(summary(reply));
    } catch (err) {
      setError(err instanceof Error ? err.message : "请检查已采集的报表和订阅状态。");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section>
      <h2>
        店铺经营简报
        <button disabled={busy} aria-expanded={open} onClick={() => void show()}>
          {open ? "收起" : "选择店铺 ›"}
        </button>
      </h2>
      <p className="wd-help">在本机汇总已采集的报表，按相同天数对比上一期，无需配置模型。</p>
      {open && (
        <div>
          {error && (
            <p role="alert" className="wd-warning">
              {error}
            </p>
          )}
          {stores.length > 0 ? (
            <>
              <fieldset className="flex flex-wrap gap-3" disabled={busy}>
                <legend className="mb-2 text-xs">最多选择 5 家店铺</legend>
                {stores.map((shop) => (
                  <label className="flex items-center gap-2" key={shop.profile_id}>
                    <input
                      type="checkbox"
                      checked={selected.includes(shop.profile_id)}
                      disabled={selected.length >= 5 && !selected.includes(shop.profile_id)}
                      onChange={(e) => {
                        setReport("");
                        select(
                          e.target.checked
                            ? [...selected, shop.profile_id]
                            : selected.filter((id) => id !== shop.profile_id),
                        );
                      }}
                    />
                    {shops[shop.platform]} · {shop.shop_name}
                  </label>
                ))}
              </fieldset>
              <div className="my-4 flex flex-wrap items-center gap-3">
                <select
                  aria-label="统计周期"
                  disabled={busy}
                  value={days}
                  onChange={(e) => {
                    setDays(Number(e.target.value));
                    setReport("");
                  }}
                >
                  <option value="1">昨日</option>
                  <option value="7">过去 7 天（不含今天）</option>
                  <option value="30">过去 30 天（不含今天）</option>
                </select>
                <button
                  className="wd-primary disabled:cursor-not-allowed"
                  disabled={!selected.length || busy}
                  onClick={() => void generate()}
                >
                  {busy ? "正在汇总…" : "生成简报"}
                </button>
              </div>
            </>
          ) : busy ? (
            "正在查找店铺…"
          ) : (
            <Link className="wd-action" to={EnterpriseRoute.ShopSync}>
              接入店铺并采集报表 ›
            </Link>
          )}
          {report && (
            <div className="wd-details">
              <p>{report}</p>
              {products.map(
                ({ shop, names }, index) =>
                  names.length > 0 && (
                    <div className="my-3 rounded-lg bg-white p-3" key={index}>
                      <strong>{shop} · 选择商品做视频</strong>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {names.map((name) => (
                          <button
                            className="max-w-full truncate rounded-lg border px-3 py-1.5"
                            key={name}
                            title={name}
                            onClick={() => onVideo(name)}
                          >
                            {name}
                          </button>
                        ))}
                      </div>
                    </div>
                  ),
              )}
              <button onClick={() => exportWork("经营简报", report)}>导出简报</button>
              <button onClick={() => onReview(report)}>填入交办框</button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
