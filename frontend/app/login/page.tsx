"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { ArrowRight, KeyRound } from "lucide-react";
import { login } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import { safeNextPath } from "@/lib/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export default function LoginPage() {
  const router = useRouter();
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!code.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      await login(code.trim());
      const params = new URLSearchParams(window.location.search);
      const next = safeNextPath(params.get("next"));
      router.replace(next ?? "/workbench");
    } catch (loginError) {
      setError(normalizeError(loginError).userMessage);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="workbench-grid grid min-h-screen place-items-center px-4 py-10">
      <div className="w-full max-w-[420px]">
        <div className="mb-8 text-center">
          <span className="relative mx-auto grid h-11 w-11 place-items-center rounded-[14px] bg-ink text-[15px] font-semibold tracking-[-0.04em] text-white">
            BI
            <span className="absolute -top-0.5 -right-0.5 h-2.5 w-2.5 rounded-full bg-primary ring-2 ring-bg" />
          </span>
          <h1 className="mt-4 text-[26px] font-semibold tracking-[-0.04em] text-ink">
            运营对话式 BI
          </h1>
          <p className="mx-auto mt-2 max-w-[340px] text-[13px] leading-relaxed text-muted">
            输入管理员分配的邀请码，回到你的分析工作区。
          </p>
        </div>

        <div className="rounded-[20px] border border-line bg-surface p-6 shadow-[var(--shadow-float)]">
          <div className="mb-5 flex items-center gap-2">
            <span className="grid h-8 w-8 place-items-center rounded-[10px] bg-primary-soft text-primary">
              <KeyRound aria-hidden className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-[14px] font-semibold text-ink">邀请码登录</h2>
              <p className="text-[11.5px] text-muted">数据按邀请码隔离</p>
            </div>
          </div>
          <form onSubmit={submit} className="space-y-4">
            <div>
              <label
                htmlFor="invite-code"
                className="mb-1.5 block text-[12px] font-medium text-ink-soft"
              >
                邀请码
              </label>
              <Input
                id="invite-code"
                value={code}
                onChange={(event) => setCode(event.target.value)}
                autoComplete="one-time-code"
                placeholder="请输入邀请码"
                disabled={busy}
                required
              />
            </div>
            {error ? (
              <p role="alert" className="text-[12.5px] text-danger">
                {error}
              </p>
            ) : null}
            <Button
              type="submit"
              variant="primary"
              className="w-full"
              disabled={busy || !code.trim()}
            >
              {busy ? "正在登录…" : "登录"}
              {!busy ? <ArrowRight aria-hidden className="h-3.5 w-3.5" /> : null}
            </Button>
          </form>
          <p className="mt-5 text-center text-[11.5px] text-faint">
            本地开发默认无需登录；生产环境由管理员发放邀请码。
          </p>
        </div>
      </div>
    </div>
  );
}
