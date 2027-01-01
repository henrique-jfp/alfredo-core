export function Topbar({ title, subtitle, eyebrow }: { title: string; subtitle: string; eyebrow?: string }) {
  return (
    <header className="mb-4 md:mb-6 flex flex-col gap-1 border-b border-white/[0.06] pb-3.5 pr-12 md:pr-0">
      {eyebrow && (
        <span className="text-[10px] font-semibold uppercase tracking-[0.22em] text-brass-400/80">
          {eyebrow}
        </span>
      )}
      <h1 className="text-xl md:text-2xl font-semibold tracking-tight text-[color:var(--text-primary)]">
        {title}
      </h1>
      <p className="text-[13px] leading-relaxed text-[color:var(--text-tertiary)]">
        {subtitle}
      </p>
    </header>
  );
}
