import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Megaphone, Plus, Send, Trash2, Workflow } from "lucide-react";
import { ApiError, api } from "../../lib/api";
import { fmtDateTime, fmtNum } from "../../lib/format";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Table, Td, Textarea, Toggle, useToast } from "../../components/ui";

const CHANNELS = { email: "Email", sms: "SMS", whatsapp: "WhatsApp" } as const;
const STATUS: Record<string, { label: string; tone: "gray" | "blue" | "green" | "red" | "amber" }> = {
  draft: { label: "Borrador", tone: "gray" }, scheduled: { label: "Programada", tone: "blue" }, sending: { label: "Enviando", tone: "amber" },
  sent: { label: "Enviada", tone: "green" }, cancelled: { label: "Cancelada", tone: "gray" }, failed: { label: "Fallida", tone: "red" },
};
const SKIP_LABELS: Record<string, string> = {
  eligible: "Recibirán el mensaje", no_consent: "Sin consentimiento", no_address: "Sin dirección de contacto", suppressed: "En lista de exclusión", total: "Total en la audiencia",
};

function PlanGate({ error }: { error: unknown }) {
  if (error instanceof ApiError && error.status === 402) {
    return <div className="flex gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900"><AlertTriangle className="mt-0.5 size-4" />{error.message} Puedes mejorar tu plan en «Plan y facturación».</div>;
  }
  return <ErrorBox error={error} />;
}

// ================================================================ campaigns
export function Campaigns() {
  const list = useQuery({ queryKey: ["campaigns"], queryFn: () => api("/campaigns") });
  const meta = useQuery({ queryKey: ["marketing", "templates"], queryFn: () => api("/marketing/templates") });
  const [edit, setEdit] = useState<any | null>(null);
  return (
    <>
      <PageHeader title="Marketing y campañas" description="Solo se envía a clientes con consentimiento vigente para el canal elegido. Cada mensaje incluye enlace de baja."
        actions={<Button icon={<Plus className="size-4" />} onClick={() => setEdit({})}>Nueva campaña</Button>} />
      {meta.data && (
        <div className="mb-4 flex flex-wrap gap-2">
          {(Object.keys(CHANNELS) as (keyof typeof CHANNELS)[]).map((k) => (
            <Badge key={k} tone={meta.data.channels[k]?.configured ? "green" : "amber"}>{CHANNELS[k]}: {meta.data.channels[k]?.configured ? "configurado" : "sin configurar"}</Badge>
          ))}
        </div>
      )}
      <Card padded={false}>
        {list.isLoading ? <Spinner /> : list.error ? <div className="p-4"><ErrorBox error={list.error} /></div> : !list.data.items.length ? (
          <Empty icon={<Megaphone className="size-5" />} title="Aún no hay campañas" description="Empieza con una plantilla: oferta exclusiva, recuperación de clientes, cumpleaños…" action={<Button onClick={() => setEdit({})}>Crear campaña</Button>} />
        ) : (
          <Table head={["Campaña", "Canal", "Estado", "Enviados", "Fallidos", "Fecha"]}>
            {list.data.items.map((c: any) => (
              <tr key={c.id} className="cursor-pointer hover:bg-cream-50" onClick={() => setEdit(c)}>
                <Td className="font-medium text-slate-900">{c.name}</Td>
                <Td>{CHANNELS[c.channel as keyof typeof CHANNELS]}</Td>
                <Td><Badge tone={STATUS[c.status]?.tone}>{STATUS[c.status]?.label || c.status}</Badge></Td>
                <Td className="tabular-nums">{fmtNum(c.stats?.sent ?? 0)}</Td>
                <Td className="tabular-nums">{fmtNum(c.stats?.failed ?? 0)}</Td>
                <Td>{fmtDateTime(c.finished_at || c.scheduled_at || c.created_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      {edit && meta.data && <CampaignEditor campaign={edit} meta={meta.data} onClose={() => setEdit(null)} />}
    </>
  );
}

function CampaignEditor({ campaign, meta, onClose }: { campaign: any; meta: any; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const filters = useQuery({ queryKey: ["customers", "filters"], queryFn: () => api<{ key: string; label: string }[]>("/customers/filters") });
  const editable = !campaign.id || ["draft", "scheduled"].includes(campaign.status);
  const [c, setC] = useState({
    name: campaign.name || "", channel: campaign.channel || "email", template_key: campaign.template_key || "",
    subject: campaign.subject || "", body: campaign.body || "", variables: campaign.variables || { descuento: "", recompensa: "", fecha: "" },
    audience: campaign.audience || { filter: "all" }, whatsapp_template: campaign.whatsapp_template || { name: "", language: "es" },
  });
  const [id, setId] = useState<string | null>(campaign.id || null);
  const [preview, setPreview] = useState<Record<string, number> | null>(null);
  const [when, setWhen] = useState("");

  const payload = () => ({ ...c, template_key: c.template_key || null, subject: c.channel === "email" ? c.subject || null : null, whatsapp_template: c.channel === "whatsapp" ? c.whatsapp_template : null });
  const save = useMutation({
    mutationFn: async () => {
      const r = id ? await api(`/campaigns/${id}`, { method: "PUT", body: payload() }) : await api("/campaigns", { body: payload() });
      setId(r.id);
      setPreview(await api(`/campaigns/${r.id}/preview`, { method: "POST" }));
      return r;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["campaigns"] }),
  });
  const send = useMutation({
    mutationFn: () => api(`/campaigns/${id}/send`, { body: { scheduled_at: when ? new Date(when).toISOString() : null } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["campaigns"] }); toast.ok(r.status === "scheduled" ? "Campaña programada" : "Envío iniciado"); onClose(); },
  });
  const cancel = useMutation({ mutationFn: () => api(`/campaigns/${id}/cancel`, { method: "POST" }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["campaigns"] }); onClose(); } });

  function applyTemplate(key: string) {
    const t = meta.templates.find((x: any) => x.key === key);
    setC({ ...c, template_key: key, subject: t?.subject || c.subject, body: t?.body || c.body, name: c.name || t?.name || "" });
  }
  const chStatus = meta.channels[c.channel];

  return (
    <Modal open onClose={onClose} wide title={campaign.id ? campaign.name : "Nueva campaña"}
      footer={editable ? <>
        {id && campaign.status === "scheduled" && <Button variant="secondary" loading={cancel.isPending} onClick={() => cancel.mutate()}>Cancelar campaña</Button>}
        <Button variant="secondary" loading={save.isPending} onClick={() => save.mutate()}>Guardar y calcular audiencia</Button>
        <Button icon={<Send className="size-4" />} disabled={!id || !preview || !preview.eligible} loading={send.isPending} onClick={() => send.mutate()}>{when ? "Programar" : "Enviar ahora"}</Button>
      </> : <Button variant="secondary" onClick={onClose}>Cerrar</Button>}>
      {!editable ? (
        <div className="space-y-3 text-sm">
          <Badge tone={STATUS[campaign.status]?.tone}>{STATUS[campaign.status]?.label}</Badge>
          <pre className="whitespace-pre-wrap rounded-lg bg-cream-50 p-3 font-sans">{campaign.body}</pre>
          <dl className="grid grid-cols-2 gap-2">{Object.entries(campaign.stats || {}).map(([k, v]) => <div key={k} className="flex justify-between rounded border border-slate-100 px-3 py-1.5"><dt className="text-slate-500">{k}</dt><dd className="tabular-nums">{v as number}</dd></div>)}</dl>
          {campaign.error && <ErrorBox error={new ApiError(0, "x", campaign.error)} />}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Plantilla">
              <Select value={c.template_key} onChange={(e) => applyTemplate(e.target.value)}>
                <option value="">Mensaje libre</option>
                {meta.templates.map((t: any) => <option key={t.key} value={t.key}>{t.name}</option>)}
              </Select>
            </Field>
            <Field label="Nombre interno" required><Input value={c.name} onChange={(e) => setC({ ...c, name: e.target.value })} /></Field>
            <Field label="Canal" hint={chStatus?.configured ? undefined : `Sin configurar: ${chStatus?.missing?.join(", ")}`}>
              <Select value={c.channel} onChange={(e) => setC({ ...c, channel: e.target.value })}>{Object.entries(CHANNELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
            </Field>
            <Field label="Audiencia">
              <Select value={c.audience.filter} onChange={(e) => setC({ ...c, audience: { filter: e.target.value } })}>
                {(filters.data || []).map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
              </Select>
            </Field>
          </div>
          {c.channel === "email" && <Field label="Asunto"><Input value={c.subject} onChange={(e) => setC({ ...c, subject: e.target.value })} /></Field>}
          {c.channel === "whatsapp" && (
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Plantilla aprobada por Meta" hint="WhatsApp solo permite mensajes comerciales con plantillas aprobadas."><Input value={c.whatsapp_template.name} onChange={(e) => setC({ ...c, whatsapp_template: { ...c.whatsapp_template, name: e.target.value } })} /></Field>
              <Field label="Idioma de la plantilla"><Input value={c.whatsapp_template.language} onChange={(e) => setC({ ...c, whatsapp_template: { ...c.whatsapp_template, language: e.target.value } })} /></Field>
            </div>
          )}
          <Field label="Mensaje" hint={`Variables: ${meta.variables.map((v: string) => `{${v}}`).join(" ")}`}><Textarea rows={5} value={c.body} onChange={(e) => setC({ ...c, body: e.target.value })} /></Field>
          <div className="grid gap-3 sm:grid-cols-3">
            {["descuento", "recompensa", "fecha"].map((k) => <Field key={k} label={`{${k}}`}><Input value={c.variables[k] || ""} onChange={(e) => setC({ ...c, variables: { ...c.variables, [k]: e.target.value } })} /></Field>)}
          </div>
          <Field label="Programar envío (opcional)" hint="Vacío = enviar al pulsar el botón."><Input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} /></Field>
          {preview && (
            <div className="rounded-lg border border-slate-200 p-3">
              <h4 className="mb-2 text-sm font-semibold">Audiencia calculada</h4>
              <ul className="grid gap-1 text-sm sm:grid-cols-2">
                {Object.entries(preview).map(([k, v]) => <li key={k} className="flex justify-between"><span className="text-slate-500">{SKIP_LABELS[k] || k}</span><span className="font-medium tabular-nums">{v}</span></li>)}
              </ul>
            </div>
          )}
          <PlanGate error={save.error || send.error} />
        </div>
      )}
    </Modal>
  );
}

// ================================================================ automations
const TRIGGERS: Record<string, string> = {
  customer_registered: "Cliente se registra", stamp_added: "Recibe un sello", points_added: "Recibe puntos",
  reward_unlocked: "Consigue una recompensa", reward_redeemed: "Canjea una recompensa", inactive_days: "Lleva X días sin venir", birthday: "Es su cumpleaños",
};
const ACTIONS: Record<string, string> = { send_message: "Enviar mensaje", add_stamps: "Regalar sellos", add_points: "Regalar puntos", grant_reward: "Conceder recompensa", add_tag: "Añadir etiqueta" };

export function Automations() {
  const q = useQuery({ queryKey: ["automations"], queryFn: () => api("/automations") });
  const qc = useQueryClient();
  const toast = useToast();
  const [edit, setEdit] = useState<any | null>(null);
  const toggle = useMutation({
    mutationFn: (r: any) => api(`/automations/${r.id}`, { method: "PUT", body: { name: r.name, trigger: r.trigger, trigger_config: r.trigger_config, actions: r.actions, is_active: !r.is_active, max_per_customer: r.max_per_customer } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["automations"] }),
    onError: (e) => toast.error(e),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  return (
    <>
      <PageHeader title="Automatizaciones" description="Reglas «cuando ocurre X → haz Y». Cada regla se ejecuta una sola vez por evento, con reintentos y registro."
        actions={<Button icon={<Plus className="size-4" />} disabled={!q.data.available} onClick={() => setEdit({ name: "", trigger: "customer_registered", trigger_config: {}, actions: [{ type: "send_message", channel: "email", template_key: "welcome" }], is_active: true, max_per_customer: null })}>Nueva regla</Button>} />
      {!q.data.available && <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">Tu plan no incluye automatizaciones. Las reglas recomendadas están creadas y desactivadas para cuando mejores el plan.</div>}
      {!q.data.items.length ? <Card><Empty icon={<Workflow className="size-5" />} title="Sin reglas" /></Card> : (
        <div className="grid gap-4 lg:grid-cols-2">
          {q.data.items.map((r: any) => (
            <Card key={r.id} title={r.name} action={<Toggle checked={r.is_active} onChange={() => toggle.mutate(r)} label="" />}>
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <Badge tone="blue">Cuando: {TRIGGERS[r.trigger]}{r.trigger === "inactive_days" ? ` (${r.trigger_config?.days} días)` : ""}</Badge>
                {r.actions.map((a: any, i: number) => <Badge key={i}>{ACTIONS[a.type]}{a.channel ? ` · ${CHANNELS[a.channel as keyof typeof CHANNELS]}` : ""}</Badge>)}
              </div>
              <div className="mt-3 flex items-center justify-between text-xs text-slate-500">
                <span>Ejecuciones: {Object.entries(r.executions).map(([k, v]) => `${k} ${v}`).join(" · ") || "ninguna"}</span>
                <Button size="sm" variant="ghost" onClick={() => setEdit(r)}>Editar</Button>
              </div>
            </Card>
          ))}
        </div>
      )}
      {edit && <RuleEditor rule={edit} onClose={() => setEdit(null)} />}
    </>
  );
}

function RuleEditor({ rule, onClose }: { rule: any; onClose: () => void }) {
  const qc = useQueryClient();
  const meta = useQuery({ queryKey: ["marketing", "templates"], queryFn: () => api("/marketing/templates") });
  const execs = useQuery({ enabled: !!rule.id, queryKey: ["automation", rule.id, "executions"], queryFn: () => api<any[]>(`/automations/${rule.id}/executions`) });
  const programs = useQuery({ queryKey: ["programs"], queryFn: () => api<any[]>("/business/programs") });
  const rewards = (programs.data || []).flatMap((p) => p.rewards);
  const [r, setR] = useState({ ...rule, trigger_config: rule.trigger_config || {} });
  const save = useMutation({
    mutationFn: () => {
      const body = { name: r.name, trigger: r.trigger, trigger_config: r.trigger_config, actions: r.actions, is_active: r.is_active, max_per_customer: r.max_per_customer || null };
      return rule.id ? api(`/automations/${rule.id}`, { method: "PUT", body }) : api("/automations", { body });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["automations"] }); onClose(); },
  });
  const setAction = (i: number, a: any) => setR({ ...r, actions: r.actions.map((x: any, j: number) => (j === i ? a : x)) });
  return (
    <Modal open onClose={onClose} wide title={rule.id ? "Editar automatización" : "Nueva automatización"}
      footer={<><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={save.isPending} onClick={() => save.mutate()}>Guardar</Button></>}>
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Nombre" required><Input value={r.name} onChange={(e) => setR({ ...r, name: e.target.value })} /></Field>
          <Field label="Cuando…"><Select value={r.trigger} onChange={(e) => setR({ ...r, trigger: e.target.value })}>{Object.entries(TRIGGERS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
          {r.trigger === "inactive_days" && <Field label="Días sin visita"><Input type="number" min={1} value={r.trigger_config.days || 30} onChange={(e) => setR({ ...r, trigger_config: { days: Number(e.target.value) } })} /></Field>}
          <Field label="Máximo por cliente" hint="Vacío = sin límite"><Input type="number" min={1} value={r.max_per_customer ?? ""} onChange={(e) => setR({ ...r, max_per_customer: e.target.value ? Number(e.target.value) : null })} /></Field>
        </div>
        <div>
          <h4 className="mb-2 text-sm font-semibold">…entonces</h4>
          <div className="space-y-3">
            {r.actions.map((a: any, i: number) => (
              <div key={i} className="grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-[180px_1fr_auto] sm:items-end">
                <Field label="Acción"><Select value={a.type} onChange={(e) => setAction(i, { type: e.target.value, ...(e.target.value === "send_message" ? { channel: "email", template_key: "welcome" } : {}) })}>{Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
                {a.type === "send_message" ? (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <Field label="Canal"><Select value={a.channel} onChange={(e) => setAction(i, { ...a, channel: e.target.value })}>{Object.entries(CHANNELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
                    <Field label="Plantilla"><Select value={a.template_key || ""} onChange={(e) => setAction(i, { ...a, template_key: e.target.value })}>{(meta.data?.templates || []).map((t: any) => <option key={t.key} value={t.key}>{t.name}</option>)}</Select></Field>
                  </div>
                ) : a.type === "add_tag" ? (
                  <Field label="Etiqueta"><Input value={a.tag || ""} onChange={(e) => setAction(i, { ...a, tag: e.target.value })} /></Field>
                ) : a.type === "grant_reward" ? (
                  <Field label="Recompensa"><Select value={a.reward_id || ""} onChange={(e) => setAction(i, { ...a, reward_id: e.target.value })}><option value="">Selecciona…</option>{rewards.map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)}</Select></Field>
                ) : (
                  <Field label="Cantidad (1-50)"><Input type="number" min={1} max={50} value={a.amount || 1} onChange={(e) => setAction(i, { ...a, amount: Number(e.target.value) })} /></Field>
                )}
                <Button variant="ghost" aria-label="Quitar" onClick={() => setR({ ...r, actions: r.actions.filter((_: any, j: number) => j !== i) })}><Trash2 className="size-4" /></Button>
              </div>
            ))}
            <Button size="sm" variant="secondary" icon={<Plus className="size-3.5" />} onClick={() => setR({ ...r, actions: [...r.actions, { type: "add_tag", tag: "" }] })}>Añadir acción</Button>
          </div>
        </div>
        <Toggle checked={r.is_active} onChange={(v) => setR({ ...r, is_active: v })} label="Regla activa" />
        <PlanGate error={save.error} />
        {rule.id && (
          <div>
            <h4 className="mb-2 text-sm font-semibold">Últimas ejecuciones</h4>
            {!execs.data?.length ? <p className="text-sm text-slate-500">Ninguna todavía.</p> : (
              <Table head={["Fecha", "Estado", "Detalle"]}>
                {execs.data.slice(0, 20).map((e) => <tr key={e.id}><Td>{fmtDateTime(e.created_at)}</Td><Td><Badge tone={e.status === "done" ? "green" : e.status === "failed" ? "red" : "gray"}>{e.status}</Badge></Td><Td className="max-w-xs truncate text-xs text-slate-500">{e.error || JSON.stringify(e.result || {})}</Td></tr>)}
              </Table>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
