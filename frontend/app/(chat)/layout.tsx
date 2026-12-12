import { Suspense } from "react";
import { ChatAppFrame } from "@/components/chat/layout/chat-app-frame";
import { getAppSession } from "@/lib/dev-session";

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<div className="flex h-dvh bg-sidebar" />}>
      <SidebarShell>{children}</SidebarShell>
    </Suspense>
  );
}

async function SidebarShell({ children }: { children: React.ReactNode }) {
  const session = await getAppSession();

  return (
    <ChatAppFrame defaultSidebarOpen={false} user={session?.user}>
      {children}
    </ChatAppFrame>
  );
}
