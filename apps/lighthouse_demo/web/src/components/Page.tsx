import { ReactNode } from "react";
import { usePageTitle } from "./a11y";
import { InfoButton } from "./ui";

// ``subtitle``: one short line. Whatever else is worth knowing goes into ``info``, behind the button next to the title.
export default function Page({
  title,
  subtitle,
  info,
  actions,
  children,
}: {
  title: string;
  subtitle?: string;
  info?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  usePageTitle(title);
  return (
    <div className="flex-1 overflow-y-auto scrollbar-thin">
      <div className="max-w-[1680px] mx-auto px-3 sm:px-6 lg:px-8 py-8">
        <div className="flex flex-wrap items-end justify-between gap-4 mb-6">
          <div>
            <div aria-hidden className="h-0.5 w-12 rounded bg-rule mb-3" />
            <div className="flex items-center gap-1.5">
              <h1 className="text-2xl font-light text-accent">{title}</h1>
              {info && <InfoButton label={`About ${title}`}>{info}</InfoButton>}
            </div>
            {subtitle && <p className="text-sm text-muted mt-1">{subtitle}</p>}
          </div>
          {actions}
        </div>
        {children}
      </div>
    </div>
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-line bg-panel ${className}`}>{children}</div>;
}
