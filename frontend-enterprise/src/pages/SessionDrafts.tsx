import { createContext, useContext, useState, type ReactNode } from "react";
import { EnterpriseRoute } from "@/enums/routes";

export const profitExample = ["10000", "5600", "480", "300", "1200"];
export function createDrafts() {
  const chats = new Map<string, string>();
  return {
    video: { title: "", script: "", panel: false, project: "", page: "/projects" },
    desk: {
      employee: "",
      profit: false,
      values: profitExample,
      text: "",
      edited: false,
      linked: "",
    },
    read: (path: string) => chats.get(path) ?? "",
    write(path: string, text: string) {
      chats.delete(path);
      if (!text) return;
      chats.set(path, text);
      if (chats.size > 30) chats.delete(chats.keys().next().value!);
    },
  };
}
export const draftPath = (agentId: string) =>
  EnterpriseRoute.Chat + "/draft/" + encodeURIComponent(agentId);
const Drafts = createContext<ReturnType<typeof createDrafts> | null>(null);

// Mounted once per authenticated workspace. Never put prompts into browser history.
export function SessionDrafts({ children }: { children: ReactNode }) {
  const [drafts] = useState(createDrafts);
  return <Drafts.Provider value={drafts}>{children}</Drafts.Provider>;
}
export function useDrafts() {
  const shared = useContext(Drafts);
  const [local] = useState(createDrafts);
  return shared ?? local;
}
