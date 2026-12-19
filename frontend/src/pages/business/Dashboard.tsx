import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Check, Circle, QrCode } from "lucide-react";
import { api } from "../../lib/api";
import { fmtNum, fmtPct } from "../../lib/format";
import { Button, Card, ErrorBox, PageHeader, Select, Spinner, Stat, cx } from "../../components/ui";

const PERIODS = { day: "Últimas 24 h", week: "Últimos 7 días", month: "Últimos 30 días", year: "Último año" };
const METRICS = { visits: "Visitas", new_customers: "Clientes nuevos", stamps: "Sellos", redeemed: "Recompensas canjeadas" } as const;

const delta = (cur?: number | null, prev?: number | null) => (cur == null || !prev ? null : (cur - prev) / prev);

const STEPS: { key: string; label: string; to: string }[] = [
  { key: "business", label: "Completa los datos del negocio", to: "/app/ajustes" },
  { key: "logo", label: "Sube tu logotipo", to: "/app/ajustes" },
  { key: "program", label: "Revisa tu programa y la tarjeta", to: "/app/programa" },
  { key: "rewards", label: "Configura recompensas", to: "/app/programa" },
  { key: "qr", label: "Descarga el QR de captación", to: "/app/ajustes" },
  { key: "employees", label: "Invita a tu equipo", to: "/app/equipo" },
];

export function Dashboard() {
  const [period, setPeriod] = useState<keyof typeof PERIODS>("month");
  const [metric, setMetric] = useState<keyof typeof METRICS>("visits");
  const [grain, setGrain] = useState<"day" | "week" | "month">("day");
  const ctx = useQuery({ queryKey: ["business", "context"], queryFn: () => api("/business/context") });
  const q = useQuery({ queryKey: ["stats", "dashboard", period], queryFn: () => api(`/stats/dashboard?period=${period}`) });
  const days = grain === "day" ? 30 : grain === "week" ? 182 : 365;
  const s = useQuery({ queryKey: ["stats", "series", grain], queryFn: () => api(`/stats/series?grain=${grain}&days=${days}`) });

  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const { current: c, previous: p } = q.data;
  const onboarding = ctx.data?.business?.onboarding || {};
  const done = STEPS.filter((x) => onboarding[x.key]).length;
  const points = s.data?.points || [];
  const hasData = points.some((x: any) => x[metric] > 0);

  return (
    <>
      <PageHeader title={ctx.data?.business?.name || "Inicio"} description="Datos reales de tu programa. Comparación con el periodo anterior."
        actions={<>
          <div className="w-48"><Select value={period} onChange={(e) => setPeriod(e.target.value as any)}>{Object.entries(PERIODS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></div>
          <Link to="/app/escanear"><Button icon={<QrCode className="size-4" />}>Escanear</Button></Link>
        </>} />

      {done < STEPS.length && (
        <Card className="mb-6" title={`Puesta en marcha · ${done} de ${STEPS.length}`}>
          <div className="mb-4 h-1.5 overflow-hidden rounded-full bg-cream-200"><div className="h-full rounded-full bg-plum-600 transition-all" style={{ width: `${(done / STEPS.length) * 100}%` }} /></div>
          <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {STEPS.map((x) => (
              <li key={x.key}>
                <Link to={x.to} className={cx("flex items-center gap-2 rounded-lg px-3 py-2 text-sm", onboarding[x.key] ? "text-slate-400 line-through" : "bg-cream-50 text-slate-800 hover:bg-cream-100")}>
                  {onboarding[x.key] ? <Check className="size-4 text-emerald-600" /> : <Circle className="size-4 text-slate-300" />} {x.label}
                </Link>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Clientes totales" value={fmtNum(q.data.total_customers)} />
        <Stat label="Clientes nuevos" value={fmtNum(c.new_customers)} delta={delta(c.new_customers, p.new_customers)} />
        <Stat label="Visitas" value={fmtNum(c.visits)} delta={delta(c.visits, p.visits)} />
        <Stat label="Clientes activos" value={fmtNum(c.active_customers)} delta={delta(c.active_customers, p.active_customers)} />
        <Stat label="Sellos concedidos" value={fmtNum(c.stamps_granted)} delta={delta(c.stamps_granted, p.stamps_granted)} />
        <Stat label="Recompensas canjeadas" value={fmtNum(c.rewards_redeemed)} delta={delta(c.rewards_redeemed, p.rewards_redeemed)} hint={`${fmtNum(q.data.pending_rewards)} pendientes de canjear`} />
        <Stat label="Tasa de canje" value={fmtPct(c.redemption_rate)} hint="Canjeadas / desbloqueadas" />
        <Stat label="Clientes recuperados" value={fmtNum(c.recovered_customers)} hint="Volvieron tras 30+ días" />
      </div>

      <Card className="mt-6" title={METRICS[metric]} action={
        <div className="flex gap-2">
          <div className="w-44"><Select className="h-8 text-xs" value={metric} onChange={(e) => setMetric(e.target.value as any)}>{Object.entries(METRICS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></div>
          <div className="w-32"><Select className="h-8 text-xs" value={grain} onChange={(e) => setGrain(e.target.value as any)}><option value="day">Por día</option><option value="week">Por semana</option><option value="month">Por mes</option></Select></div>
        </div>}>
        {s.isLoading ? <Spinner /> : !hasData ? (
          <p className="py-16 text-center text-sm text-slate-500">Todavía no hay datos en este periodo. Aparecerán en cuanto se registren clientes y visitas.</p>
        ) : (
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={points} margin={{ top: 8, right: 8, bottom: 0, left: -16 }}>
                <CartesianGrid vertical={false} stroke="#EEF1F5" />
                <XAxis dataKey="date" tickLine={false} axisLine={false} fontSize={11} stroke="#94A3B8"
                  tickFormatter={(d) => new Date(d).toLocaleDateString("es-ES", grain === "month" ? { month: "short" } : { day: "2-digit", month: "short" })} minTickGap={24} />
                <YAxis allowDecimals={false} tickLine={false} axisLine={false} fontSize={11} stroke="#94A3B8" />
                <Tooltip cursor={{ fill: "#F4EFE6" }} labelFormatter={(d) => new Date(d as string).toLocaleDateString("es-ES", { day: "numeric", month: "long", year: "numeric" })}
                  formatter={(v) => [fmtNum(v as number), METRICS[metric]]} contentStyle={{ borderRadius: 8, border: "1px solid #E2E8F0", fontSize: 12 }} />
                <Bar dataKey={metric} fill="#0D1B2B" radius={[4, 4, 0, 0]} maxBarSize={28} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        {!q.data.advanced && <p className="mt-3 text-xs text-slate-500">Tu plan muestra hasta 90 días de historial. Las estadísticas avanzadas están en planes superiores.</p>}
      </Card>
    </>
  );
}
