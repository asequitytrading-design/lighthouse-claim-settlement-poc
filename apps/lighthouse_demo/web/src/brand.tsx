// The product's name and mark as people see them. Internal names (commands, settings, tables) stay "lighthouse".
export const PRODUCT = "Nebula";

/** Two orbits around a star: one platform, the agents around it. From 24 px; the browser tab has the bolder nebula.svg. */
export function Mark({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true" className={className}>
      <g fill="none" strokeWidth="3.5">
        <ellipse cx="24" cy="24" rx="21" ry="9.5" transform="rotate(-38 24 24)" stroke="rgb(var(--rule))" />
        <ellipse cx="24" cy="24" rx="21" ry="9.5" transform="rotate(38 24 24)" stroke="rgb(var(--accent))" />
      </g>
      <path d="M24 15L26.04 21.96L33 24L26.04 26.04L24 33L21.96 26.04L15 24L21.96 21.96Z" fill="rgb(var(--accent))" stroke="rgb(var(--accent))" strokeWidth="1" strokeLinejoin="round" />
    </svg>
  );
}
