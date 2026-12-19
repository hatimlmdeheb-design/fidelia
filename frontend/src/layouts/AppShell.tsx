import { useState, type ReactNode } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import {
  Activity, BarChart3, Building2, CreditCard, Gauge, Home, LifeBuoy, LogOut, Megaphone, Menu, QrCode,
  ScrollText, Settings, ShieldCheck, Sparkles, Users, Wallet, Workflow, X, Coins, UserCog,
} from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { t } from "../lib/i18n";
import { cx } from "../components/ui";

type Item = { to: string; label: string; icon: ReactNode; perm?: string; end?: boolean };

const platformNav: Item[] = [
  { to: "/admin", label: t("nav.overview"), icon: <Gauge className="size-4" />, end: true },
  { to: "/admin/negocios", label: t("nav.businesses"), icon: <Building2 className="size-4" /> },
  { to: "/admin/planes", label: t("nav.plans"), icon: <CreditCard className="size-4" /> },
  { to: "/admin/costes", label: t("nav.costs"), icon: <Coins className="size-4" /> },
  { to: "/admin/salud", label: t("nav.health"), icon: <Activity className="size-4" /> },
  { to: "/admin/actividad", label: t("nav.audit"), icon: <ScrollText className="size-4" /> },
  { to: "/admin/soporte", label: "Soporte", icon: <LifeBuoy className="size-4" /> },
  { to: "/admin/administradores", label: t("nav.admins"), icon: <ShieldCheck className="size-4" /> },
];

const businessNav: Item[] = [
  { to: "/app", label: t("nav.dashboard"), icon: <Home className="size-4" />, end: true, perm: "stats.view" },
  { to: "/app/escanear", label: t("nav.scan"), icon: <QrCode className="size-4" />, perm: "cards.scan" },
  { to: "/app/clientes", label: t("nav.customers"), icon: <Users className="size-4" />, perm: "customers.view" },
  { to: "/app/movimientos", label: t("nav.activity"), icon: <BarChart3 className="size-4" />, perm: "transactions.view_own" },
  { to: "/app/programa", label: t("nav.program"), icon: <Wallet className="size-4" />, perm: "program.manage" },
  { to: "/app/campanas", label: t("nav.campaigns"), icon: <Megaphone className="size-4" />, perm: "campaigns.manage" },
  { to: "/app/automatizaciones", label: t("nav.automations"), icon: <Workflow className="size-4" />, perm: "automations.manage" },
  { to: "/app/equipo", label: t("nav.team"), icon: <UserCog className="size-4" />, perm: "employees.manage" },
  { to: "/app/ajustes", label: t("nav.settings"), icon: <Settings className="size-4" />, perm: "business.manage" },
  { to: "/app/facturacion", label: t("nav.billing"), icon: <Sparkles className="size-4" />, perm: "billing.manage" },
];

export function AppShell({ mode }: { mode: "platform" | "business" }) {
  const { me, can } = useAuth();
  const [open, setOpen] = useState(false);
  const nav = useNavigate();
  const qc = useQueryClient();
  const items = mode === "platform" ? platformNav : businessNav.filter((i) => !i.perm || can(i.perm));
  const support = !!me?.support_tenant_id;

  async function logout() {
    await api("/auth/logout", { method: "POST" }).catch(() => {});
    qc.clear();
    nav("/login");
  }
  async function exitSupport() {
    await api("/platform/support/exit", { method: "POST" });
    await qc.invalidateQueries();
    nav("/admin/negocios");
  }

  const sidebar = (
    <div className="flex h-full flex-col bg-navy-900 text-steel-200">
      <div className="flex h-16 items-center gap-2.5 px-5">
        <div className="flex size-8 items-center justify-center rounded-lg bg-plum-600">
          <div className="size-3.5 rounded-full border-[3px] border-cream-100" />
        </div>
        <div>
          <div className="font-display text-[15px] font-semibold leading-tight text-white">Fidelia</div>
          <div className="text-[11px] text-steel-400">{mode === "platform" ? "Panel de plataforma" : "Panel del negocio"}</div>
        </div>
      </div>
      <nav className="flex-1 space-y-0.5 overflow-y-auto px-3 py-2">
        {items.map((i) => (
          <NavLink key={i.to} to={i.to} end={i.end} onClick={() => setOpen(false)}
            className={({ isActive }) => cx("flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition",
              isActive ? "bg-white/10 font-medium text-white" : "text-steel-200 hover:bg-white/5 hover:text-white")}>
            {i.icon} {i.label}
          </NavLink>
        ))}
        {mode === "business" && can("support.use") && (
          <NavLink to="/app/soporte" onClick={() => setOpen(false)} className={({ isActive }) => cx("flex items-center gap-3 rounded-lg px-3 py-2 text-sm", isActive ? "bg-white/10 text-white" : "hover:bg-white/5 hover:text-white")}>
            <LifeBuoy className="size-4" /> Soporte
          </NavLink>
        )}
      </nav>
      <div className="border-t border-white/10 p-3">
        <div className="mb-2 truncate px-3 text-xs text-steel-400">{me?.full_name}<br />{me?.email}</div>
        {me?.is_superadmin && mode === "business" && !support && (
          <NavLink to="/admin" className="mb-1 flex items-center gap-3 rounded-lg px-3 py-2 text-sm hover:bg-white/5">
            <Gauge className="size-4" /> Panel de plataforma
          </NavLink>
        )}
        <button onClick={logout} className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm hover:bg-white/5 hover:text-white">
          <LogOut className="size-4" /> Cerrar sesión
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen lg:pl-64">
      <aside className="fixed inset-y-0 left-0 hidden w-64 lg:block">{sidebar}</aside>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden" onClick={() => setOpen(false)}>
          <div className="absolute inset-0 bg-navy-950/50" />
          <aside className="absolute inset-y-0 left-0 w-72" onClick={(e) => e.stopPropagation()}>{sidebar}</aside>
        </div>
      )}
      <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-slate-200 bg-white/90 px-4 backdrop-blur lg:hidden">
        <button onClick={() => setOpen(true)} className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100" aria-label="Menú">
          {open ? <X className="size-5" /> : <Menu className="size-5" />}
        </button>
        <span className="font-display font-semibold text-navy-900">Fidelia</span>
      </header>
      {support && mode === "business" && (
        <div className="flex items-center justify-between gap-3 bg-plum-600 px-4 py-2 text-sm text-white">
          <span>Modo soporte: estás dentro del negocio de un cliente. Todas tus acciones quedan registradas.</span>
          <button onClick={exitSupport} className="rounded-md bg-white/15 px-3 py-1 font-medium hover:bg-white/25">Salir</button>
        </div>
      )}
      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
        <Outlet />
      </main>
    </div>
  );
}
