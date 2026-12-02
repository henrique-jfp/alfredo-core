import React from 'react';
import { type LucideIcon } from 'lucide-react';
import { cn } from '../../lib/utils';

type Tone = 'brass' | 'success' | 'info' | 'warning' | 'danger';

const toneStyles: Record<Tone, { ring: string; bg: string; text: string; glow: string }> = {
  brass: {
    ring: 'border-brass-400/25',
    bg: 'bg-brass-500/12',
    text: 'text-brass-300',
    glow: 'shadow-[0_0_20px_rgba(212,162,78,0.14)]',
  },
  success: {
    ring: 'border-emerald-500/25',
    bg: 'bg-emerald-500/10',
    text: 'text-emerald-300',
    glow: 'shadow-[0_0_20px_rgba(52,211,153,0.12)]',
  },
  info: {
    ring: 'border-sky-500/25',
    bg: 'bg-sky-500/10',
    text: 'text-sky-300',
    glow: 'shadow-[0_0_20px_rgba(56,189,248,0.12)]',
  },
  warning: {
    ring: 'border-amber-500/25',
    bg: 'bg-amber-500/10',
    text: 'text-amber-300',
    glow: 'shadow-[0_0_20px_rgba(251,191,36,0.12)]',
  },
  danger: {
    ring: 'border-rose-500/25',
    bg: 'bg-rose-500/10',
    text: 'text-rose-300',
    glow: 'shadow-[0_0_20px_rgba(251,113,133,0.12)]',
  },
};

export function SectionHeading({
  eyebrow,
  title,
  subtitle,
  action,
  className,
}: {
  eyebrow?: string;
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('flex flex-wrap items-end justify-between gap-3', className)}>
      <div className="min-w-0">
        {eyebrow && (
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-[0.2em] text-brass-400/75">
            {eyebrow}
          </div>
        )}
        <h2 className="text-base md:text-lg font-semibold tracking-tight text-[color:var(--text-primary)]">
          {title}
        </h2>
        {subtitle && (
          <p className="mt-0.5 text-[12.5px] leading-relaxed text-[color:var(--text-tertiary)]">
            {subtitle}
          </p>
        )}
      </div>
      {action}
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  tone = 'brass',
  className,
}: {
  icon: LucideIcon;
  title: string;
  description: string;
  action?: React.ReactNode;
  tone?: Tone;
  className?: string;
}) {
  const styles = toneStyles[tone];

  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center rounded-2xl border border-white/[0.06] bg-black/20 px-5 py-8 text-center gap-3',
        className
      )}
    >
      <div className={cn('flex h-12 w-12 items-center justify-center rounded-2xl border', styles.ring, styles.bg, styles.text, styles.glow)}>
        <Icon className="h-5 w-5" />
      </div>
      <div className="max-w-sm">
        <h3 className="text-[14.5px] font-semibold text-[color:var(--text-primary)]">{title}</h3>
        <p className="mt-1 text-[12.5px] leading-relaxed text-[color:var(--text-tertiary)]">{description}</p>
      </div>
      {action}
    </div>
  );
}

export function MetricCard({
  icon: Icon,
  label,
  value,
  detail,
  tone = 'brass',
  className,
}: {
  icon: LucideIcon;
  label: string;
  value: React.ReactNode;
  detail?: React.ReactNode;
  tone?: Tone;
  sparkline?: number[];
  className?: string;
}) {
  const styles = toneStyles[tone];

  return (
    <div className={cn('alfredo-card flex items-center gap-3 p-3.5 md:p-4', className)}>
      <div className={cn('flex h-9 w-9 md:h-10 md:w-10 shrink-0 items-center justify-center rounded-xl border', styles.ring, styles.bg, styles.text)}>
        <Icon className="h-4 w-4" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-[10px] font-semibold uppercase tracking-[0.15em] text-[color:var(--text-tertiary)]">
          {label}
        </div>
        <div className="mt-0.5 truncate text-xl md:text-2xl font-semibold tracking-tight text-[color:var(--text-primary)] leading-tight tabular-nums">
          {value}
        </div>
        {detail && (
          <div className="mt-0.5 truncate text-[11px] text-[color:var(--text-tertiary)]">{detail}</div>
        )}
      </div>
    </div>
  );
}

export function StatusPulse({
  label,
  tone = 'success',
  icon: Icon,
  className,
}: {
  label: string;
  tone?: Tone;
  icon?: LucideIcon;
  className?: string;
}) {
  const styles = toneStyles[tone];

  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium', styles.bg, styles.text, styles.ring, className)}>
      <span className={cn('relative flex h-1.5 w-1.5', tone === 'success' && 'motion-safe:animate-pulse')}>
        <span className="relative h-1.5 w-1.5 rounded-full bg-current" />
      </span>
      {Icon && <Icon className="h-3 w-3" />}
      <span>{label}</span>
    </span>
  );
}

export function SkeletonBlock({ className }: { className?: string }) {
  return <div className={cn('animate-pulse rounded-xl bg-white/[0.05]', className)} />;
}

export function SkeletonMetricCard() {
  return (
    <div className="alfredo-card flex items-center gap-3 p-4">
      <SkeletonBlock className="h-9 w-9 rounded-xl shrink-0" />
      <div className="flex-1 space-y-2">
        <SkeletonBlock className="h-2.5 w-16" />
        <SkeletonBlock className="h-6 w-20" />
      </div>
    </div>
  );
}

export function SkeletonActivityItem() {
  return (
    <div className="rounded-xl border border-white/[0.05] bg-black/20 p-3.5 space-y-2">
      <div className="flex justify-between">
        <SkeletonBlock className="h-2.5 w-28" />
        <SkeletonBlock className="h-2.5 w-14" />
      </div>
      <SkeletonBlock className="h-4 w-3/4" />
      <SkeletonBlock className="h-3 w-full" />
    </div>
  );
}

export function SkeletonKpiGrid({ count = 4 }: { count?: number }) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4 md:gap-4">
      {Array.from({ length: count }, (_, i) => (
        <SkeletonMetricCard key={i} />
      ))}
    </div>
  );
}

export function SkeletonConversations({ count = 3 }: { count?: number }) {
  return (
    <div className="space-y-2">
      {Array.from({ length: count }, (_, i) => (
        <SkeletonActivityItem key={i} />
      ))}
    </div>
  );
}
