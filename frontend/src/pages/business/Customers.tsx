import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router";
import { ArrowLeft, Download, ExternalLink, Plus, RotateCcw, Search, ShieldAlert, Users } from "lucide-react";
import { api, download, newIdempotencyKey } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { TX_LABELS, fmtDate, fmtDateTime, relative } from "../../lib/format";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, Modal, PageHeader, Pagination, Select, Spinner, Table, Td, Textarea, Toggle, useToast } from "../../components/ui";

const CH = { email: "Email", sms: "SMS", whatsapp: "WhatsApp" } as const;

export function Customers() {
  const { can } = useAuth();
  const toast = useToast();
  const nav = useNavigate();
  const [filter, setFilter] = useState("all");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const filters = useQuery({ queryKey: ["customers", "filters"], queryFn: () => api<{ key: string; label: string }[]>("/customers/filters") });
  const params = new URLSearchParams({ filter, page: String(page), sort: "-created_at" });
  if (q.trim()) params.set("q", q.trim());
  const list = useQuery({ queryKey: ["customers", filter, q, page], queryFn: () => api(`/customers?${params}`) });

  return (
    <>
      <PageHeader title="Clientes" description="Tu CRM: filtra, busca y gestiona clientes y sus consentimientos."
        actions={<>
          {can("customers.export") && <Button variant="secondary" icon={<Download className="size-4" />} onClick={() => download(`/customers/export/csv?filter=${filter}`, "clientes.csv").catch(toast.error)}>Exportar CSV</Button>}
          {can("customers.manage") && <Button icon={<Plus className="size-4" />} onClick={() => setCreating(true)}>Nuevo cliente</Button>}
        </>} />
      <Card padded={false}>
        <div className="flex flex-col gap-2 border-b border-slate-100 p-4 sm:flex-row">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-3 size-4 text-slate-400" />
            <Input className="pl-9" placeholder="Buscar por nombre, email o teléfono" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
          </div>
          <Select className="sm:w-64" value={filter} onChange={(e) => { setFilter(e.target.value); setPage(1); }}>
            {(filters.data || [{ key: "all", label: "Todos" }]).map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
          </Select>
        </div>
        {list.isLoading ? <Spinner /> : list.error ? <div className="p-4"><ErrorBox error={list.error} /></div> : !list.data.items.length ? (
          <Empty icon={<Users className="size-5" />} title="No hay clientes en esta vista" description="Comparte tu QR de captación o registra clientes desde el mostrador." />
        ) : (
          <>
            <Table head={["Cliente", "Saldo", "Visitas", "Última visita", "Recompensas", "Consentimientos", "Alta"]}>
              {list.data.items.map((c: any) => (
                <tr key={c.id} className="cursor-pointer hover:bg-cream-50" onClick={() => nav(`/app/clientes/${c.id}`)}>
                  <Td><div className="font-medium text-slate-900">{c.name || "Sin nombre"}</div><div className="text-xs text-slate-500">{c.email || c.phone || "—"}</div></Td>
                  <Td className="tabular-nums">{c.stamps == null ? "—" : c.points ? `${c.points} pts` : c.stamps ? `${c.stamps} ${c.stamps === 1 ? "sello" : "sellos"}` : "0"}</Td>
                  <Td className="tabular-nums">{c.visits_count}</Td>
                  <Td>{relative(c.last_visit_at)}</Td>
                  <Td>{c.rewards_available > 0 ? <Badge tone="blue">{c.rewards_available} pendiente{c.rewards_available > 1 ? "s" : ""}</Badge> : "—"}</Td>
                  <Td><div className="flex gap-1">{(Object.keys(CH) as (keyof typeof CH)[]).filter((k) => c.consents[k]).map((k) => <Badge key={k} tone="green">{CH[k]}</Badge>)}</div></Td>
                  <Td>{fmtDate(c.created_at)}</Td>
                </tr>
              ))}
            </Table>
            <Pagination page={page} pageSize={list.data.page_size} total={list.data.total} onPage={setPage} />
          </>
        )}
      </Card>
      {creating && <NewCustomer onClose={() => setCreating(false)} />}
    </>
  );
}

function NewCustomer({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [f, setF] = useState({ name: "", email: "", phone: "", birthdate: "", consent_email: false, consent_sms: false, consent_whatsapp: false, terms_confirmed: false });
  const save = useMutation({
    mutationFn: () => api("/customers", { body: { ...f, name: f.name || null, email: f.email || null, phone: f.phone || null, birthdate: f.birthdate || null } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["customers"] }); onClose(); nav(`/app/clientes/${r.id}`); },
  });
  return (
    <Modal open onClose={onClose} title="Registrar cliente en el mostrador"
      footer={<><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button disabled={!f.terms_confirmed} loading={save.isPending} onClick={() => save.mutate()}>Registrar</Button></>}>
      <div className="space-y-3">
        <Field label="Nombre"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Email"><Input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Teléfono"><Input type="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
        </div>
        <Field label="Fecha de nacimiento"><Input type="date" value={f.birthdate} onChange={(e) => setF({ ...f, birthdate: e.target.value })} /></Field>
        <div className="space-y-2 rounded-lg bg-cream-50 p-3">
          <p className="text-xs font-medium text-slate-600">Comunicaciones comerciales (solo si el cliente lo acepta expresamente)</p>
          <Toggle checked={f.consent_email} onChange={(v) => setF({ ...f, consent_email: v })} label="Acepta recibir emails" />
          <Toggle checked={f.consent_sms} onChange={(v) => setF({ ...f, consent_sms: v })} label="Acepta recibir SMS" />
          <Toggle checked={f.consent_whatsapp} onChange={(v) => setF({ ...f, consent_whatsapp: v })} label="Acepta recibir WhatsApp" />
        </div>
        <Toggle checked={f.terms_confirmed} onChange={(v) => setF({ ...f, terms_confirmed: v })} label="El cliente ha leído y aceptado las condiciones del programa y la política de privacidad" />
        <ErrorBox error={save.error} />
      </div>
    </Modal>
  );
}

export function CustomerDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["customer", id], queryFn: () => api(`/customers/${id}`) });
  const [editing, setEditing] = useState(false);
  const [erasing, setErasing] = useState(false);
  const [correcting, setCorrecting] = useState<any | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["customer", id] });
  const consent = useMutation({
    mutationFn: (b: { channel: string; granted: boolean }) => api(`/customers/${id}/consents`, { body: b }),
    onSuccess: () => { refresh(); toast.ok("Consentimiento actualizado"); },
    onError: (e) => toast.error(e),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const { customer: c, cards, transactions, consent_history, communications } = q.data;
  const erased = c.status === "erased";

  async function exportData() {
    try {
      const data = await api(`/customers/${id}/export`);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `cliente-${id}.json`;
      a.click();
    } catch (e) { toast.error(e); }
  }

  return (
    <>
      <Link to="/app/clientes" className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800"><ArrowLeft className="size-4" /> Clientes</Link>
      <PageHeader title={c.name || "Cliente sin nombre"} description={erased ? "Datos personales suprimidos (RGPD art. 17)." : `${c.visits_count} visitas · última ${relative(c.last_visit_at)} · alta ${fmtDate(c.created_at)} (${c.source})`}
        actions={!erased && <>
          {can("customers.manage") && <Button variant="secondary" onClick={() => setEditing(true)}>Editar</Button>}
          {can("customers.privacy") && <Button variant="secondary" icon={<Download className="size-4" />} onClick={exportData}>Exportar datos</Button>}
          {can("customers.privacy") && <Button variant="danger" icon={<ShieldAlert className="size-4" />} onClick={() => setErasing(true)}>Suprimir datos</Button>}
        </>} />
      <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
        <div className="space-y-6">
          {cards.map((k: any) => (
            <Card key={k.card_id} title={`${k.program.name} · ${k.serial}`} action={<a href={k.card_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs font-medium text-plum-600 hover:underline">Ver tarjeta <ExternalLink className="size-3" /></a>}>
              <div className="flex flex-wrap gap-6 text-sm">
                <div><div className="text-xs text-slate-500">Saldo</div><div className="text-xl font-semibold tabular-nums">{k.program.type === "stamps" || k.program.type === "visits" ? `${k.stamps_balance} / ${k.program.stamps_required}` : `${k.points_balance} pts`}</div></div>
                <div><div className="text-xs text-slate-500">Estado</div><div className="mt-1"><Badge tone={k.status === "active" ? "green" : "gray"}>{k.status}</Badge></div></div>
                <div><div className="text-xs text-slate-500">Recompensas</div><div className="mt-1">{k.available_rewards.length ? k.available_rewards.map((r: any) => <Badge key={r.id} tone="blue">{r.name}</Badge>) : "—"}</div></div>
              </div>
            </Card>
          ))}
          <Card title="Historial de operaciones" padded={false}>
            {!transactions.length ? <p className="p-5 text-sm text-slate-500">Sin operaciones.</p> : (
              <Table head={["Fecha", "Operación", "Cambio", "Saldo", "Motivo", ""]}>
                {transactions.map((t: any) => (
                  <tr key={t.id}>
                    <Td>{fmtDateTime(t.created_at)}</Td>
                    <Td>{TX_LABELS[t.type] || t.type}{t.reverses_id && <Badge tone="amber">Corrección</Badge>}</Td>
                    <Td className="tabular-nums">{t.stamps_delta ? `${t.stamps_delta > 0 ? "+" : ""}${t.stamps_delta} sellos` : t.points_delta ? `${t.points_delta > 0 ? "+" : ""}${t.points_delta} pts` : "—"}</Td>
                    <Td className="tabular-nums">{t.stamps_after ?? t.points_after}</Td>
                    <Td className="max-w-[200px] truncate text-xs text-slate-500">{t.reason || "—"}</Td>
                    <Td>{can("transactions.correct") && !t.reverses_id && (t.stamps_delta || t.points_delta) ? <Button size="sm" variant="ghost" icon={<RotateCcw className="size-3.5" />} onClick={() => setCorrecting(t)}>Corregir</Button> : null}</Td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>
          <Card title="Comunicaciones enviadas" padded={false}>
            {!communications.length ? <p className="p-5 text-sm text-slate-500">Ninguna.</p> : (
              <Table head={["Fecha", "Canal", "Tipo", "Estado"]}>
                {communications.map((m: any, i: number) => <tr key={i}><Td>{fmtDateTime(m.created_at)}</Td><Td>{CH[m.channel as keyof typeof CH] || m.channel}</Td><Td>{m.kind}</Td><Td>{m.status}{m.error && <span className="ml-1 text-xs text-red-600">{m.error}</span>}</Td></tr>)}
              </Table>
            )}
          </Card>
        </div>
        <aside className="space-y-6">
          <Card title="Contacto">
            <dl className="space-y-2 text-sm">
              {[["Email", c.email], ["Teléfono", c.phone], ["Cumpleaños", c.birthdate ? fmtDate(c.birthdate) : null], ["Condiciones", c.terms_accepted_at ? `${fmtDate(c.terms_accepted_at)} (v${c.terms_version})` : null]].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3"><dt className="text-slate-500">{k}</dt><dd className="truncate text-right">{v || "—"}</dd></div>
              ))}
            </dl>
            {c.tags?.length > 0 && <div className="mt-3 flex flex-wrap gap-1">{c.tags.map((t: string) => <Badge key={t}>{t}</Badge>)}</div>}
            {c.notes && <p className="mt-3 whitespace-pre-wrap rounded-lg bg-cream-50 p-3 text-xs text-slate-600">{c.notes}</p>}
          </Card>
          {!erased && (
            <Card title="Consentimientos">
              <div className="space-y-3">
                {(Object.keys(CH) as (keyof typeof CH)[]).map((k) => (
                  <Toggle key={k} checked={c.consents[k]} label={CH[k]}
                    description={!c.consents[k] && !can("customers.privacy") ? "Solo el cliente o el propietario pueden activarlo" : undefined}
                    onChange={(v) => (v && !can("customers.privacy")) ? toast.error("Solo el propietario puede registrar un consentimiento en nombre del cliente") : consent.mutate({ channel: k, granted: v })} />
                ))}
              </div>
              <h4 className="mt-5 mb-2 text-xs font-semibold uppercase tracking-wider text-slate-500">Historial (prueba de consentimiento)</h4>
              <ul className="space-y-2 text-xs">
                {consent_history.map((h: any, i: number) => (
                  <li key={i} className="rounded-lg border border-slate-100 p-2">
                    <div className="flex justify-between"><span className="font-medium">{CH[h.channel as keyof typeof CH] || h.channel} · {h.granted ? "Concedido" : "Retirado"}</span><span className="text-slate-400">{fmtDateTime(h.created_at)}</span></div>
                    <div className="text-slate-500">Origen: {h.source} · versión {h.version}{h.ip ? ` · IP ${h.ip}` : ""}</div>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </aside>
      </div>
      {editing && <EditCustomer c={c} onClose={() => { setEditing(false); refresh(); }} />}
      {correcting && <CorrectTx tx={correcting} onClose={() => { setCorrecting(null); refresh(); }} />}
      {erasing && <EraseCustomer id={id!} onDone={() => { setErasing(false); refresh(); }} onClose={() => setErasing(false)} />}
    </>
  );
}

function EditCustomer({ c, onClose }: { c: any; onClose: () => void }) {
  const [f, setF] = useState({ name: c.name || "", email: c.email || "", phone: c.phone || "", birthdate: c.birthdate || "", notes: c.notes || "", tags: (c.tags || []).join(", ") });
  const save = useMutation({
    mutationFn: () => api(`/customers/${c.id}`, { method: "PATCH", body: { name: f.name || null, email: f.email || null, phone: f.phone || null, birthdate: f.birthdate || null, notes: f.notes || null, tags: f.tags.split(",").map((t: string) => t.trim()).filter(Boolean) } }),
    onSuccess: onClose,
  });
  return (
    <Modal open onClose={onClose} title="Editar cliente (rectificación)" footer={<><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button loading={save.isPending} onClick={() => save.mutate()}>Guardar</Button></>}>
      <div className="space-y-3">
        <Field label="Nombre"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Email"><Input value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Teléfono"><Input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></Field>
        </div>
        <Field label="Fecha de nacimiento"><Input type="date" value={f.birthdate} onChange={(e) => setF({ ...f, birthdate: e.target.value })} /></Field>
        <Field label="Etiquetas" hint="Separadas por comas"><Input value={f.tags} onChange={(e) => setF({ ...f, tags: e.target.value })} /></Field>
        <Field label="Notas internas"><Textarea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
        <ErrorBox error={save.error} />
      </div>
    </Modal>
  );
}

export function CorrectTx({ tx, onClose }: { tx: any; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [key] = useState(newIdempotencyKey());
  const save = useMutation({ mutationFn: () => api(`/transactions/${tx.id}/correct`, { body: { reason }, headers: { "Idempotency-Key": key } }), onSuccess: onClose });
  return (
    <Modal open onClose={onClose} title="Corregir operación" footer={<><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button disabled={reason.length < 3} loading={save.isPending} onClick={() => save.mutate()}>Registrar corrección</Button></>}>
      <p className="mb-3 text-sm text-slate-600">El historial es inmutable: se añadirá una operación inversa ({TX_LABELS[tx.type] || tx.type}, {tx.stamps_delta || tx.points_delta}) con tu usuario, fecha y motivo. Queda en la auditoría.</p>
      <Field label="Motivo" required><Textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="mt-3"><ErrorBox error={save.error} /></div>
    </Modal>
  );
}

function EraseCustomer({ id, onDone, onClose }: { id: string; onDone: () => void; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [confirm, setConfirm] = useState(false);
  const save = useMutation({ mutationFn: () => api(`/customers/${id}/erase`, { body: { reason, confirm } }), onSuccess: onDone });
  return (
    <Modal open onClose={onClose} title="Suprimir datos personales" footer={<><Button variant="secondary" onClick={onClose}>Cancelar</Button><Button variant="danger" disabled={!confirm || reason.length < 3} loading={save.isPending} onClick={() => save.mutate()}>Suprimir</Button></>}>
      <p className="mb-3 text-sm text-slate-600">Se borran nombre, email, teléfono y fecha de nacimiento, se revocan sus tarjetas y consentimientos. El historial contable se conserva anonimizado. No se puede deshacer.</p>
      <Field label="Motivo (p. ej. solicitud del interesado)" required><Textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="mt-3"><Toggle checked={confirm} onChange={setConfirm} label="Confirmo la supresión definitiva" /></div>
      <div className="mt-3"><ErrorBox error={save.error} /></div>
    </Modal>
  );
}

export function Activity() {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const [type, setType] = useState("");
  const [correcting, setCorrecting] = useState<any | null>(null);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["transactions", page, type], queryFn: () => api(`/transactions?page=${page}${type ? `&type=${type}` : ""}`) });
  return (
    <>
      <PageHeader title="Movimientos" description={can("transactions.view_all") ? "Todas las operaciones del negocio." : "Tus operaciones."} />
      <Card padded={false}>
        <div className="border-b border-slate-100 p-4">
          <Select className="sm:w-64" value={type} onChange={(e) => { setType(e.target.value); setPage(1); }}>
            <option value="">Todas</option>
            {Object.entries(TX_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </Select>
        </div>
        {q.isLoading ? <Spinner /> : q.error ? <div className="p-4"><ErrorBox error={q.error} /></div> : !q.data.items.length ? <Empty title="Sin movimientos" /> : (
          <>
            <Table head={["Fecha", "Operación", "Cambio", "Antes → después", "Empleado", "Motivo", ""]}>
              {q.data.items.map((t: any) => (
                <tr key={t.id}>
                  <Td>{fmtDateTime(t.created_at)}</Td>
                  <Td>{TX_LABELS[t.type] || t.type}</Td>
                  <Td className="tabular-nums">{t.stamps_delta ? `${t.stamps_delta > 0 ? "+" : ""}${t.stamps_delta} sellos` : t.points_delta ? `${t.points_delta > 0 ? "+" : ""}${t.points_delta} pts` : "—"}</Td>
                  <Td className="tabular-nums text-xs">{t.stamps_delta ? `${t.stamps_before} → ${t.stamps_after}` : t.points_delta ? `${t.points_before} → ${t.points_after}` : "—"}</Td>
                  <Td>{t.employee_name || (t.source === "automation" ? "Automatización" : "—")}</Td>
                  <Td className="max-w-[200px] truncate text-xs text-slate-500">{t.reason || "—"}</Td>
                  <Td>{can("transactions.correct") && !t.reverses_id && (t.stamps_delta || t.points_delta) ? <Button size="sm" variant="ghost" onClick={() => setCorrecting(t)}>Corregir</Button> : null}</Td>
                </tr>
              ))}
            </Table>
            <Pagination page={page} pageSize={q.data.page_size} total={q.data.total} onPage={setPage} />
          </>
        )}
      </Card>
      {correcting && <CorrectTx tx={correcting} onClose={() => { setCorrecting(null); qc.invalidateQueries({ queryKey: ["transactions"] }); }} />}
    </>
  );
}
