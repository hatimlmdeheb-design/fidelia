import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Copy, Download, ExternalLink, LifeBuoy, Plus, Upload } from "lucide-react";
import { api, download } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { fmtDate, fmtDateTime, fmtMoney } from "../../lib/format";
import { Badge, Button, Card, ColorInput, Empty, ErrorBox, Field, Input, Modal, PageHeader, Select, Spinner, Table, Td, Textarea, Toggle, cx, useToast } from "../../components/ui";

// ================================================================ team
export function Team() {
  const qc = useQueryClient();
  const toast = useToast();
  const emps = useQuery({ queryKey: ["employees"], queryFn: () => api<any[]>("/business/employees") });
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => api<any[]>("/business/roles") });
  const perms = useQuery({ queryKey: ["permissions"], queryFn: () => api<{ code: string; description: string }[]>("/business/permissions") });
  const [inviting, setInviting] = useState(false);
  const [roleModal, setRoleModal] = useState(false);
  const [f, setF] = useState({ full_name: "", email: "", role_id: "" });
  const [invite, setInvite] = useState<string | null>(null);
  const [role, setRole] = useState<{ name: string; permissions: string[] }>({ name: "", permissions: [] });

  const add = useMutation({
    mutationFn: () => api("/business/employees", { body: f }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["employees"] }); setInviting(false); setF({ full_name: "", email: "", role_id: "" }); if (r.invite_url && !r.invite_email_sent) setInvite(r.invite_url); else toast.ok("Invitación enviada"); },
  });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: unknown }) => api(`/business/employees/${id}`, { method: "PATCH", body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["employees"] }),
    onError: (e) => toast.error(e),
  });
  const addRole = useMutation({
    mutationFn: () => api("/business/roles", { body: role }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["roles"] }); setRoleModal(false); setRole({ name: "", permissions: [] }); },
  });

  return (
    <>
      <PageHeader title="Equipo" description="Cada persona entra con su propio usuario. Los permisos se comprueban en el servidor en cada operación."
        actions={<><Button variant="secondary" onClick={() => setRoleModal(true)}>Nuevo rol</Button><Button icon={<Plus className="size-4" />} onClick={() => setInviting(true)}>Invitar</Button></>} />
      <Card padded={false}>
        {emps.isLoading ? <Spinner /> : emps.error ? <div className="p-4"><ErrorBox error={emps.error} /></div> : (
          <Table head={["Nombre", "Email", "Rol", "Estado", "Último acceso"]}>
            {emps.data!.map((e) => (
              <tr key={e.id}>
                <Td className="font-medium text-slate-900">{e.name}</Td>
                <Td>{e.email}</Td>
                <Td>
                  <Select className="h-8 w-40 text-xs" value={e.role.id} onChange={(ev) => update.mutate({ id: e.id, body: { role_id: ev.target.value } })}>
                    {(roles.data || []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                  </Select>
                </Td>
                <Td>
                  {!e.activated ? <Badge tone="amber">Invitación pendiente</Badge> : (
                    <button onClick={() => update.mutate({ id: e.id, body: { status: e.status === "active" ? "disabled" : "active" } })}>
                      <Badge tone={e.status === "active" ? "green" : "gray"}>{e.status === "active" ? "Activo" : "Desactivado"}</Badge>
                    </button>
                  )}
                </Td>
                <Td>{fmtDateTime(e.last_login_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
      <Card className="mt-6" title="Roles">
        <ul className="divide-y divide-slate-100">
          {(roles.data || []).map((r) => (
            <li key={r.id} className="py-3">
              <div className="flex items-center gap-2 text-sm font-medium text-slate-800">{r.name} {r.is_system && <Badge>Sistema</Badge>}</div>
              <div className="mt-1 flex flex-wrap gap-1">{r.permissions.map((p: string) => <span key={p} className="rounded bg-cream-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">{p}</span>)}</div>
            </li>
          ))}
        </ul>
      </Card>

      <Modal open={inviting} onClose={() => setInviting(false)} title="Invitar a una persona"
        footer={<><Button variant="secondary" onClick={() => setInviting(false)}>Cancelar</Button><Button loading={add.isPending} disabled={!f.role_id} onClick={() => add.mutate()}>Invitar</Button></>}>
        <div className="space-y-3">
          <Field label="Nombre"><Input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
          <Field label="Email"><Input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Rol"><Select value={f.role_id} onChange={(e) => setF({ ...f, role_id: e.target.value })}><option value="">Selecciona…</option>{(roles.data || []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</Select></Field>
          <ErrorBox error={add.error} />
        </div>
      </Modal>
      <Modal open={!!invite} onClose={() => setInvite(null)} title="Invitación creada">
        <p className="mb-3 text-sm text-slate-600">No se pudo enviar el email. Comparte este enlace personal (caduca en 7 días):</p>
        <div className="flex gap-2"><Input readOnly value={invite || ""} className="font-mono text-xs" /><Button variant="secondary" icon={<Copy className="size-4" />} onClick={() => navigator.clipboard.writeText(invite || "")}>Copiar</Button></div>
      </Modal>
      <Modal open={roleModal} onClose={() => setRoleModal(false)} title="Nuevo rol" wide
        footer={<><Button variant="secondary" onClick={() => setRoleModal(false)}>Cancelar</Button><Button loading={addRole.isPending} onClick={() => addRole.mutate()}>Crear rol</Button></>}>
        <Field label="Nombre del rol"><Input value={role.name} onChange={(e) => setRole({ ...role, name: e.target.value })} /></Field>
        <div className="mt-4 grid gap-2 sm:grid-cols-2">
          {(perms.data || []).map((p) => (
            <Toggle key={p.code} checked={role.permissions.includes(p.code)} label={p.description} description={p.code}
              onChange={(v) => setRole({ ...role, permissions: v ? [...role.permissions, p.code] : role.permissions.filter((x) => x !== p.code) })} />
          ))}
        </div>
        <p className="mt-3 text-xs text-slate-500">Solo puedes conceder permisos que tú mismo tienes.</p>
        <div className="mt-3"><ErrorBox error={addRole.error} /></div>
      </Modal>
    </>
  );
}

// ================================================================ business settings
const FIELD_MODES = { required: "Obligatorio", optional: "Opcional", hidden: "No pedir" };

export function BusinessSettings() {
  const qc = useQueryClient();
  const toast = useToast();
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["business"], queryFn: () => api("/business") });
  const [f, setF] = useState<any | null>(null);
  useEffect(() => { if (q.data) setF({ ...q.data }); }, [q.data]);
  const save = useMutation({
    mutationFn: () => {
      const keys = ["name", "legal_name", "tax_id", "sector", "description", "address", "city", "country", "phone", "email", "website", "timezone", "locale", "primary_color", "secondary_color", "text_color", "registration_fields", "privacy_policy_url"];
      return api("/business", { method: "PATCH", body: Object.fromEntries(keys.map((k) => [k, f[k] === "" ? null : f[k]])) });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["business"] }); qc.invalidateQueries({ queryKey: ["business", "context"] }); toast.ok("Ajustes guardados"); },
  });
  const upload = useMutation({
    mutationFn: ({ kind, file }: { kind: "logo" | "card-image"; file: File }) => { const form = new FormData(); form.append("file", file); return api(`/business/${kind}`, { form }); },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["business"] }); toast.ok("Imagen guardada"); },
    onError: (e) => toast.error(e),
  });
  if (q.isLoading || !f) return q.error ? <ErrorBox error={q.error} /> : <Spinner />;
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const text = (k: string, label: string, type = "text") => <Field label={label}><Input type={type} value={f[k] || ""} onChange={(e) => set(k, e.target.value)} /></Field>;

  return (
    <>
      <PageHeader title="Ajustes del negocio" actions={<Button loading={save.isPending} onClick={() => save.mutate()}>Guardar cambios</Button>} />
      <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
        <div className="space-y-6">
          <Card title="Datos del negocio">
            <div className="grid gap-4 sm:grid-cols-2">
              {text("name", "Nombre comercial")}{text("sector", "Sector")}{text("legal_name", "Razón social")}{text("tax_id", "NIF/CIF")}
              {text("address", "Dirección")}{text("city", "Ciudad")}{text("phone", "Teléfono")}{text("email", "Email", "email")}
              {text("website", "Web", "url")}{text("privacy_policy_url", "Política de privacidad (URL)", "url")}
              <div className="sm:col-span-2"><Field label="Descripción"><Textarea value={f.description || ""} onChange={(e) => set("description", e.target.value)} /></Field></div>
            </div>
          </Card>
          <Card title="Colores de marca">
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label="Principal"><ColorInput value={f.primary_color} onChange={(v) => set("primary_color", v)} /></Field>
              <Field label="Acento"><ColorInput value={f.secondary_color} onChange={(v) => set("secondary_color", v)} /></Field>
              <Field label="Texto"><ColorInput value={f.text_color} onChange={(v) => set("text_color", v)} /></Field>
            </div>
          </Card>
          <Card title="Formulario de registro de clientes">
            <div className="grid gap-4 sm:grid-cols-4">
              {(["name", "email", "phone", "birthdate"] as const).map((k) => (
                <Field key={k} label={{ name: "Nombre", email: "Email", phone: "Teléfono", birthdate: "Cumpleaños" }[k]}>
                  <Select value={f.registration_fields[k]} onChange={(e) => set("registration_fields", { ...f.registration_fields, [k]: e.target.value })}>
                    {Object.entries(FIELD_MODES).map(([m, l]) => <option key={m} value={m}>{l}</option>)}
                  </Select>
                </Field>
              ))}
            </div>
            <p className="mt-3 text-xs text-slate-500">Se debe pedir al menos email o teléfono para identificar al cliente.</p>
          </Card>
          <ErrorBox error={save.error} />
        </div>
        <aside className="space-y-6">
          <Card title="Imágenes">
            <div className="space-y-4">
              <div className="flex items-center gap-3">
                {q.data.logo_url ? <img src={q.data.logo_url} alt="Logotipo" className="size-14 rounded-lg border border-slate-200 object-cover" /> : <div className="size-14 rounded-lg bg-cream-100" />}
                <FileButton label={q.data.logo_url ? "Cambiar logotipo" : "Subir logotipo"} onFile={(file) => upload.mutate({ kind: "logo", file })} />
              </div>
              <div>
                {q.data.card_image_url && <img src={q.data.card_image_url} alt="Cabecera" className="mb-2 w-full rounded-lg border border-slate-200" />}
                <FileButton label="Imagen de cabecera de la tarjeta" onFile={(file) => upload.mutate({ kind: "card-image", file })} />
                <p className="mt-1 text-xs text-slate-500">Recomendado 1125×432 px. Se usa en Apple y Google Wallet.</p>
              </div>
            </div>
          </Card>
          {can("qr.download") && (
            <Card title="QR de captación">
              <p className="text-sm text-slate-600">Imprímelo en el mostrador: el cliente lo escanea, se registra y recibe su tarjeta.</p>
              <a href={q.data.registration_url} target="_blank" rel="noreferrer" className="mt-2 flex items-center gap-1 truncate text-xs text-plum-600 hover:underline">{q.data.registration_url} <ExternalLink className="size-3 shrink-0" /></a>
              <div className="mt-3 flex gap-2">
                <Button size="sm" variant="secondary" icon={<Download className="size-3.5" />} onClick={() => download("/business/qr?fmt=png", `qr-${q.data.slug}.png`).then(() => qc.invalidateQueries({ queryKey: ["business"] })).catch(toast.error)}>PNG</Button>
                <Button size="sm" variant="secondary" icon={<Download className="size-3.5" />} onClick={() => download("/business/qr?fmt=svg", `qr-${q.data.slug}.svg`).catch(toast.error)}>SVG (imprenta)</Button>
              </div>
            </Card>
          )}
        </aside>
      </div>
    </>
  );
}

function FileButton({ label, onFile }: { label: string; onFile: (f: File) => void }) {
  return (
    <label className="inline-flex cursor-pointer">
      <input type="file" accept="image/png,image/jpeg,image/webp" className="hidden" onChange={(e) => { const file = e.target.files?.[0]; if (file) onFile(file); e.target.value = ""; }} />
      <span className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium shadow-sm hover:bg-slate-50"><Upload className="size-4" /> {label}</span>
    </label>
  );
}

// ================================================================ billing
const SUB: Record<string, string> = { trialing: "En periodo de prueba", active: "Activa", manual: "Gestionada manualmente", past_due: "Pago pendiente", canceled: "Cancelada", incomplete: "Incompleta", unpaid: "Impagada" };

export function Billing() {
  const toast = useToast();
  const q = useQuery({ queryKey: ["billing"], queryFn: () => api("/billing/status") });
  const ctx = useQuery({ queryKey: ["business", "context"], queryFn: () => api("/business/context") });
  const go = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => api(path, { method: "POST", body: body ?? {} }),
    onSuccess: (r) => { window.location.href = r.url; },
    onError: (e) => toast.error(e),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const s = q.data.subscription;
  const current = ctx.data?.plan?.code;
  return (
    <>
      <PageHeader title="Plan y facturación"
        actions={s?.managed_by_stripe && <Button variant="secondary" loading={go.isPending} onClick={() => go.mutate({ path: "/billing/portal" })}>Gestionar pago y facturas</Button>} />
      {!q.data.stripe_configured && <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">El pago online todavía no está activado en la plataforma. Para cambiar de plan, contacta con soporte.</div>}
      {s && (
        <Card className="mb-6">
          <div className="flex flex-wrap items-center gap-6 text-sm">
            <div><div className="text-xs text-slate-500">Plan actual</div><div className="font-display text-xl font-semibold capitalize text-navy-900">{s.plan_code}</div></div>
            <div><div className="text-xs text-slate-500">Estado</div><div className="font-medium">{SUB[s.status] || s.status}</div></div>
            {s.trial_end && <div><div className="text-xs text-slate-500">Fin de la prueba</div><div>{fmtDate(s.trial_end)}</div></div>}
            {s.current_period_end && <div><div className="text-xs text-slate-500">{s.cancel_at_period_end ? "Se cancela el" : "Próxima renovación"}</div><div>{fmtDate(s.current_period_end)}</div></div>}
          </div>
        </Card>
      )}
      <div className="grid gap-4 lg:grid-cols-3">
        {q.data.plans.map((p: any) => (
          <Card key={p.code} className={cx(p.code === current && "ring-2 ring-plum-600")}>
            <div className="flex items-center justify-between"><h3 className="font-semibold">{p.name}</h3>{p.code === current && <Badge tone="blue">Tu plan</Badge>}</div>
            <div className="mt-2 font-display text-3xl font-semibold text-navy-900">{fmtMoney(p.price_monthly_cents, p.currency)}<span className="text-sm font-normal text-slate-500"> /mes</span></div>
            {p.description && <p className="mt-2 text-sm text-slate-600">{p.description}</p>}
            <ul className="mt-4 space-y-1 text-sm text-slate-600">
              <li>{p.limits.max_customers == null ? "Clientes ilimitados" : `Hasta ${p.limits.max_customers.toLocaleString("es-ES")} clientes`}</li>
              <li>{p.limits.max_employees == null ? "Empleados ilimitados" : `${p.limits.max_employees} empleados`}</li>
              <li>{p.features.marketing ? `Campañas (${p.limits.max_campaigns_month ?? "∞"}/mes)` : "Sin campañas"}</li>
              <li>{p.features.automations ? "Automatizaciones" : "Sin automatizaciones"}</li>
              <li>{p.features.multichannel ? "Email, SMS y WhatsApp" : "Email"}</li>
            </ul>
            {p.code !== current && (
              <Button className="mt-5 w-full" variant={p.purchasable ? "primary" : "secondary"} disabled={!p.purchasable || !q.data.stripe_configured} loading={go.isPending}
                onClick={() => go.mutate({ path: "/billing/checkout", body: { plan_code: p.code } })}>
                {p.purchasable && q.data.stripe_configured ? "Cambiar a este plan" : "Contacta con soporte"}
              </Button>
            )}
          </Card>
        ))}
      </div>
    </>
  );
}

// ================================================================ support
const CATS: Record<string, string> = { general: "General", billing: "Facturación", wallet: "Wallet", campaigns: "Campañas", technical: "Técnico", privacy: "Privacidad / RGPD", other: "Otro" };
const TST: Record<string, { label: string; tone: "blue" | "amber" | "green" | "gray" }> = { open: { label: "Abierta", tone: "blue" }, pending: { label: "Respondida", tone: "amber" }, resolved: { label: "Resuelta", tone: "green" }, closed: { label: "Cerrada", tone: "gray" } };
export { CATS as SUPPORT_CATEGORIES, TST as TICKET_STATUS };

export function Support() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["support"], queryFn: () => api<any[]>("/support/tickets") });
  const [kbq, setKbq] = useState("");
  const kb = useQuery({ queryKey: ["kb", kbq], queryFn: () => api<any[]>(`/support/kb${kbq ? `?q=${encodeURIComponent(kbq)}` : ""}`) });
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [article, setArticle] = useState<any | null>(null);
  const [f, setF] = useState({ subject: "", category: "general", priority: "normal", body: "" });
  const create = useMutation({
    mutationFn: () => api("/support/tickets", { body: f }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["support"] }); setCreating(false); setF({ subject: "", category: "general", priority: "normal", body: "" }); setOpen(r.id); },
  });
  return (
    <>
      <PageHeader title="Soporte" description="Escríbenos y te respondemos aquí mismo." actions={<Button icon={<Plus className="size-4" />} onClick={() => setCreating(true)}>Nueva solicitud</Button>} />
      <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
        <Card title="Tus solicitudes" padded={false}>
          {list.isLoading ? <Spinner /> : !list.data?.length ? <Empty icon={<LifeBuoy className="size-5" />} title="Sin solicitudes" /> : (
            <Table head={["Asunto", "Categoría", "Estado", "Actualizada"]}>
              {list.data.map((t) => (
                <tr key={t.id} className="cursor-pointer hover:bg-cream-50" onClick={() => setOpen(t.id)}>
                  <Td className="font-medium text-slate-900">{t.subject}</Td><Td>{CATS[t.category]}</Td>
                  <Td><Badge tone={TST[t.status]?.tone}>{TST[t.status]?.label}</Badge></Td><Td>{fmtDateTime(t.updated_at)}</Td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
        <Card title={<span className="flex items-center gap-2"><BookOpen className="size-4" /> Centro de ayuda</span>}>
          <Input placeholder="Buscar en la ayuda" value={kbq} onChange={(e) => setKbq(e.target.value)} />
          <ul className="mt-3 divide-y divide-slate-100">
            {!kb.data?.length && <li className="py-3 text-sm text-slate-500">Sin artículos todavía.</li>}
            {(kb.data || []).map((a) => <li key={a.id}><button className="w-full py-2 text-left text-sm text-slate-700 hover:text-plum-600" onClick={() => setArticle(a)}>{a.title}</button></li>)}
          </ul>
        </Card>
      </div>
      <Modal open={creating} onClose={() => setCreating(false)} title="Nueva solicitud"
        footer={<><Button variant="secondary" onClick={() => setCreating(false)}>Cancelar</Button><Button loading={create.isPending} onClick={() => create.mutate()}>Enviar</Button></>}>
        <div className="space-y-3">
          <Field label="Asunto"><Input value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} /></Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Categoría"><Select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{Object.entries(CATS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
            <Field label="Prioridad"><Select value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })}><option value="low">Baja</option><option value="normal">Normal</option><option value="high">Alta</option></Select></Field>
          </div>
          <Field label="Describe el problema"><Textarea rows={5} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></Field>
          <ErrorBox error={create.error} />
        </div>
      </Modal>
      {open && <TicketThread id={open} base="/support/tickets" onClose={() => setOpen(null)} />}
      <Modal open={!!article} onClose={() => setArticle(null)} title={article?.title || ""} wide>
        <div className="whitespace-pre-wrap text-sm leading-relaxed text-slate-700">{article?.body_md}</div>
      </Modal>
    </>
  );
}

export function TicketThread({ id, base, onClose, platform }: { id: string; base: string; onClose: () => void; platform?: boolean }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["ticket", id], queryFn: () => api(`${base}/${id}`) });
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const reply = useMutation({
    mutationFn: () => api(`${base}/${id}/reply`, { body: platform ? { body, internal } : { body } }),
    onSuccess: () => { setBody(""); qc.invalidateQueries({ queryKey: ["ticket", id] }); qc.invalidateQueries({ queryKey: ["support"] }); qc.invalidateQueries({ queryKey: ["platform", "support"] }); },
  });
  const patch = useMutation({
    mutationFn: (b: unknown) => api(`${base}/${id}`, { method: "PATCH", body: b }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["ticket", id] }); qc.invalidateQueries({ queryKey: ["platform", "support"] }); },
  });
  const t = q.data;
  return (
    <Modal open onClose={onClose} wide title={t ? t.subject : "Solicitud"}
      footer={t?.status !== "closed" ? <>{platform && <Toggle checked={internal} onChange={setInternal} label="Nota interna" />}<Button loading={reply.isPending} disabled={!body.trim()} onClick={() => reply.mutate()}>{internal ? "Guardar nota" : "Responder"}</Button></> : undefined}>
      {q.isLoading ? <Spinner /> : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2 text-xs text-slate-500">
            {platform && <span className="font-medium text-slate-800">{t.tenant_name}</span>}
            <Badge tone={TST[t.status]?.tone}>{TST[t.status]?.label}</Badge><span>{CATS[t.category]}</span><span>Prioridad {t.priority}</span>
            {platform && (
              <div className="ml-auto flex gap-2">
                <Select className="h-8 w-32 text-xs" value={t.priority} onChange={(e) => patch.mutate({ priority: e.target.value })}><option value="low">Baja</option><option value="normal">Normal</option><option value="high">Alta</option><option value="urgent">Urgente</option></Select>
                <Select className="h-8 w-32 text-xs" value={t.status} onChange={(e) => patch.mutate({ status: e.target.value })}>{Object.entries(TST).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</Select>
              </div>
            )}
          </div>
          <ul className="space-y-3">
            {t.thread.map((m: any) => (
              <li key={m.id} className={cx("rounded-xl p-3 text-sm", m.is_internal ? "border border-amber-200 bg-amber-50" : m.from_platform ? "bg-steel-100" : "bg-cream-100")}>
                <div className="mb-1 flex justify-between text-xs text-slate-500"><span className="font-medium text-slate-700">{m.author || "—"}{m.from_platform && " · Soporte"}{m.is_internal && " · Nota interna"}</span><span>{fmtDateTime(m.created_at)}</span></div>
                <p className="whitespace-pre-wrap text-slate-800">{m.body}</p>
              </li>
            ))}
          </ul>
          {t.status !== "closed" && <div className="mt-4"><Textarea rows={3} placeholder="Escribe tu mensaje…" value={body} onChange={(e) => setBody(e.target.value)} /></div>}
          <div className="mt-2"><ErrorBox error={reply.error} /></div>
        </>
      )}
    </Modal>
  );
}
