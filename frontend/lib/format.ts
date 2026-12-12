const numberFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

export function formatValue(value: unknown, kind?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  const number = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(number)) return String(value);
  switch (kind) {
    case "percent":
      return `${(number * 100).toFixed(1)}%`;
    case "currency":
      return Math.abs(number) >= 100 ? numberFormat.format(Math.round(number)) : number.toFixed(2);
    case "integer":
      return numberFormat.format(Math.round(number));
    case "number":
      return numberFormat.format(number);
    default:
      return String(value);
  }
}

export function formatAxis(value: unknown, kind?: string): string {
  if (value === null || value === undefined) return "";
  const number = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(number)) return String(value);
  if (kind === "percent") return `${(number * 100).toFixed(0)}%`;
  const abs = Math.abs(number);
  if (abs >= 100_000_000) return `${(number / 100_000_000).toFixed(1)}亿`;
  if (abs >= 10_000) return `${(number / 10_000).toFixed(1)}万`;
  if (abs >= 1_000) return numberFormat.format(Math.round(number));
  return number.toFixed(abs < 1 ? 2 : 0);
}

export type TimeGrain = "day" | "week" | "month" | "quarter" | "year";

interface DateParts {
  year: number;
  month: number;
  day: number;
}

function dateParts(value: unknown): DateParts | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value ?? ""));
  if (!match) return null;
  return { year: Number(match[1]), month: Number(match[2]), day: Number(match[3]) };
}

const pad = (value: number) => String(value).padStart(2, "0");

/** Axis label for a period value, honouring the query grain (day/week/month/quarter/year). */
export function formatPeriod(value: unknown, grain: TimeGrain, sameYear: boolean): string {
  const parts = dateParts(value);
  if (!parts) return String(value ?? "");
  switch (grain) {
    case "day":
    case "week":
      return sameYear
        ? `${parts.month}/${parts.day}`
        : `${String(parts.year).slice(2)}/${parts.month}/${parts.day}`;
    case "year":
      return String(parts.year);
    case "quarter":
      return `${parts.year} Q${Math.ceil(parts.month / 3)}`;
    case "month":
    default:
      return sameYear ? `${parts.month}月` : `${String(parts.year).slice(2)}-${pad(parts.month)}`;
  }
}

/** Full precision for tooltips, where axis brevity is not needed. */
export function formatPeriodFull(value: unknown, grain: TimeGrain): string {
  const parts = dateParts(value);
  if (!parts) return String(value ?? "");
  if (grain === "year") return String(parts.year);
  if (grain === "quarter") return `${parts.year} Q${Math.ceil(parts.month / 3)}`;
  const monthDay = `${pad(parts.month)}`;
  if (grain === "month") return `${parts.year}-${monthDay}`;
  return `${parts.year}-${monthDay}-${pad(parts.day)}`;
}

/** Keep chart labels from flattening day/week/year data into a single "11月". */
export function formatTimeLabel(value: unknown): string {
  const text = String(value ?? "");
  if (/^\d{4}-\d{2}-\d{2}/.test(text)) return text.slice(0, 7);
  return text;
}

export function escapeHtml(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, (char) => {
    switch (char) {
      case "&":
        return "&amp;";
      case "<":
        return "&lt;";
      case ">":
        return "&gt;";
      case '"':
        return "&quot;";
      default:
        return "&#39;";
    }
  });
}

export function compactTokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(value);
}

export function relativeTime(iso: string): string {
  if (!iso) return "";
  let stamp = new Date(iso).getTime();
  if (Number.isNaN(stamp)) stamp = new Date(`${iso.replace(" ", "T")}Z`).getTime();
  if (Number.isNaN(stamp)) return iso.slice(0, 19).replace("T", " ");
  const diff = Date.now() - stamp;
  if (diff < 0) return "刚刚";
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 2_592_000_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  return iso.slice(0, 10);
}
