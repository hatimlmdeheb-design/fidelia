import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { AlertTriangle, CheckCircle2, Plus } from "lucide-react";
import { api } from "../../lib/api";
import { fmtDateTime, fmtMoney, fmtNum } from "../../lib/format";
import { Badge, Button, Card, ErrorBox, PageHeader, Spinner, Stat } from "../../components/ui";

type Integration = { configured: boolean; missing?: string[]; provider?: string };

const INTEGRATION_LABELS: Record<string, string> = {
  apple: "Apple Wallet",
  google: "Google Wallet",
  messaging_email: "Email (SMTP)",
  messaging_sms: "SMS (Twilio)",
  messaging_whatsapp: "WhatsApp Business",
  stripe: "Stripe Billing",
  ai: "Asistente IA",
};

export function Overview() {
  const q = useQuery({ queryKey: ["platform", "overview"], queryFn: () => api("/platform/overview") });
  const integ = useQuery({ queryKey: ["platform", "integrations"], queryFn: () => api<Record<string, Integration>>("/platform/integrations") });
  const notes = useQuery({ queryKey: ["platform", "notifications"], queryFn: () => api<any[]>("/platform/notifications") });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  return (
    <>
      <PageHeader
        title="Resumen de la plataforma"
        description="Datos reales agregados de todos los negocios."
        actions={<Link to="/admin/negocios/nuevo"><Button icon={<Plus className="size-4" />}>Crear nuevo negocio</Button></Link>}
      />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="MRR (suscripciones de pago)" value={fmtMoney(d.mrr_cents)} hint={`${d.subscriptions_active} activas · ${d.subscriptions_trialing} en prueba`} />
        <Stat label="Negocios activos" value={fmtNum(d.tenants_active)} hint={`${d.tenants_pending} pendientes · ${d.tenants_suspended} suspendidos`} />
        <Stat label="Clientes registrados" value={fmtNum(d.customers_total)} hint={`${fmtNum(d.customers_this_month)} este mes`} />
        <Stat label="Tarjetas emitidas" value={fmtNum(d.cards_issued)} />
        <Stat label="Sellos concedidos" value={fmtNum(d.stamps_granted)} />
        <Stat label="Recompensas canjeadas" value={fmtNum(d.rewards_redeemed)} />
        <Stat label="Campañas enviadas" value={fmtNum(d.campaigns_sent)} />
        <Stat label="Negocios totales" value={fmtNum(d.businesses_total)} />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Card title="Estado de las integraciones" action={<Link className="text-xs font-medium text-plum-600 hover:underline" to="/admin/salud">Ver salud</Link>}>
          {integ.isLoading ? <Spinner /> : integ.error ? <ErrorBox error={integ.error} /> : (
            <ul className="divide-y divide-slate-100">
              {Object.entries(integ.data || {}).map(([k, v]) => (
                <li key={k} className="flex items-start justify-between gap-3 py-2.5">
                  <div>
                    <div className="text-sm font-medium text-slate-800">{INTEGRATION_LABELS[k] || k}</div>
                    {!v.configured && v.missing && v.missing.length > 0 && (
                      <div className="mt-0.5 text-xs text-slate-500">Falta: <span className="font-mono">{v.missing.join(", ")}</span></div>
                    )}
                  </div>
                  {v.configured ? <Badge tone="green"><CheckCircle2 className="size-3" /> Configurada</Badge> : <Badge tone="amber"><AlertTriangle className="size-3" /> Sin configurar</Badge>}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Alertas recientes">
          {notes.isLoading ? <Spinner /> : !notes.data?.length ? (
            <p className="py-6 text-center text-sm text-slate-500">Sin alertas. Aquí aparecerán avisos de consumo, errores de envío y wallet.</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {notes.data.slice(0, 8).map((n) => (
                <li key={n.id} className="py-2.5">
                  <div className="flex items-center gap-2">
                    <Badge tone={n.severity === "critical" ? "red" : n.severity === "warning" ? "amber" : "gray"}>{n.severity}</Badge>
                    <span className="text-sm font-medium text-slate-800">{n.title}</span>
                  </div>
                  {n.body && <p className="mt-1 text-xs text-slate-500">{n.body}</p>}
                  <p className="mt-0.5 text-[11px] text-slate-400">{fmtDateTime(n.created_at)}</p>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}
