"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import {
  Activity,
  History,
  LayoutDashboard,
  LogOut,
  Pin,
  Sparkles,
} from "lucide-react";
import { getHealth, logout } from "@/lib/api/client";
import type { LlmMode } from "@/lib/api/types";
import { useRecentSessions } from "@/lib/sessions";
import { SessionSidebar } from "@/components/layout/session-sidebar";
import { SessionDrawer } from "@/components/layout/session-drawer";

const NAV = [
  { href: "/workbench", label: "分析工作台", icon: LayoutDashboard },
  { href: "/board", label: "我的看板", icon: Pin },
  { href: "/monitor", label: "监控", icon: Activity },
];

function AppShellInner({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const router = useRouter();
  const [mode, setMode] = useState<LlmMode | null>(null);
  const [authRequired, setAuthRequired] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const isLogin = pathname === "/login";
  const isWorkbench = pathname === "/workbench";
  const activeSessionId = searchParams.get("session");
  const {
    sessions,
    loading: sessionsLoading,
    removeSession,
  } = useRecentSessions(30, isWorkbench);

  useEffect(() => {
    if (isLogin) return;
    let alive = true;
    getHealth()
      .then((health) => {
        if (alive) {
          setMode(health.llm);
          setAuthRequired(Boolean(health.auth_required));
        }
      })
      .catch(() => {
        if (alive) setMode(null);
      });
    return () => {
      alive = false;
    };
  }, [isLogin, pathname]);

  useEffect(() => {
    try {
      setCollapsed(window.localStorage.getItem("bi:sidebar-collapsed") === "1");
    } catch {
      // localStorage may be unavailable in privacy mode; keep the default.
    }
  }, []);

  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname, activeSessionId]);

  const toggleSidebar = () => {
    setCollapsed((current) => {
      const next = !current;
      try {
        window.localStorage.setItem("bi:sidebar-collapsed", next ? "1" : "0");
      } catch {
        // Ignore storage failures.
      }
      return next;
    });
  };

  const signOut = async () => {
    try {
      await logout();
    } finally {
      router.replace("/login");
    }
  };

  const handleSessionDeleted = (deletedId: string) => {
    removeSession(deletedId);
    setDrawerOpen(false);
    if (deletedId === activeSessionId) {
      router.replace("/workbench");
    }
  };

  const active = (href: string) => pathname === href || pathname.startsWith(`${href}/`);

  if (isLogin) return <>{children}</>;

  return (
    <div className="flex min-h-full flex-col">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-3 focus:py-2 focus:text-white"
      >
        跳到主要内容
      </a>

      <header className="sticky top-0 z-30 border-b border-line bg-surface/90 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-[1480px] items-center gap-3 px-4 sm:px-6">
          <Link
            href="/workbench"
            className="flex shrink-0 items-center gap-2 rounded-lg"
            aria-label="回到工作台首页"
          >
            <span
              aria-hidden
              className="relative grid h-8 w-8 place-items-center rounded-[10px] bg-ink text-[12px] font-semibold tracking-[-0.04em] text-white"
            >
              BI
              <span className="absolute -top-0.5 -right-0.5 h-2 w-2 rounded-full bg-primary ring-2 ring-surface" />
            </span>
            <span className="hidden leading-tight sm:block">
              <span className="block text-[13px] font-semibold whitespace-nowrap">
                运营对话式自助 BI
              </span>
              <span className="hidden text-[10.5px] text-muted lg:block">
                数据接入 · 提问洞察 · 结果复用
              </span>
            </span>
          </Link>

          <nav aria-label="主导航" className="ml-3 hidden items-center gap-0.5 md:flex">
            {NAV.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active(item.href) ? "page" : undefined}
                className={`rounded-[9px] px-3 py-1.5 text-[13px] font-medium transition-colors ${
                  active(item.href)
                    ? "bg-surface-muted text-ink"
                    : "text-muted hover:bg-surface-muted hover:text-ink"
                }`}
              >
                {item.label}
              </Link>
            ))}
          </nav>

          <div className="ml-auto flex items-center gap-1.5">
            {isWorkbench ? (
              <button
                type="button"
                onClick={() => setDrawerOpen(true)}
                className="inline-flex h-10 w-10 items-center justify-center rounded-[10px] text-muted transition-colors hover:bg-surface-muted hover:text-ink md:hidden"
                aria-label="打开最近对话"
              >
                <History aria-hidden className="h-4 w-4" />
              </button>
            ) : null}
            {mode ? (
              <span
                title={mode.fallback_reason ?? mode.message}
                className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium sm:inline-flex ${
                  mode.mode === "deepseek"
                    ? "border-line bg-surface text-ink-soft"
                    : "border-warning-border bg-warning-soft text-warning"
                }`}
              >
                <Sparkles aria-hidden className="h-3 w-3" />
                <span className="whitespace-nowrap">
                  {mode.mode === "deepseek" ? `DeepSeek · ${mode.model}` : "离线规则模式"}
                </span>
              </span>
            ) : null}
            {authRequired && pathname !== "/login" ? (
              <button
                type="button"
                onClick={() => void signOut()}
                className="inline-flex min-h-9 items-center gap-1 rounded-[10px] px-2 text-[12px] font-medium text-muted hover:bg-surface-muted hover:text-ink"
                aria-label="退出登录"
              >
                <LogOut aria-hidden className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">退出</span>
              </button>
            ) : null}
          </div>
        </div>
      </header>

      {isWorkbench ? (
        <div className="mx-auto flex w-full max-w-[1480px] flex-1">
          <aside
            aria-label="最近对话"
            className={`hidden shrink-0 border-r border-line bg-sidebar lg:block ${
              collapsed ? "w-[72px]" : "w-[248px]"
            }`}
          >
            <div className="sticky top-14 h-[calc(100vh-3.5rem)]">
              <SessionSidebar
                sessions={sessions}
                loading={sessionsLoading}
                activeSessionId={activeSessionId}
                collapsed={collapsed}
                onToggle={toggleSidebar}
                onSessionDeleted={handleSessionDeleted}
              />
            </div>
          </aside>
          <main
            id="main"
            className={`min-w-0 flex-1 px-4 pt-5 pb-24 sm:px-6 md:pb-10 ${
              activeSessionId ? "thread-grid" : "workbench-grid"
            }`}
          >
            {children}
          </main>
        </div>
      ) : (
        <main
          id="main"
          className="mx-auto w-full max-w-[1320px] flex-1 px-4 pt-5 pb-24 sm:px-6 md:pb-10"
        >
          {children}
        </main>
      )}

      <nav
        aria-label="移动端主导航"
        className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-3 border-t border-line bg-surface/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden"
      >
        {NAV.map((item) => {
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              aria-current={active(item.href) ? "page" : undefined}
              className={`flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] font-medium ${
                active(item.href) ? "text-ink" : "text-muted"
              }`}
            >
              <Icon aria-hidden className="h-5 w-5" />
              {item.label}
            </Link>
          );
        })}
      </nav>

      <SessionDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        sessions={sessions}
        loading={sessionsLoading}
        activeSessionId={activeSessionId}
        onSessionDeleted={handleSessionDeleted}
      />
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<div className="min-h-full" />}>
      <AppShellInner>{children}</AppShellInner>
    </Suspense>
  );
}
