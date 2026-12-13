"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Activity, LayoutDashboard, LogOut, Pin, Sparkles } from "lucide-react";
import { getHealth, getMe, logout } from "@/lib/api/client";
import type { AuthUser, LlmMode } from "@/lib/api/types";

const NAV = [
  { href: "/workbench", label: "分析工作台", icon: LayoutDashboard },
  { href: "/board", label: "我的看板", icon: Pin },
  { href: "/monitor", label: "监控", icon: Activity },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [mode, setMode] = useState<LlmMode | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authRequired, setAuthRequired] = useState(false);

  useEffect(() => {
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
    getMe()
      .then((me) => {
        if (alive) setUser(me);
      })
      .catch(() => {
        if (alive) setUser(null);
      });
    return () => {
      alive = false;
    };
  }, [pathname]);

  const signOut = async () => {
    try {
      await logout();
    } finally {
      setUser(null);
      router.replace("/login");
    }
  };

  const active = (href: string) => pathname === href || pathname.startsWith(`${href}/`);

  return (
    <div className="flex min-h-full flex-col">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-3 focus:py-2 focus:text-white"
      >
        跳到主要内容
      </a>
      <header className="sticky top-0 z-20 border-b border-line bg-white/85 backdrop-blur">
        <div className="mx-auto flex h-[60px] max-w-[1440px] items-center gap-4 px-4 sm:px-6">
          <Link href="/workbench" className="flex items-center gap-2 rounded-lg" aria-label="回到工作台首页">
            <span
              aria-hidden
              className="grid h-8 w-8 place-items-center rounded-[10px] bg-gradient-to-br from-primary to-success text-[13px] font-bold text-white"
            >
              BI
            </span>
            <span className="leading-tight">
              <span className="block text-[13px] font-bold whitespace-nowrap sm:text-[14px]">
                运营对话式自助 BI
              </span>
              <span className="hidden text-[11px] text-muted sm:block">数据接入 · 提问洞察 · 结果复用</span>
            </span>
          </Link>

          <nav aria-label="主导航" className="ml-2 hidden gap-1 rounded-[10px] bg-surface-muted p-1 md:flex">
            {NAV.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active(item.href) ? "page" : undefined}
                className={`rounded-lg px-3.5 py-1.5 text-[13px] font-semibold transition-colors ${
                  active(item.href) ? "bg-surface text-ink shadow-sm" : "text-muted hover:text-ink"
                }`}
              >
                {item.label}
              </Link>
            ))}
          </nav>

          <div className="ml-auto flex items-center gap-2">
            {authRequired && user && pathname !== "/login" ? (
              <button
                type="button"
                onClick={() => void signOut()}
                className="inline-flex min-h-9 items-center gap-1 rounded-lg px-2 text-[12px] font-semibold text-muted hover:text-ink"
                aria-label="退出登录"
              >
                <LogOut aria-hidden className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">退出</span>
              </button>
            ) : null}
            {mode ? (
              <span
                title={mode.fallback_reason ?? mode.message}
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11.5px] font-semibold ${
                  mode.mode === "deepseek"
                    ? "bg-primary-soft text-primary"
                    : "bg-warning-soft text-warning"
                }`}
              >
                <Sparkles aria-hidden className="h-3 w-3" />
                <span className="hidden whitespace-nowrap sm:inline">
                  {mode.mode === "deepseek" ? `DeepSeek · ${mode.model}` : "离线规则模式"}
                </span>
                <span className="whitespace-nowrap sm:hidden">
                  {mode.mode === "deepseek" ? "DeepSeek" : "离线"}
                </span>
              </span>
            ) : null}
          </div>
        </div>
      </header>

      <main id="main" className="mx-auto w-full max-w-[1440px] flex-1 px-4 pt-5 pb-24 sm:px-6 md:pb-12">
        {children}
      </main>

      <nav
        aria-label="移动端主导航"
        className="fixed inset-x-0 bottom-0 z-20 grid grid-cols-3 border-t border-line bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden"
      >
        {NAV.map((item) => {
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              aria-current={active(item.href) ? "page" : undefined}
              className={`flex min-h-14 flex-col items-center justify-center gap-0.5 text-[11px] font-semibold ${
                active(item.href) ? "text-primary" : "text-muted"
              }`}
            >
              <Icon aria-hidden className="h-5 w-5" />
              {item.label}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
