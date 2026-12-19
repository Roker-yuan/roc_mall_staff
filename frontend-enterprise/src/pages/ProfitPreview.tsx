import { profitExample as example } from "./SessionDrafts";
import { exportWork } from "./exportWork";

const fields = ["实收金额", "采购成本", "运费", "平台费", "推广费用"];
export default function ProfitPreview({
  review,
  values,
  set,
}: {
  review: (draft: string) => void;
  values: string[];
  set: (v: string[]) => void;
}) {
  const sample = values.every((v, i) => v === example[i]);
  const valid = values.every((v) => /^\d{1,10}(\.\d{1,2})?$/.test(v));
  const cents = values.map((v) => Math.round(Number(v) * 100));
  const [income, ...expenses] = cents;
  const profit = income - expenses.reduce((sum, v) => sum + v, 0);
  const money = (v: number) => (v / 100).toFixed(2) + " 元";
  const margin = income ? ((profit / income) * 100).toFixed(2) + "%" : "实收为零，无法计算";
  const title = sample ? "利润测算（示例数据）" : "利润测算（手动输入，初始值为示例）";
  const result = [
    title,
    ...fields.map((field, i) => field + "  " + money(cents[i])),
    "预估利润  " + money(profit),
    "预估利润率  " + margin,
    "仅扣除上述四项成本，未计其他支出。",
  ].join("\n");
  return (
    <div className="wd-details mt-3">
      <h2>
        本机利润测算<button onClick={() => set(example)}>恢复示例</button>
      </h2>
      <p className="wd-help">
        初始金额为示例。请按同一周期填写全部金额（元），没有支出填 0。仅在本机计算，不调用模型。
      </p>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        {fields.map((name, i) => (
          <label key={name}>
            {name}
            <input
              className="mt-1 block w-full rounded-md border bg-white px-2 py-1.5"
              inputMode="decimal"
              value={values[i]}
              onChange={(e) => set(values.map((v, j) => (i === j ? e.target.value : v)))}
            />
          </label>
        ))}
      </div>
      <div className="mt-4" aria-live="polite">
        {valid ? (
          <>
            <b>
              {sample ? "示例 · " : ""}预估利润 {money(profit)}
            </b>
            　预估利润率 {margin}
            <small className="block">仅扣除上述四项成本，未计其他支出。</small>
          </>
        ) : (
          "请填写非负金额，整数最多 10 位，小数最多 2 位。"
        )}
      </div>
      <button disabled={!valid} onClick={() => exportWork(title, result)}>
        导出测算结果
      </button>
      <button
        disabled={!valid}
        onClick={() => review("请复核以下测算，说明还缺哪些成本，提出三项改善建议。\n" + result)}
      >
        填入交办框
      </button>
    </div>
  );
}
