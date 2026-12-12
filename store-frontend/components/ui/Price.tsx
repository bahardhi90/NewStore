import { formatPrice, formatPercent } from "@/lib/format";
import { cn } from "@/lib/utils";

import { Badge } from "./Badge";

type Props = {
  basePrice: number;
  finalPrice: number;
  discountPercent: number;
  normalPrice?: number;
  size?: "sm" | "md" | "lg";
  showBadge?: boolean;
  className?: string;
};

/** Final price + struck-through base price when discounted. Display only — never sent to the server. */
export function Price({ basePrice, finalPrice, discountPercent, normalPrice, size = "md", showBadge = false, className }: Props) {
  const previousPrice = normalPrice ?? basePrice;
  const discounted = finalPrice < previousPrice && (normalPrice !== undefined || discountPercent > 0);
  return (
    <div className={cn("flex flex-wrap items-center gap-x-2 gap-y-1", className)}>
      <span className={cn("text-ink font-bold", size === "sm" && "text-sm", size === "md" && "text-base", size === "lg" && "text-2xl")}>
        {formatPrice(finalPrice)}
      </span>
      {discounted && (
        <>
          <del className={cn("text-muted", size === "lg" ? "text-base" : "text-xs")} aria-label={`قیمت قبل: ${formatPrice(previousPrice)}`}>
            {formatPrice(previousPrice, false)}
          </del>
          {showBadge && discountPercent > 0 && <Badge tone="sale">{formatPercent(discountPercent)}</Badge>}
        </>
      )}
    </div>
  );
}
