"use client";

import { useEffect, useRef } from "react";
import type { EChartsOption } from "echarts";
import { echarts } from "@/lib/charts/registry";

export type ChartCapture = () => string | null;

export default function EChart({
  option,
  label,
  className = "h-[320px] w-full",
  onCaptureReady,
}: {
  option: EChartsOption;
  label: string;
  className?: string;
  onCaptureReady?: (capture: ChartCapture | null) => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const onCaptureRef = useRef(onCaptureReady);

  useEffect(() => {
    onCaptureRef.current = onCaptureReady;
  }, [onCaptureReady]);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const instance = echarts.init(element);
    instance.setOption(option, true);
    onCaptureRef.current?.(() => {
      try {
        return instance.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: "#ffffff" });
      } catch {
        return null;
      }
    });
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(element);
    return () => {
      onCaptureRef.current?.(null);
      observer.disconnect();
      instance.dispose();
    };
  }, [option]);

  return <div ref={ref} role="img" aria-label={label} className={className} />;
}
