export function exportWork(title: string, content: string, format: "txt" | "md" | "json" = "txt") {
  const stamp = new Date().toLocaleDateString("sv-SE");
  const name = Array.from(title.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "-").trim())
    .slice(0, 72)
    .join("");
  const link = document.createElement("a");
  const url = URL.createObjectURL(
    new Blob([format === "json" ? "" : "\uFEFF", content], {
      type:
        format === "json"
          ? "application/json"
          : format === "txt"
            ? "text/plain;charset=utf-8"
            : "text/markdown;charset=utf-8",
    }),
  );
  link.href = url;
  link.download = stamp + "-" + (name || "工作成果") + "." + format;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30000);
}
