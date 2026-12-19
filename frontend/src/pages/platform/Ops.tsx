import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Plus, RefreshCw, XCircle } from "lucide-react";
import { api } from "../../lib/api";
import { TicketThread } from "../business/Settings";
import { fmtDateTime, fmtMoney, fmtNum } from "../../lib/format";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, Pagination, Select, Spinner, Stat, Table, Td, Textarea, Toggle, useToast } from "../../components/ui";

// ================================================================ plans
const LIMIT_LABELS: Record<string, string> = {
  max_customers: "Clientes", max_employees: "Empleados", max_programs: "Programas", max_campaigns_month: "Campañas / mes",
  max_email_month: "Emails / mes", max_sms_month: "SMS / mes", max_whatsapp_month: "WhatsApp / mes", ai_requests_month: "Peticiones IA / mes",
};
const FEATURE_LABELS: Record<string, string> = {
  stamps: "Sellos", points: "Puntos", marketing: "Marketing", segmentation: "Segmentación", automations: "Automatizaciones",
  advanced_automations: "Automatizaciones avanzadas", advanced_stats: "Estadísticas avanzadas", multichannel: "SMS y WhatsApp", export: "Exportación",
};

export function Plans() {
  const q = useQuery({ queryKey: ["platform", "plans"], queryFn: () => api<any[]>("/platform/plans") });
  const [edit, setEdit] = useState<any | null>(null);
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const blank = { code: "", name: "", description: "", price_monthly_cents: 0, currency: "EUR", trial_days: 14, stripe_price_id: "", limits: Object.fromEntries(Object.keys(LIMIT_LABELS).map((k) => [k, 0])), features: Object.fromEntries(Object.keys(FEATURE_LABELS).map((k) => [k, false])), is_active: true, is_public: true, sort_order: (q.data?.length || 0) + 1 };
  return (
    <>
      <PageHeader title="Planes" description="Precios, límites y funciones de cada plan. Nada está fijado en el código: los cambios se aplican al momento."
        actions={<Button icon={<Plus className="size-4" />} onClick={() => setEdit(blank)}>Nuevo plan</Button>} />
      <div className="grid gap-4 lg:grid-cols-3">
        {q.data!.map((p) => (
          <Card key={p.id} title={<span className="flex items-center gap-2">{p.name}{!p.is_active && <Badge>Inactivo</Badge>}</span>} action={<Button size="sm" variant="secondary" onClick={() => setEdit(p)}>Editar</Button>}>
            <div className="font-display text-3xl font-semibold text-navy-900">{fmtMoney(p.price_monthly_cents, p.currency)}<span className="text-sm font-normal text-slate-500"> /mes</span></div>
            <p className="mt-1 text-xs text-slate-500">{p.trial_days} días de prueba · {p.stripe_price_id ? "Conectado a Stripe" : "Sin precio de Stripe (cobro manual)"}</p>
            <ul className="mt-4 space-y-1 text-sm">
              {Object.entries(p.limits).map(([k, v]) => <li key={k} className="flex justify-between"><span className="text-slate-500">{LIMIT_LABELS[k] || k}</span><span className="tabular-nums">{v == null ? "Ilimitado" : fmtNum(v as number)}</span></li>)}
            </ul>
            <div className="mt-4 flex flex-wrap gap-1">
              {Object.entries(p.features).map(([k, v]) => <Badge key={k} tone={v ? "green" : "gray"}>{FEATURE_LABELS[k] || k}</Badge>)}
            </div>
          </Card>
        ))}
      </div>
      {edit && <PlanEditor plan={edit} onClose={() => setEdit(null)} />}
    </>
  );
}

function PlanEditor({ plan, onClose }: { plan: any; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [p, setP] = useState({ ...plan, stripe_price_id: plan.stripe_price_id || "", description: plan.description || "" });
  const save = useMutation({
    mutationFn: () => {
      const { id, ...body } = p;
      const payload = { ...body, stripe_price_id: body.stripe_price_id || null, description: body.description || null };
      return id ? api(`/platform/plans/${id}`, { method: "PUT", body: payload }) : api("/platform/plans", { body: payload });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["platform", "plans"] }); toast.ok("Plan guardado"); onClose(); },
  });
  return (
    <Modal open onClose={onClose} wide title={plan.id ? `Editar plan ${plan.name}` : "Nuevo plan"}
      footer={<><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={save.isPending} onClick={() => save.mutate()}>Guardar</Button></>}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Código" hint="Minúsculas, sin espacios."><Input value={p.code} disabled={!!plan.id} onChange={(e) => setP({ ...p, code: e.target.value })} /></Field>
        <Field label="Nombre"><Input value={p.name} onChange={(e) => setP({ ...p, name: e.target.value })} /></Field>
        <Field label="Precio mensual (€)"><Input type="number" step="0.01" min={0} value={p.price_monthly_cents / 100} onChange={(e) => setP({ ...p, price_monthly_cents: Math.round(Number(e.target.value) * 100) })} /></Field>
        <Field label="Días de prueba"><Input type="number" min={0} value={p.trial_days} onChange={(e) => setP({ ...p, trial_days: Number(e.target.value) })} /></Field>
        <Field label="Stripe price ID" hint="price_… de tu cuenta de Stripe"><Input value={p.stripe_price_id} onChange={(e) => setP({ ...p, stripe_price_id: e.target.value })} /></Field>
        <Field label="Orden"><Input type="number" value={p.sort_order} onChange={(e) => setP({ ...p, sort_order: Number(e.target.value) })} /></Field>
        <div className="sm:col-span-2"><Field label="Descripción"><Textarea value={p.description} onChange={(e) => setP({ ...p, description: e.target.value })} /></Field></div>
      </div>
      <h4 className="mt-5 mb-2 text-sm font-semibold">Límites <span className="font-normal text-slate-500">(vacío = ilimitado)</span></h4>
      <div className="grid gap-3 sm:grid-cols-4">
        {Object.keys(LIMIT_LABELS).map((k) => (
          <Field key={k} label={LIMIT_LABELS[k]}>
            <Input type="number" min={0} value={p.limits[k] ?? ""} onChange={(e) => setP({ ...p, limits: { ...p.limits, [k]: e.target.value === "" ? null : Number(e.target.value) } })} />
          </Field>
        ))}
      </div>
      <h4 className="mt-5 mb-2 text-sm font-semibold">Funciones</h4>
      <div className="grid gap-3 sm:grid-cols-2">
        {Object.keys(FEATURE_LABELS).map((k) => <Toggle key={k} checked={!!p.features[k]} onChange={(v) => setP({ ...p, features: { ...p.features, [k]: v } })} label={FEATURE_LABELS[k]} />)}
        <Toggle checked={p.is_active} onChange={(v) => setP({ ...p, is_active: v })} label="Plan activo" />
        <Toggle checked={p.is_public} onChange={(v) => setP({ ...p, is_public: v })} label="Visible para contratar" />
      </div>
      <div className="mt-4"><ErrorBox error={save.error} /></div>
    </Modal>
  );
}

// ================================================================ costs
const METRIC_LABELS: Record<string, string> = { email_sent: "Email enviado", sms_sent: "SMS enviado", whatsapp_sent: "WhatsApp enviado", ai_request: "Petición IA" };

export function Costs() {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["platform", "costs"], queryFn: () => api("/platform/costs") });
  const [price, setPrice] = useState({ provider: "", metric: "email_sent", country: "*", unit_cost: "", notes: "" });
  const [infra, setInfra] = useState({ item: "", amount: "" });
  const addPrice = useMutation({
    mutationFn: () => api("/platform/costs/prices", { body: { provider: price.provider, metric: price.metric, country: price.country || "*", unit_cost_micros: Math.round(Number(price.unit_cost) * 1_000_000), notes: price.notes || null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["platform", "costs"] }); setPrice({ ...price, provider: "", unit_cost: "", notes: "" }); toast.ok("Precio registrado"); },
    onError: (e) => toast.error(e),
  });
  const addInfra = useMutation({
    mutationFn: () => api("/platform/costs/infra", { method: "PUT", body: { period: q.data.period, item: infra.item, amount_cents: Math.round(Number(infra.amount) * 100) } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["platform", "costs"] }); setInfra({ item: "", amount: "" }); toast.ok("Coste guardado"); },
    onError: (e) => toast.error(e),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data;
  return (
    <>
      <PageHeader title="Costes y márgenes" description={`Periodo ${d.period}. Ingresos = precio configurado de cada suscripción. Costes = uso real × precios de proveedor que registres + infraestructura.`} />
      {d.missing_prices.length > 0 && (
        <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          Sin precio registrado para: {d.missing_prices.map((m: string) => METRIC_LABELS[m] || m).join(", ")}. Esos consumos se cuentan pero su coste aparece como 0 hasta que registres el precio real de tu proveedor.
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="Ingresos del periodo" value={fmtMoney(d.revenue_cents)} />
        <Stat label="Costes totales" value={fmtMoney(Math.round(d.cost_cents))} />
        <Stat label="Margen" value={fmtMoney(Math.round(d.margin_cents))} />
        <Stat label="Infraestructura" value={fmtMoney(d.infra_cost_cents)} />
        <Stat label="Coste por tarjeta activa" value={d.cost_per_card_cents == null ? "—" : fmtMoney(Math.round(d.cost_per_card_cents))} hint={`${fmtNum(d.active_cards)} tarjetas`} />
      </div>
      <Card className="mt-6" title="Rentabilidad por negocio (de menor a mayor margen)" padded={false}>
        {!d.tenants.length ? <Empty title="Sin negocios todavía" /> : (
          <Table head={["Negocio", "Plan", "Ingresos", "Coste variable", "Infra", "Margen", "Tarjetas", "Coste/tarjeta"]}>
            {d.tenants.map((t: any) => (
              <tr key={t.tenant_id}>
                <Td className="font-medium text-slate-900">{t.name}</Td>
                <Td className="capitalize">{t.plan || "—"}</Td>
                <Td>{fmtMoney(t.revenue_cents)}</Td>
                <Td>{fmtMoney(Math.round(t.variable_cost_cents))}</Td>
                <Td>{fmtMoney(Math.round(t.infra_share_cents))}</Td>
                <Td className={t.margin_cents < 0 ? "font-medium text-red-700" : "font-medium text-emerald-700"}>{fmtMoney(Math.round(t.margin_cents))}</Td>
                <Td>{fmtNum(t.active_cards)}</Td>
                <Td>{t.cost_per_card_cents == null ? "—" : fmtMoney(Math.round(t.cost_per_card_cents))}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Card title="Precios de proveedores">
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); addPrice.mutate(); }}>
            <Field label="Proveedor"><Input required value={price.provider} placeholder="twilio, meta, smtp…" onChange={(e) => setPrice({ ...price, provider: e.target.value })} /></Field>
            <Field label="Concepto"><Select value={price.metric} onChange={(e) => setPrice({ ...price, metric: e.target.value })}>{Object.entries(METRIC_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
            <Field label="País (ISO o *)"><Input value={price.country} maxLength={2} onChange={(e) => setPrice({ ...price, country: e.target.value.toUpperCase() })} /></Field>
            <Field label="Coste unitario (€)" hint="Precio real de tu contrato."><Input required type="number" step="0.000001" min={0} value={price.unit_cost} onChange={(e) => setPrice({ ...price, unit_cost: e.target.value })} /></Field>
            <div className="sm:col-span-2 flex justify-end"><Button type="submit" loading={addPrice.isPending}>Registrar precio</Button></div>
          </form>
          <ul className="mt-4 divide-y divide-slate-100 text-sm">
            {d.prices.map((p: any) => <li key={p.id} className="flex justify-between py-2"><span>{METRIC_LABELS[p.metric]} · {p.provider} · {p.country}</span><span className="tabular-nums">{(p.unit_cost_micros / 1_000_000).toLocaleString("es-ES", { maximumFractionDigits: 6 })} €</span></li>)}
          </ul>
        </Card>
        <Card title={`Infraestructura ${d.period}`}>
          <form className="grid gap-3 sm:grid-cols-[1fr_140px_auto] sm:items-end" onSubmit={(e) => { e.preventDefault(); addInfra.mutate(); }}>
            <Field label="Concepto"><Input required value={infra.item} placeholder="Servidor, base de datos, backups…" onChange={(e) => setInfra({ ...infra, item: e.target.value })} /></Field>
            <Field label="Importe (€)"><Input required type="number" step="0.01" min={0} value={infra.amount} onChange={(e) => setInfra({ ...infra, amount: e.target.value })} /></Field>
            <Button type="submit" loading={addInfra.isPending}>Guardar</Button>
          </form>
          <ul className="mt-4 divide-y divide-slate-100 text-sm">
            {d.infra.map((i: any) => <li key={i.id} className="flex justify-between py-2"><span>{i.item}</span><span>{fmtMoney(i.amount_cents)}</span></li>)}
          </ul>
        </Card>
      </div>
    </>
  );
}

// ================================================================ health
const Ok = ({ ok }: { ok: boolean }) => ok ? <Badge tone="green"><CheckCircle2 className="size-3" /> OK</Badge> : <Badge tone="red"><XCircle className="size-3" /> Error</Badge>;

export function Health() {
  const q = useQuery({ queryKey: ["platform", "health"], queryFn: () => api("/platform/health"), refetchInterval: 30_000 });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const h = q.data;
  return (
    <>
      <PageHeader title="Salud del sistema" description={`Comprobado ${fmtDateTime(h.checked_at)} · se actualiza cada 30 s`}
        actions={<Button variant="secondary" icon={<RefreshCw className="size-4" />} loading={q.isFetching} onClick={() => q.refetch()}>Actualizar</Button>} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title={<span className="flex items-center gap-2">PostgreSQL <Ok ok={h.postgres.ok} /></span>}>
          {h.postgres.ok ? <dl className="space-y-1 text-sm"><Row k="Latencia" v={`${h.postgres.latency_ms} ms`} /><Row k="Conexiones" v={h.postgres.connections} /><Row k="Tamaño" v={`${h.postgres.size_mb} MB`} /></dl> : <p className="text-sm text-red-700">{h.postgres.error}</p>}
        </Card>
        <Card title={<span className="flex items-center gap-2">Redis y colas <Ok ok={h.redis.ok} /></span>}>
          {h.redis.ok ? <dl className="space-y-1 text-sm"><Row k="Latencia" v={`${h.redis.latency_ms} ms`} /><Row k="Memoria" v={`${h.redis.used_memory_mb} MB`} />{Object.entries(h.redis.queues).map(([k, v]) => <Row key={k} k={`Cola ${k}`} v={v as number} />)}</dl> : <p className="text-sm text-red-700">{h.redis.error}</p>}
        </Card>
        <Card title="Servidor">
          {h.host ? <dl className="space-y-1 text-sm"><Row k="Carga (1 / 5 min)" v={`${h.host.load1.toFixed(2)} / ${h.host.load5.toFixed(2)}`} /><Row k="CPUs" v={h.host.cpus} /><Row k="Memoria libre" v={`${fmtNum(h.host.mem_available_mb)} / ${fmtNum(h.host.mem_total_mb)} MB`} /></dl> : <p className="text-sm text-slate-500">No disponible en este sistema.</p>}
        </Card>
        <Card title="Tareas en segundo plano">
          <dl className="space-y-1 text-sm">
            <Row k="Eventos pendientes" v={h.outbox.pending} />
            <Row k="Eventos con reintentos" v={h.outbox.failing} />
            <Row k="Más antiguo pendiente" v={h.outbox.oldest_pending ? fmtDateTime(h.outbox.oldest_pending) : "—"} />
            <Row k="Automatizaciones fallidas (24 h)" v={h.automations_failed_24h} />
            <Row k="Errores de wallet" v={h.wallet_errors} />
          </dl>
        </Card>
        <Card title="Campañas">
          <dl className="space-y-1 text-sm">
            <Row k="Programadas" v={h.campaigns.scheduled || 0} /><Row k="Enviándose" v={h.campaigns.sending || 0} /><Row k="Fallidas" v={h.campaigns.failed || 0} />
          </dl>
        </Card>
        <Card title="Integraciones">
          <ul className="space-y-1.5 text-sm">
            {Object.entries(h.integrations).map(([k, v]: [string, any]) => <li key={k} className="flex items-center justify-between"><span>{k.replace("messaging_", "")}</span>{v.configured ? <Badge tone="green">Configurada</Badge> : <Badge tone="amber">Sin configurar</Badge>}</li>)}
          </ul>
        </Card>
      </div>
      <Card className="mt-6" title="Consultas más lentas" padded={false}>
        {h.slow_queries?.length ? (
          <Table head={["Consulta", "Llamadas", "Media"]}>
            {h.slow_queries.map((s: any, i: number) => <tr key={i}><Td className="max-w-xl truncate font-mono text-xs">{s.query}</Td><Td>{fmtNum(s.calls)}</Td><Td>{s.mean_ms} ms</Td></tr>)}
          </Table>
        ) : <p className="p-5 text-sm text-slate-500">La extensión pg_stat_statements no está activa. Actívala en producción para ver las consultas lentas (ver OPERATIONS.md).</p>}
      </Card>
    </>
  );
}
const Row = ({ k, v }: { k: string; v: any }) => <div className="flex justify-between gap-3"><dt className="text-slate-500">{k}</dt><dd className="tabular-nums text-slate-800">{v ?? "—"}</dd></div>;

// ================================================================ audit
export function Audit() {
  const [page, setPage] = useState(1);
  const [action, setAction] = useState("");
  const q = useQuery({ queryKey: ["platform", "audit", page, action], queryFn: () => api(`/platform/audit?page=${page}${action ? `&action=${encodeURIComponent(action)}` : ""}`) });
  return (
    <>
      <PageHeader title="Actividad y auditoría" description="Registro inmutable de acciones administrativas, de seguridad y de soporte." />
      <Card padded={false}>
        <div className="border-b border-slate-100 p-4">
          <Select className="sm:w-64" value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }}>
            <option value="">Todas las acciones</option>
            <option value="auth.">Accesos</option><option value="tenant.">Negocios</option><option value="support.">Soporte</option>
            <option value="customer.">Clientes</option><option value="transaction.">Correcciones</option><option value="campaign.">Campañas</option>
            <option value="plan.">Planes</option><option value="platform.">Plataforma</option><option value="employee.">Equipo</option>
          </Select>
        </div>
        {q.isLoading ? <Spinner /> : q.error ? <div className="p-4"><ErrorBox error={q.error} /></div> : (
          <>
            <Table head={["Fecha", "Acción", "Usuario", "Entidad", "IP", ""]}>
              {q.data.items.map((a: any) => (
                <tr key={a.id}>
                  <Td>{fmtDateTime(a.created_at)}</Td>
                  <Td className="font-mono text-xs">{a.action}</Td>
                  <Td>{a.actor_email || "Sistema"}</Td>
                  <Td className="text-xs text-slate-500">{a.entity_type || "—"}</Td>
                  <Td className="font-mono text-xs">{a.ip || "—"}</Td>
                  <Td>{a.impersonated && <Badge tone="amber">Modo soporte</Badge>}</Td>
                </tr>
              ))}
            </Table>
            <Pagination page={page} pageSize={q.data.page_size} total={q.data.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}

// ================================================================ admins
export function Admins() {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["platform", "admins"], queryFn: () => api<any[]>("/platform/admins") });
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ email: "", full_name: "" });
  const [invite, setInvite] = useState<string | null>(null);
  const add = useMutation({
    mutationFn: () => api("/platform/admins", { body: f }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["platform", "admins"] }); setOpen(false); setF({ email: "", full_name: "" }); if (r.invite_url && !r.invite_email_sent) setInvite(r.invite_url); else toast.ok("Administrador añadido"); },
  });
  const deactivate = useMutation({
    mutationFn: (id: string) => api(`/platform/admins/${id}/deactivate`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["platform", "admins"] }),
    onError: (e) => toast.error(e),
  });
  return (
    <>
      <PageHeader title="Administradores de la plataforma" actions={<Button icon={<Plus className="size-4" />} onClick={() => setOpen(true)}>Añadir administrador</Button>} />
      <Card padded={false}>
        {q.isLoading ? <Spinner /> : (
          <Table head={["Nombre", "Email", "Último acceso", "Estado", ""]}>
            {(q.data || []).map((u) => (
              <tr key={u.id}>
                <Td className="font-medium text-slate-900">{u.full_name}</Td>
                <Td>{u.email}</Td>
                <Td>{fmtDateTime(u.last_login_at)}</Td>
                <Td>{u.activated ? <Badge tone="green">Activo</Badge> : <Badge tone="amber">Invitación pendiente</Badge>}</Td>
                <Td className="text-right"><Button size="sm" variant="ghost" onClick={() => confirm(`¿Quitar permisos de administrador a ${u.email}?`) && deactivate.mutate(u.id)}>Quitar acceso</Button></Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      <Modal open={open} onClose={() => setOpen(false)} title="Añadir administrador"
        footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Cancelar</Button><Button loading={add.isPending} onClick={() => add.mutate()}>Añadir</Button></>}>
        <div className="space-y-3">
          <Field label="Nombre"><Input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
          <Field label="Email"><Input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <ErrorBox error={add.error} />
        </div>
      </Modal>
      <Modal open={!!invite} onClose={() => setInvite(null)} title="Invitación creada">
        <p className="mb-3 text-sm text-slate-600">El email no está configurado o falló. Entrega este enlace por un canal verificado (caduca en 7 días):</p>
        <Input readOnly value={invite || ""} className="font-mono text-xs" />
      </Modal>
    </>
  );
}

// ================================================================ support (platform)
export function PlatformSupport() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("open");
  const [openId, setOpenId] = useState<string | null>(null);
  const [art, setArt] = useState<any | null>(null);
  const list = useQuery({ queryKey: ["platform", "support", status], queryFn: () => api<any[]>(`/platform/support/tickets${status ? `?status=${status}` : ""}`) });
  const kb = useQuery({ queryKey: ["platform", "kb"], queryFn: () => api<any[]>("/platform/support/kb") });
  const saveArt = useMutation({
    mutationFn: () => { const { id, title, body_md, category, is_published } = art; const body = { title, body_md, category, is_published }; return id ? api(`/platform/support/kb/${id}`, { method: "PUT", body }) : api("/platform/support/kb", { body }); },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["platform", "kb"] }); setArt(null); },
  });
  const PRI: Record<string, "red" | "amber" | "gray" | "blue"> = { urgent: "red", high: "amber", normal: "blue", low: "gray" };
  return (
    <>
      <PageHeader title="Soporte" description="Solicitudes de los negocios, ordenadas por prioridad. Las notas internas nunca las ve el negocio." />
      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <Card padded={false}>
          <div className="border-b border-slate-100 p-4">
            <Select className="sm:w-56" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">Todas</option><option value="open">Abiertas</option><option value="pending">Esperando al negocio</option><option value="resolved">Resueltas</option><option value="closed">Cerradas</option>
            </Select>
          </div>
          {list.isLoading ? <Spinner /> : !list.data?.length ? <Empty title="Sin solicitudes en esta vista" /> : (
            <Table head={["Negocio", "Asunto", "Prioridad", "Estado", "Actualizada"]}>
              {list.data.map((t) => (
                <tr key={t.id} className="cursor-pointer hover:bg-cream-50" onClick={() => setOpenId(t.id)}>
                  <Td className="font-medium text-slate-900">{t.tenant_name}</Td><Td>{t.subject}</Td>
                  <Td><Badge tone={PRI[t.priority]}>{t.priority}</Badge></Td><Td>{t.status}</Td><Td>{fmtDateTime(t.updated_at)}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
        <Card title="Base de conocimiento" action={<Button size="sm" variant="secondary" icon={<Plus className="size-3.5" />} onClick={() => setArt({ title: "", body_md: "", category: "general", is_published: true })}>Artículo</Button>}>
          <ul className="divide-y divide-slate-100">
            {!kb.data?.length && <li className="py-3 text-sm text-slate-500">Sin artículos.</li>}
            {(kb.data || []).map((a) => <li key={a.id} className="flex items-center justify-between py-2 text-sm"><button className="text-left hover:text-plum-600" onClick={() => setArt(a)}>{a.title}</button>{!a.is_published && <Badge>Borrador</Badge>}</li>)}
          </ul>
        </Card>
      </div>
      {openId && <TicketThread id={openId} base="/platform/support/tickets" platform onClose={() => setOpenId(null)} />}
      <Modal open={!!art} onClose={() => setArt(null)} wide title={art?.id ? "Editar artículo" : "Nuevo artículo"}
        footer={<><Button variant="secondary" onClick={() => setArt(null)}>Cancelar</Button><Button loading={saveArt.isPending} onClick={() => saveArt.mutate()}>Guardar</Button></>}>
        {art && (
          <div className="space-y-3">
            <Field label="Título"><Input value={art.title} onChange={(e) => setArt({ ...art, title: e.target.value })} /></Field>
            <Field label="Categoría"><Input value={art.category} onChange={(e) => setArt({ ...art, category: e.target.value })} /></Field>
            <Field label="Contenido"><Textarea rows={10} value={art.body_md} onChange={(e) => setArt({ ...art, body_md: e.target.value })} /></Field>
            <Toggle checked={art.is_published} onChange={(v) => setArt({ ...art, is_published: v })} label="Publicado" />
            <ErrorBox error={saveArt.error} />
          </div>
        )}
      </Modal>
    </>
  );
}
