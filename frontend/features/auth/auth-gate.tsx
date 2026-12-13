"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getMe } from "@/lib/api/client";
import { AppError } from "@/lib/api/errors";
import { safeNextPath } from "@/lib/auth";
import { Skeleton } from "@/components/ui/skeleton";

export function AuthGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [ready, setReady] = useState(pathname === "/login");

  useEffect(() => {
    if (pathname === "/login") {
      setReady(true);
      return;
    }
    let alive = true;
    getMe()
      .then(() => {
        if (alive) setReady(true);
      })
      .catch((error) => {
        if (!alive) return;
        if (error instanceof AppError && error.status === 401) {
          const next = safeNextPath(`${window.location.pathname}${window.location.search}`);
          router.replace(`/login?next=${encodeURIComponent(next ?? "/workbench")}`);
          return;
        }
        setReady(true);
      });
    return () => {
      alive = false;
    };
  }, [pathname, router]);

  if (!ready) {
    return (
      <div className="space-y-3" aria-busy="true" aria-live="polite">
        <span className="sr-only">正在检查登录状态</span>
        <Skeleton className="h-8 w-56" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }
  return <>{children}</>;
}
