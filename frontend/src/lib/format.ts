const locale = "es-ES";
export const fmtDate = (v?: string | null) =>
  v ? new Date(v).toLocaleDateString(locale, { day: "2-digit", month: "short", year: "numeric" }) : "—";
export const fmtDateTime = (v?: string | null) =>
  v ? new Date(v).toLocaleString(locale, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
export const fmtMoney = (cents?: number | null, currency = "EUR") =>
  cents == null ? "—" : (cents / 100).toLocaleString(locale, { style: "currency", currency });
export const fmtNum = (v?: number | null) => (v == null ? "—" : v.toLocaleString(locale));
export const fmtPct = (v?: number | null) => (v == null ? "—" : `${Math.round(v * 100)} %`);
export function relative(v?: string | null) {
  if (!v) return "Nunca";
  const days = Math.floor((Date.now() - new Date(v).getTime()) / 86400000);
  if (days <= 0) return "Hoy";
  if (days === 1) return "Ayer";
  if (days < 30) return `Hace ${days} días`;
  return fmtDate(v);
}
export const TX_LABELS: Record<string, string> = {
  stamp_added: "Sello añadido",
  stamp_removed: "Sello retirado (corrección)",
  points_added: "Puntos añadidos",
  points_deducted: "Puntos descontados",
  reward_unlocked: "Recompensa desbloqueada",
  reward_redeemed: "Recompensa canjeada",
  reward_expired: "Recompensa caducada",
  visit_registered: "Visita registrada",
  welcome_bonus: "Bienvenida",
  correction: "Corrección",
};
