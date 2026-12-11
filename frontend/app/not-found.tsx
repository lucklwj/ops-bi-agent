import Link from "next/link";
import { SearchX } from "lucide-react";

export default function NotFound() {
  return (
    <div className="mx-auto max-w-xl rounded-[var(--radius-card)] border border-line bg-surface p-8 text-center shadow-[var(--shadow-card)]">
      <SearchX aria-hidden className="mx-auto mb-3 h-8 w-8 text-muted" />
      <h1 className="text-lg font-semibold">页面不存在</h1>
      <p className="mt-2 text-sm text-muted">地址可能已失效，回到工作台重新开始。</p>
      <Link
        href="/workbench"
        className="mt-5 inline-flex min-h-11 items-center rounded-lg bg-primary px-4 text-sm font-semibold text-white md:min-h-9"
      >
        回到工作台
      </Link>
    </div>
  );
}
