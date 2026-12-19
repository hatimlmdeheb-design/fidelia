import { Check, Gift } from "lucide-react";
import { cx } from "./ui";

export type CardLook = {
  businessName: string;
  programName: string;
  logoUrl?: string | null;
  primary: string;
  secondary: string;
  text: string;
  type: string;
  stampsRequired?: number | null;
  stamps?: number;
  points?: number;
  customerName?: string | null;
  rewardText?: string | null;
  rewardsAvailable?: number;
};

/** Web rendering of the loyalty card (used in previews and on the customer's card page).
 *  The real Apple/Google passes are generated server-side from the same data. */
export function LoyaltyCardView(c: CardLook) {
  const total = c.stampsRequired || 0;
  const stampProgram = c.type === "stamps" || c.type === "visits";
  return (
    <div className="relative w-full max-w-sm overflow-hidden rounded-2xl p-5 shadow-xl" style={{ background: c.primary, color: c.text }}>
      <div className="pointer-events-none absolute -right-16 -top-16 size-48 rounded-full opacity-15" style={{ background: c.secondary }} />
      <div className="relative flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          {c.logoUrl ? (
            <img src={c.logoUrl} alt="" className="size-10 rounded-lg bg-white/90 object-contain p-1" />
          ) : (
            <div className="flex size-10 items-center justify-center rounded-lg text-lg font-bold" style={{ background: c.secondary, color: c.primary }}>
              {c.businessName.slice(0, 1).toUpperCase()}
            </div>
          )}
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold">{c.businessName}</div>
            <div className="truncate text-xs opacity-75">{c.programName}</div>
          </div>
        </div>
        <div className="text-right">
          <div className="text-[10px] font-medium uppercase tracking-wider opacity-70">{stampProgram ? "Sellos" : c.type === "goal" ? "Acumulado" : "Puntos"}</div>
          <div className="text-lg font-semibold tabular-nums">{stampProgram ? `${c.stamps ?? 0}/${total}` : c.points ?? 0}</div>
        </div>
      </div>

      {stampProgram && total > 0 && (
        <div className={cx("relative mt-5 grid gap-2", total <= 5 ? "grid-cols-5" : total <= 10 ? "grid-cols-5" : "grid-cols-6")}>
          {Array.from({ length: total }).map((_, i) => {
            const filled = i < (c.stamps ?? 0);
            return (
              <div key={i} className="flex aspect-square items-center justify-center rounded-full border-2" style={{ borderColor: c.text, background: filled ? c.secondary : "transparent", opacity: filled ? 1 : 0.45 }}>
                {filled && <Check className="size-4" strokeWidth={3} style={{ color: c.text }} />}
              </div>
            );
          })}
        </div>
      )}

      <div className="relative mt-5 flex items-end justify-between gap-3 text-xs">
        <div className="min-w-0">
          <div className="opacity-70">{c.rewardsAvailable ? "Recompensa disponible" : "Recompensa"}</div>
          <div className="flex items-center gap-1 truncate font-medium">
            {!!c.rewardsAvailable && <Gift className="size-3.5" />} {c.rewardText || "—"}
          </div>
        </div>
        {c.customerName && <div className="truncate text-right opacity-80">{c.customerName}</div>}
      </div>
    </div>
  );
}
