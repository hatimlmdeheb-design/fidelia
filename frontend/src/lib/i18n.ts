// Spanish first; the dictionary shape lets us add fr / ar / en without touching components.
import { useSyncExternalStore } from "react";

type Dict = Record<string, string>;
const es: Dict = {
  "nav.overview": "Resumen",
  "nav.businesses": "Negocios",
  "nav.plans": "Planes",
  "nav.costs": "Costes y márgenes",
  "nav.health": "Salud del sistema",
  "nav.audit": "Actividad",
  "nav.admins": "Administradores",
  "nav.dashboard": "Inicio",
  "nav.scan": "Escanear",
  "nav.customers": "Clientes",
  "nav.program": "Programa y tarjeta",
  "nav.campaigns": "Marketing y campañas",
  "nav.automations": "Automatizaciones",
  "nav.team": "Equipo",
  "nav.settings": "Ajustes del negocio",
  "nav.billing": "Plan y facturación",
  "nav.activity": "Movimientos",
};
const dictionaries: Record<string, Dict> = { es };
const RTL = new Set(["ar"]);
let current = localStorage.getItem("fid_locale") || "es";
const listeners = new Set<() => void>();

export function setLocale(l: string) {
  current = dictionaries[l] ? l : "es";
  localStorage.setItem("fid_locale", current);
  document.documentElement.lang = current;
  document.documentElement.dir = RTL.has(current) ? "rtl" : "ltr";
  listeners.forEach((f) => f());
}
export function t(key: string): string {
  return dictionaries[current]?.[key] ?? es[key] ?? key;
}
export function useLocale() {
  return useSyncExternalStore((cb) => (listeners.add(cb), () => listeners.delete(cb)), () => current);
}
