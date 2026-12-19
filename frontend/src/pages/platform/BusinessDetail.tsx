import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router";
import { Download, KeyRound, LifeBuoy, Pause, Play, Trash2 } from "lucide-react";
import { api } from "../../lib/api";
import { fmtDate, fmtDateTime, fmtMoney, fmtNum } from "../../lib/format";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Stat, Table, Td, Textarea, useToast } from "../../components/ui";
import { LoyaltyCardView } from "../../components/LoyaltyCard";
import { SUB_STATUS, TENANT_STATUS } from "./Businesses";

export function BusinessDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const nav = useNavigate();
  const toast = useToast();
  const q = useQuery({ queryKey: ["platform", "business", id], queryFn: () => api(`/platform/businesses/${id}`) });
  const plans = useQuery({ queryKey: ["platform", "plans"], queryFn: () => api<any[]>("/platform/plans") });
  const audit = useQuery({ enabled: !!q.data, queryKey: ["platform", "audit", q.data?.tenant.id], queryFn: () => api(`/platform/audit?tenant_id=${q.data.tenant.id}&page_size=15`) });
  const [modal, setModal] = useState<null | "suspend" | "delete" | "link">(null);
  const [reason, setReason] = useState("");
  const [confirmName, setConfirmName] = useState("");
  const [link, setLink] = useState("");

  const refresh = () => qc.invalidateQueries({ queryKey: ["platform"] });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => api(path, { method: "POST", body: body ?? {} }),
    onSuccess: () => { refresh(); setModal(null); setReason(""); setConfirmName(""); },
    onError: (e) => toast.error(e),
  });

  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const { business: b, tenant, subscription: sub, programs, employees, stats } = q.data;
  const p = programs[0];
  const tid = tenant.id;

  async function enterSupport() {
    try {
      await api(`/platform/support/${tid}/enter`, { method: "POST" });
      await qc.invalidateQueries();
      nav("/app");
    } catch (e) { toast.error(e); }
  }
  async function resetLink(userId: string) {
    try {
      const r = await api(`/platform/users/${userId}/reset-link`, { method: "POST" });
      setLink(r.url);
      setModal("link");
    } catch (e) { toast.error(e); }
  }

  return (
    <>
      <PageHeader
        title={b.name}
        description={<span className="flex flex-wrap items-center gap-2"><Badge tone={TENANT_STATUS[tenant.status]?.tone}>{TENANT_STATUS[tenant.status]?.label}</Badge>{tenant.deletion_requested_at && <Badge tone="red">Eliminación solicitada {fmtDate(tenant.deletion_requested_at)}</Badge>}<span>Alta {fmtDate(b.created_at)}</span></span>}
        actions={
          <>
            <Button variant="secondary" icon={<LifeBuoy className="size-4" />} onClick={enterSupport} disabled={tenant.status === "deleted"}>Entrar en modo soporte</Button>
            {tenant.status === "active" ? (
              <Button variant="secondary" icon={<Pause className="size-4" />} onClick={() => setModal("suspend")}>Suspender</Button>
            ) : (
              <Button variant="secondary" icon={<Play className="size-4" />} loading={act.isPending} onClick={() => act.mutate({ path: `/platform/tenants/${tid}/activate` })}>Activar</Button>
            )}
            <Button variant="danger" icon={<Trash2 className="size-4" />} onClick={() => setModal("delete")}>Eliminar</Button>
          </>
        }
      />
      {tenant.suspended_reason && <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">Motivo de suspensión: {tenant.suspended_reason}</div>}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Clientes" value={fmtNum(stats.customers)} />
        <Stat label="Tarjetas" value={fmtNum(stats.cards)} />
        <Stat label="Sellos concedidos" value={fmtNum(stats.stamps)} />
        <Stat label="Recompensas canjeadas" value={fmtNum(stats.redeemed)} />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_340px]">
        <div className="space-y-6">
          <Card title="Plan y suscripción">
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label="Plan">
                <Select value={tenant.plan_code || ""} onChange={(e) => act.mutate({ path: `/platform/tenants/${tid}/plan`, body: { plan_code: e.target.value } })}>
                  {(plans.data || []).map((pl) => <option key={pl.code} value={pl.code}>{pl.name}</option>)}
                </Select>
              </Field>
              <div><div className="text-xs text-slate-500">Estado</div><div className="mt-2 text-sm font-medium">{sub ? SUB_STATUS[sub.status] || sub.status : "Sin suscripción"}</div></div>
              <div><div className="text-xs text-slate-500">Precio mensual</div><div className="mt-2 text-sm font-medium">{sub ? fmtMoney(sub.price_monthly_cents) : "—"}</div></div>
              {sub?.trial_end && <div><div className="text-xs text-slate-500">Fin de prueba</div><div className="mt-1 text-sm">{fmtDate(sub.trial_end)}</div></div>}
              {sub?.current_period_end && <div><div className="text-xs text-slate-500">Próxima renovación</div><div className="mt-1 text-sm">{fmtDate(sub.current_period_end)}</div></div>}
              <div><div className="text-xs text-slate-500">Cobro</div><div className="mt-1 text-sm">{sub?.stripe_subscription_id ? "Stripe" : "Manual"}</div></div>
            </div>
          </Card>

          <Card title="Equipo" padded={false}>
            <Table head={["Nombre", "Email", "Rol", "Estado", ""]}>
              {employees.map((e: any) => (
                <tr key={e.id}>
                  <Td className="font-medium text-slate-900">{e.name}</Td>
                  <Td>{e.email}</Td>
                  <Td className="capitalize">{e.role}</Td>
                  <Td>{e.activated ? <Badge tone={e.status === "active" ? "green" : "gray"}>{e.status === "active" ? "Activo" : "Desactivado"}</Badge> : <Badge tone="amber">Invitación pendiente</Badge>}</Td>
                  <Td className="text-right"><Button size="sm" variant="ghost" icon={<KeyRound className="size-3.5" />} onClick={() => resetLink(e.user_id)}>Enlace de acceso</Button></Td>
                </tr>
              ))}
            </Table>
          </Card>

          <Card title="Actividad reciente (auditoría)" padded={false}>
            {audit.isLoading ? <Spinner /> : (
              <Table head={["Fecha", "Acción", "Usuario", ""]}>
                {(audit.data?.items || []).map((a: any) => (
                  <tr key={a.id}>
                    <Td>{fmtDateTime(a.created_at)}</Td>
                    <Td className="font-mono text-xs">{a.action}</Td>
                    <Td>{a.actor_email || "Sistema"}</Td>
                    <Td>{a.impersonated && <Badge tone="amber">Soporte</Badge>}</Td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>
        </div>

        <aside className="space-y-4">
          {p && <LoyaltyCardView businessName={b.name} programName={p.name} logoUrl={b.logo_url} primary={b.primary_color} secondary={b.secondary_color} text={b.text_color}
            type={p.type} stampsRequired={p.stamps_required} stamps={Math.min(3, p.stamps_required || 0)} points={0} rewardText={p.reward_description} />}
          <Card title="Datos">
            <dl className="space-y-2 text-sm">
              {[["Sector", b.sector], ["Ciudad", b.city], ["Email", b.email], ["Teléfono", b.phone], ["NIF", b.tax_id], ["Slug", b.slug]].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3"><dt className="text-slate-500">{k}</dt><dd className="truncate text-right text-slate-800">{v || "—"}</dd></div>
              ))}
            </dl>
            <div className="mt-4 space-y-2">
              <a href={b.registration_url} target="_blank" rel="noreferrer" className="block truncate text-xs text-plum-600 hover:underline">{b.registration_url}</a>
              <a href={`/api/v1/platform/businesses/${b.id}/qr.png`} download><Button size="sm" variant="secondary" icon={<Download className="size-3.5" />}>Descargar QR de captación</Button></a>
            </div>
          </Card>
        </aside>
      </div>

      <Modal open={modal === "suspend"} onClose={() => setModal(null)} title="Suspender negocio"
        footer={<><Button variant="secondary" onClick={() => setModal(null)}>Cancelar</Button><Button variant="danger" loading={act.isPending} onClick={() => act.mutate({ path: `/platform/tenants/${tid}/suspend`, body: { reason: reason || null } })}>Suspender</Button></>}>
        <p className="mb-3 text-sm text-slate-600">El equipo del negocio perderá el acceso inmediatamente. Los datos se conservan y puedes reactivarlo cuando quieras.</p>
        <Field label="Motivo"><Textarea value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} /></Field>
      </Modal>

      <Modal open={modal === "delete"} onClose={() => setModal(null)} title="Eliminar negocio"
        footer={<><Button variant="secondary" onClick={() => setModal(null)}>Cancelar</Button><Button variant="danger" disabled={confirmName !== tenant.name || reason.length < 3} loading={act.isPending} onClick={() => act.mutate({ path: `/platform/tenants/${tid}/delete`, body: { confirm_name: confirmName, reason } })}>Programar eliminación</Button></>}>
        <p className="mb-3 text-sm text-slate-600">Procedimiento seguro: el negocio se suspende ahora y sus datos se purgan definitivamente tras 30 días. Durante ese plazo puedes reactivarlo.</p>
        <div className="space-y-3">
          <Field label="Motivo" required><Textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <Field label={`Escribe «${tenant.name}» para confirmar`} required><Input value={confirmName} onChange={(e) => setConfirmName(e.target.value)} /></Field>
        </div>
      </Modal>

      <Modal open={modal === "link"} onClose={() => setModal(null)} title="Enlace de acceso de un solo uso">
        <p className="mb-3 text-sm text-slate-600">Caduca en 24 horas. Entrégalo solo por un canal verificado. Esta acción queda registrada en la auditoría.</p>
        <div className="flex gap-2"><Input readOnly value={link} className="font-mono text-xs" /><Button variant="secondary" onClick={() => navigator.clipboard.writeText(link).then(() => toast.ok("Copiado"))}>Copiar</Button></div>
      </Modal>
    </>
  );
}
