"use client";

import { Suspense } from "react";
import { Toaster } from "sonner";
import { AppSidebar } from "@/components/chat/app-sidebar";
import { DataStreamProvider } from "@/components/chat/data-stream-provider";
import { ChatShell } from "@/components/chat/shell";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { ActiveChatProvider } from "@/hooks/use-active-chat";
import type { AppUser } from "@/lib/auth/types";

type ConversationFrameProps = {
  children: React.ReactNode;
  defaultSidebarOpen: boolean;
  user?: AppUser;
};

export function ConversationFrame({
  children,
  defaultSidebarOpen,
  user,
}: ConversationFrameProps) {
  return (
    <DataStreamProvider>
      <SidebarProvider defaultOpen={defaultSidebarOpen}>
        <AppSidebar user={user} />
        <SidebarInset>
          <Toaster
            position="top-center"
            theme="system"
            toastOptions={{
              className:
                "!bg-card !text-foreground !border-border/50 !shadow-[var(--shadow-float)]",
            }}
          />
          <Suspense fallback={<div className="flex h-dvh" />}>
            <ActiveChatProvider>
              <ChatShell />
            </ActiveChatProvider>
          </Suspense>
          {children}
        </SidebarInset>
      </SidebarProvider>
    </DataStreamProvider>
  );
}
