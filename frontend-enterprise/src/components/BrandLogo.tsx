import { cn } from '@/lib/utils';
import { PRODUCT_NAME } from '@/brand';

export type BrandLogoProps = {
  /** Render just the approved flying-heron mark. */
  markOnly?: boolean;
  name?: string;
  /** Size of the square logo mark in pixels. */
  markSize?: number;
  className?: string;
  /** Extra classes applied to the wordmark wrapper (e.g. to hide it responsively). */
  wordmarkClassName?: string;
};

/** Shared identity for the sidebar, login page and product dialog. */
export default function BrandLogo({
  markOnly = false,
  name = PRODUCT_NAME,
  markSize = 28,
  className,
  wordmarkClassName,
}: BrandLogoProps) {
  return (
    <span className={cn('flex items-center gap-[8px] overflow-hidden p-[4px]', className)}>
      <img
        src="/zheron-icon.png"
        alt={name}
        className="shrink-0 object-contain"
        style={{ width: markSize, height: markSize }}
      />
      {!markOnly && (
        <span className={cn('flex flex-col items-center gap-[2px] leading-none', wordmarkClassName)}>
          <strong className="whitespace-nowrap text-[15px] font-semibold leading-none text-[#153c3b] in-data-[theme=dark]:text-[#b5dfd2]">
            {name}
          </strong>
        </span>
      )}
    </span>
  );
}
