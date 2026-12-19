import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import { EnterpriseRoute } from "@/enums/routes";
import type { Subscription } from "@/lib/subscription";
import type { ModelConfigRead } from "@/types";

type Props = {
  tenantId: string;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  onConfigured: (model: ModelConfigRead) => void;
};

export default function PlanModelSetup({ tenantId, busy, setBusy, onConfigured }: Props) {
  const [state, setState] = useState<Subscription["state"] | "error">();
  const [model, setModel] = useState<ModelConfigRead>();
  const [error, setError] = useState("");
  const [version, refresh] = useState(0);
  const query = "tenant_id=" + encodeURIComponent(tenantId);
  const base = "/api/enterprise/model-configs";
  useEffect(() => {
    let current = true;
    setState(undefined);
    setError("");
    setModel(undefined);
    api
      .get<Subscription>("/api/enterprise/subscription?" + query)
      .then((data) => {
        if (current) setState(data.state || "error");
      })
      .catch(() => {
        if (current) setState("error");
      });
    return () => {
      current = false;
    };
  }, [query, version]);

  async function sync() {
    if (busy || state !== "active") return;
    setBusy(true);
    setError("");
    try {
      const next = await api.post<ModelConfigRead>(base + "/relay?" + query);
      if (
        next.tenant_id !== tenantId ||
        next.provider !== "zheron_relay" ||
        !next.id ||
        !next.model ||
        !next.base_url
      )
        throw new Error();
      setModel(next);
    } catch {
      setModel(undefined);
      setError("未能同步套餐模型。请确认已为企业分配模型，并检查本机授权和网络。");
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    if (busy || !model) return;
    setBusy(true);
    setError("");
    try {
      const result = await api.post<{ success: boolean; model?: ModelConfigRead }>(
        base + "/" + encodeURIComponent(model.id) + "/test?" + query + "&activate_if_initial=true",
      );
      const verified = result.model;
      if (
        !result.success ||
        !verified?.enabled ||
        verified.trust_status !== "verified" ||
        verified.id !== model.id ||
        verified.tenant_id !== tenantId ||
        verified.model !== model.model ||
        verified.base_url !== model.base_url ||
        verified.provider !== model.provider
      ) {
        setError("未确认模型已启用。请检查套餐额度和模型配置，重新同步后再试。");
        return;
      }
      onConfigured(verified);
    } catch {
      setError("测试未完成，请检查网络与授权。重试可能再次消耗额度。");
    } finally {
      setBusy(false);
    }
  }

  const tips = {
    unbound: "请先激活本机，再同步企业分配的模型。",
    expired: "订阅已到期。续费或兑换会员后可重新同步套餐模型。",
    invalid: "本机授权需要更新，请前往会员中心重新验证。",
    disabled: "此工作区未连接订阅服务，可切换到自备模型。",
    error: "暂时无法读取订阅，请检查连接后重试。",
  };
  return (
    <div className="grid gap-3 rounded-xl bg-[#f2f7f6] p-4 text-sm text-[#294849]">
      {!state ? (
        <p role="status">正在核对本机授权…</p>
      ) : state !== "active" ? (
        <>
          <p>{tips[state]}</p>
          {state !== "disabled" && (
            <div className="flex items-center gap-4">
              <Link className="text-teal-800 underline" to={EnterpriseRoute.Membership}>
                前往会员中心
              </Link>
              <button type="button" onClick={() => refresh((v) => v + 1)}>
                重新检查
              </button>
            </div>
          )}
        </>
      ) : !model ? (
        <>
          <p>
            如果企业已分配套餐模型，可以直接同步，无需填写 API
            Key。同步后请核对服务地址，再决定是否测试。
          </p>
          <Button type="button" disabled={busy} onClick={() => void sync()}>
            {busy ? "正在同步…" : "同步套餐模型"}
          </Button>
        </>
      ) : (
        <>
          <strong className="break-all">{model.name}</strong>
          <p className="break-all">{model.base_url}</p>
          <p>
            测试会向上述服务发送测试请求并消耗额度，不会发送当前草稿。启用后，使用该模型的对话和资料会发往此地址。
          </p>
          <div className="flex items-center justify-end gap-3">
            <button type="button" disabled={busy} onClick={() => void sync()}>
              重新同步
            </button>
            <Button type="button" disabled={busy} onClick={() => void verify()}>
              {busy ? "正在测试…" : "测试并启用"}
            </Button>
          </div>
        </>
      )}
      {error && (
        <p className="text-red-700" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
