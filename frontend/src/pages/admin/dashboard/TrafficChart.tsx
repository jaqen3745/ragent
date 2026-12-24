import { useEffect, useRef, useState, type MouseEvent } from "react";

import { VIZ_COLORS } from "@/components/admin/vizTokens";

export type TrafficPoint = {
  ts: number;
  current: number;
  previous: number;
};

const CURRENT = VIZ_COLORS.accent;
const PREVIOUS = VIZ_COLORS.reference;
/** 底槽的填充要淡到网格线还透得过来，读数由上沿那条线给 */
const TROUGH_OPACITY = 0.45;
/** 值不为 0 的桶至少画这么高，不然「2 条」和「没有」看着一样 */
const MIN_BAR_HEIGHT = 1.5;
/** 左边距按最宽的刻度留 */
const MARGIN = { top: 10, right: 12, bottom: 30, left: 52 };
const MIN_HEIGHT = 140;
const TOOLTIP_WIDTH = 190;

const formatValue = (value: number) => {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return Math.round(value).toLocaleString("en-US");
  return `${Math.round(value * 10) / 10}`;
};

const formatTime = (ts: number, options: Intl.DateTimeFormatOptions) =>
  new Date(ts).toLocaleString("zh-CN", { ...options, hour12: false });

/** 从上到下的刻度，最多分四段，步长取 1、2、5 的倍数 */
const buildTicks = (max: number) => {
  const rough = Math.max(max, 1) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = ([1, 2, 5].find((n) => rough / magnitude <= n) ?? 10) * magnitude;
  const count = Math.ceil(Math.max(max, 1) / step);
  return Array.from({ length: count + 1 }, (_, index) => Number(((count - index) * step).toFixed(6)));
};

/** 只圆上面两角，圆角不超过半宽和柱高 */
const barPath = (x: number, y: number, width: number, height: number) => {
  const r = Math.min(3, width / 2, height);
  return `M${x} ${y + height} V${y + r} Q${x} ${y} ${x + r} ${y} H${x + width - r} Q${x + width} ${y} ${x + width} ${y + r} V${y + height} Z`;
};

/** 图例照抄图上的画法，由流量卡摆进读数行 */
export function TrafficLegend() {
  return (
    <div className="flex flex-wrap items-center gap-3 pb-1.5 text-xs text-[#667085]">
      <div className="inline-flex items-center gap-1.5">
        <svg width="18" height="10" viewBox="0 0 18 10" aria-hidden className="shrink-0" fill={CURRENT}>
          <rect x="1" y="3" width="4" height="7" rx="1" />
          <rect x="7" y="0.5" width="4" height="9.5" rx="1" />
          <rect x="13" y="4.5" width="4" height="5.5" rx="1" />
        </svg>
        <span>当前周期</span>
      </div>
      <div className="inline-flex items-center gap-1.5">
        <svg width="18" height="10" viewBox="0 0 18 10" aria-hidden className="shrink-0">
          <rect x="0" y="3" width="18" height="7" fill={PREVIOUS} opacity={TROUGH_OPACITY} />
          <line x1="0" y1="4" x2="18" y2="4" stroke={PREVIOUS} strokeWidth={2} />
        </svg>
        <span>上周期</span>
      </div>
    </div>
  );
}

/** 流量图：当前周期画柱，上周期画成柱后面的底槽。铺满父级，父级要是 relative 且有确定高度 */
export function TrafficChart({ points, hourly }: { points: TrafficPoint[]; hourly: boolean }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [hover, setHover] = useState<{ index: number; x: number; y: number } | null>(null);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setSize({ width: element.clientWidth, height: element.clientHeight }));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const width = Math.max(size.width, 320);
  const height = Math.max(size.height, MIN_HEIGHT);
  const innerWidth = Math.max(width - MARGIN.left - MARGIN.right, 1);
  const innerHeight = Math.max(height - MARGIN.top - MARGIN.bottom, 1);
  const right = MARGIN.left + innerWidth;
  const bottom = MARGIN.top + innerHeight;

  const ticks = buildTicks(Math.max(...points.flatMap(({ current, previous }) => [current, previous])));
  const yAt = (value: number) => bottom - (value / Math.max(ticks[0], 1)) * innerHeight;

  // 每个桶占一格，柱画在格子中间
  const band = innerWidth / points.length;
  const xAt = (index: number) => MARGIN.left + (index + 0.5) * band;
  const barWidth = Math.max(2, Math.min(band * 0.5, 44));
  const trough = points
    .map(({ previous }, index) => `${index === 0 ? "M" : "L"}${MARGIN.left + index * band} ${yAt(previous)} H${MARGIN.left + (index + 1) * band}`)
    .join(" ");

  // 从最新的一格往前按固定间隔标时间
  const labelCount = Math.max(2, Math.min(8, points.length, Math.floor(innerWidth / 60) + 1));
  const stride = Math.max(1, Math.ceil((points.length - 1) / (labelCount - 1)));
  const isLabelled = (index: number) => (points.length - 1 - index) % stride === 0;

  const handleMouseMove = (event: MouseEvent<SVGRectElement>) => {
    const rect = event.currentTarget.ownerSVGElement?.getBoundingClientRect();
    if (!rect) return;
    const x = Math.min(Math.max(event.clientX - rect.left, MARGIN.left), right);
    setHover({ index: Math.min(points.length - 1, Math.floor((x - MARGIN.left) / band)), x, y: event.clientY - rect.top });
  };

  const active = hover ? points[hover.index] : undefined;

  return (
    <div ref={containerRef} className="absolute inset-0 w-full">
      <svg width={width} height={height} className="w-full overflow-visible">
        {ticks.map((tick) => (
          <g key={tick}>
            <line x1={MARGIN.left} y1={yAt(tick)} x2={right} y2={yAt(tick)} stroke="#EEF0F4" />
            <text x={MARGIN.left - 8} y={yAt(tick) + 4} textAnchor="end" fill="#98A2B3" fontSize={12}>
              {formatValue(tick)}
            </text>
          </g>
        ))}

        <path d={`${trough} V${bottom} H${MARGIN.left} Z`} fill={PREVIOUS} opacity={TROUGH_OPACITY} />
        <path d={trough} fill="none" stroke={PREVIOUS} strokeWidth={2} />

        {points.map(({ ts, current }, index) =>
          current > 0 ? (
            <path
              key={ts}
              d={barPath(xAt(index) - barWidth / 2, yAt(current), barWidth, Math.max(bottom - yAt(current), MIN_BAR_HEIGHT))}
              fill={CURRENT}
              opacity={hover && hover.index !== index ? 0.45 : 1}
            />
          ) : null
        )}

        <line x1={MARGIN.left} y1={bottom} x2={right} y2={bottom} stroke="#E4E7EC" />
        {points.map(({ ts }, index) =>
          isLabelled(index) ? (
            <text key={ts} x={xAt(index)} y={bottom + 18} textAnchor="middle" fill="#98A2B3" fontSize={12}>
              {formatTime(ts, hourly ? { hour: "2-digit", minute: "2-digit" } : { month: "2-digit", day: "2-digit" })}
            </text>
          ) : null
        )}

        <rect
          x={MARGIN.left}
          y={MARGIN.top}
          width={innerWidth}
          height={innerHeight}
          fill="transparent"
          onMouseMove={handleMouseMove}
          onMouseLeave={() => setHover(null)}
        />
      </svg>

      {hover && active ? (
        <div
          className="pointer-events-none absolute z-10 rounded-md border border-[#EAECF0] bg-white/[0.97] px-3 py-2 text-xs text-[#667085] shadow-sm"
          style={{
            left: Math.min(Math.max(8, hover.x + 12), width - TOOLTIP_WIDTH - 8),
            top: Math.max(8, hover.y - 12),
            width: TOOLTIP_WIDTH
          }}
        >
          <div className="mb-1">
            {formatTime(active.ts, hourly
              ? { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }
              : { year: "numeric", month: "2-digit", day: "2-digit" })}
          </div>
          <div className="space-y-1">
            {[
              { name: "当前周期", value: active.current, color: CURRENT },
              { name: "上周期", value: active.previous, color: PREVIOUS }
            ].map((item) => (
              <div key={item.name} className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-[2px]" style={{ backgroundColor: item.color }} />
                  <span>{item.name}</span>
                </div>
                <span className="font-medium text-[#101828]">{formatValue(item.value)}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
