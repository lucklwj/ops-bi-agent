"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { KeyRound } from "lucide-react";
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
    <div className="mx-auto mt-10 w-full max-w-md rounded-2xl border border-line bg-surface p-6 shadow-sm">
      <div className="mb-5 flex items-center gap-2">
        <span className="grid h-9 w-9 place-items-center rounded-xl bg-primary-soft text-primary">
          <KeyRound aria-hidden className="h-4 w-4" />
        </span>
        <div>
          <h1 className="text-lg font-bold text-ink">登录运营 BI</h1>
          <p className="text-xs text-muted">输入管理员分配的邀请码，数据按邀请码隔离。</p>
        </div>
      </div>
      <form onSubmit={submit} className="space-y-4">
        <div>
          <label htmlFor="invite-code" className="mb-1 block text-xs font-semibold text-ink-soft">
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
          <p role="alert" className="text-sm text-warning">
            {error}
          </p>
        ) : null}
        <Button type="submit" className="w-full" disabled={busy || !code.trim()}>
          {busy ? "正在登录…" : "登录"}
        </Button>
      </form>
    </div>
  );
}
