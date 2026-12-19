import { useState } from "react";
import { api } from "@/api/client";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { notify } from "@/components/ui/app-toast";
import type { ScheduledTaskRunRead } from "@/types";
import type { WorkItem } from "./workItems";

type Action = "暂停计划" | "恢复计划" | "重新执行";
const hints = {
  暂停计划: "只暂停后续自动执行，已经开始的工作会继续。",
  恢复计划: "恢复后将按当前计划自动执行，请确认执行时间和内容。",
  重新执行:
    "将按当前任务配置重新执行一次，可能消耗模型额度。请先核对上次已完成的操作，避免重复提交。",
};

export default function RunActions({
  item,
  tenant,
  reload,
  blocked,
}: {
  item: WorkItem;
  tenant: string;
  reload: () => void;
  blocked: boolean;
}) {
  const [action, select] = useState<Action>();
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const task = item.task;
  if (!task || task.status === "archived") return null;
  const toggle =
    task.status === "active" ? "暂停计划" : task.status === "paused" ? "恢复计划" : null;
  const retry = !blocked && (item.status === "failed" || item.status === "skipped");
  if (!toggle && !retry) return null;
  const url = "/api/enterprise/scheduled-tasks/" + encodeURIComponent(task.id);
  async function apply() {
    if (busy || !action || done) return;
    setBusy(true);
    try {
      if (action === "重新执行") {
        const result = await api.post<ScheduledTaskRunRead>(
          url + "/run-now?tenant_id=" + encodeURIComponent(tenant),
        );
        if (result.status === "skipped" || result.status === "failed")
          notify.warning(result.error || "任务未能执行，请查看最新记录");
        else
          notify.success(
            result.status === "succeeded" ? "任务已完成" : "已提交，请查看最新执行进度",
          );
      } else {
        await api.put(url, {
          tenant_id: tenant,
          status: action === "暂停计划" ? "paused" : "active",
        });
        notify.success(action === "暂停计划" ? "后续计划已暂停" : "计划已恢复");
      }
      setDone(true);
      reload();
    } catch (error) {
      notify.error(error instanceof Error ? error.message : "操作未确认，请刷新任务状态后再试");
      reload();
    } finally {
      setBusy(false);
      select(undefined);
    }
  }
  return (
    <>
      {toggle && (!blocked || toggle === "暂停计划") && (
        <button disabled={busy || done} onClick={() => select(toggle)}>
          {toggle}
        </button>
      )}
      {retry && (
        <button disabled={busy || done} onClick={() => select("重新执行")}>
          重新执行
        </button>
      )}
      <ConfirmDialog
        open={!!action}
        title={action + "「" + item.title + "」？"}
        description={action && hints[action]}
        confirmText={"确认" + action}
        cancelText="取消"
        loading={busy}
        destructive={false}
        onConfirm={() => void apply()}
        onOpenChange={(open) => {
          if (!open) select(undefined);
        }}
      />
    </>
  );
}
