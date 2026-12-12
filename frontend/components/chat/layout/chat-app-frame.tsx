"use client";

import dynamic from "next/dynamic";
import { usePathname } from "next/navigation";
import { Toaster } from "sonner";
import type { AppUser } from "@/lib/auth/types";

// Keep the conversation, editors, and message renderers out of the landing bundle.
const ConversationFrame = dynamic(
  () =>
    import("./conversation-frame").then((module) => module.ConversationFrame),
  {
    loading: () => (
      <div aria-busy="true" className="flex h-dvh bg-background" />
    ),
  }
);

type ChatAppFrameProps = {
  children: React.ReactNode;
  defaultSidebarOpen: boolean;
  user?: AppUser;
};

export function ChatAppFrame({
  children,
  defaultSidebarOpen,
  user,
}: ChatAppFrameProps) {
  const pathname = usePathname();
  const isConversationRoute = pathname.startsWith("/chat/");

  if (!isConversationRoute) {
    return (
      <>
        <Toaster
          position="top-center"
          theme="system"
          toastOptions={{
            className:
              "!bg-card !text-foreground !border-border/50 !shadow-[var(--shadow-float)]",
          }}
        />
        {children}
      </>
    );
  }

  return (
    <ConversationFrame defaultSidebarOpen={defaultSidebarOpen} user={user}>
      {children}
    </ConversationFrame>
  );
}
