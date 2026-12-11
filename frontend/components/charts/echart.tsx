"use client";

import { useEffect, useRef } from "react";
import type { EChartsOption } from "echarts";
import { echarts } from "@/lib/charts/registry";

export default function EChart({
  option,
  label,
  className = "h-[320px] w-full",
}: {
  option: EChartsOption;
  label: string;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const instance = echarts.init(element);
    instance.setOption(option, true);
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(element);
    return () => {
      observer.disconnect();
      instance.dispose();
    };
  }, [option]);

  return <div ref={ref} role="img" aria-label={label} className={className} />;
}
