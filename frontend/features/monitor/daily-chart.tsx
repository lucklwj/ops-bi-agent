"use client";

import dynamic from "next/dynamic";
import { useMemo } from "react";
import type { EChartsOption } from "echarts";
import { Skeleton } from "@/components/ui/skeleton";

const EChart = dynamic(() => import("@/components/charts/echart"), {
  ssr: false,
  loading: () => <Skeleton className="h-[240px] w-full" />,
});

export function DailyChart({
  daily,
}: {
  daily: Record<string, { turns: number; tokens_in: number; tokens_out: number }>;
}) {
  const option = useMemo<EChartsOption>(() => {
    const days = Object.keys(daily);
    return {
      grid: { left: 8, right: 16, top: 20, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis" },
      legend: { bottom: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10 },
      xAxis: {
        type: "category",
        data: days,
        axisTick: { show: false },
        axisLine: { lineStyle: { color: "#e2e8f0" } },
      },
      yAxis: { type: "value", splitLine: { lineStyle: { color: "#f1f5f9" } } },
      series: [
        {
          name: "Token 输入",
          type: "bar",
          stack: "tokens",
          data: days.map((day) => daily[day].tokens_in),
          itemStyle: { color: "#2f6fed", borderRadius: [3, 3, 0, 0] },
        },
        {
          name: "Token 输出",
          type: "bar",
          stack: "tokens",
          data: days.map((day) => daily[day].tokens_out),
          itemStyle: { color: "#14b8a6" },
        },
      ],
    };
  }, [daily]);

  if (!Object.keys(daily).length) {
    return <p className="py-8 text-center text-sm text-muted">当前时间范围内还没有每日数据</p>;
  }

  return <EChart option={option} label="每日 Token 消耗" className="h-[240px] w-full" />;
}
