import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { CheckCircle2, Copy, Download, Sparkles, Upload } from "lucide-react";
import { AIAssistant, type Proposal } from "../../components/AIAssistant";
import { api } from "../../lib/api";
import { Button, Card, ColorInput, ErrorBox, Field, Input, PageHeader, Select, Textarea, Toggle, useToast } from "../../components/ui";
import { LoyaltyCardView } from "../../components/LoyaltyCard";
import { ProgramFields, defaultProgram, programPayload, type ProgramDraft } from "../../components/ProgramFields";

const SECTORS = ["Peluquería", "Barbería", "Estética", "Cafetería", "Restaurante", "Panadería", "Clínica", "Gimnasio", "Tienda", "Otro"];
const FIELD_MODES = { required: "Obligatorio", optional: "Opcional", hidden: "No pedir" };

type Form = {
  name: string; legal_name: string; tax_id: string; sector: string; description: string; address: string; city: string;
  country: string; phone: string; email: string; website: string; timezone: string; locale: string;
  primary_color: string; secondary_color: string; text_color: string;
  registration_fields: { name: string; email: string; phone: string; birthdate: string };
  privacy_policy_url: string; admin_name: string; admin_email: string; plan_code: string; status: string; trial: boolean;
};

const initial: Form = {
  name: "", legal_name: "", tax_id: "", sector: "", description: "", address: "", city: "", country: "ES", phone: "",
  email: "", website: "", timezone: "Europe/Madrid", locale: "es",
  primary_color: "#0D1B2B", secondary_color: "#833A57", text_color: "#FFFFFF",
  registration_fields: { name: "required", email: "optional", phone: "optional", birthdate: "hidden" },
  privacy_policy_url: "", admin_name: "", admin_email: "", plan_code: "starter", status: "active", trial: true,
};

const nullIfEmpty = (o: Record<string, any>) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v === "" ? null : v]));

export function CreateBusiness() {
  const toast = useToast();
  const [f, setF] = useState<Form>(initial);
  const [program, setProgram] = useState<ProgramDraft>(defaultProgram());
  const plans = useQuery({ queryKey: ["platform", "plans"], queryFn: () => api<any[]>("/platform/plans") });
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setF((x) => ({ ...x, [k]: v }));

  const create = useMutation({
    mutationFn: () => {
      const { admin_name, admin_email, plan_code, status, trial, registration_fields, ...biz } = f;
      return api("/platform/businesses", {
        body: { ...nullIfEmpty(biz), country: f.country, timezone: f.timezone, locale: f.locale, registration_fields, admin_name, admin_email, plan_code, status, trial, program: programPayload(program) },
      });
    },
  });
  const [logoDone, setLogoDone] = useState(false);
  const [aiOpen, setAiOpen] = useState(false);
  function useProposal(p: Proposal) {
    setF((x) => ({ ...x, primary_color: p.colors.primary.toUpperCase(), secondary_color: p.colors.secondary.toUpperCase(), text_color: p.colors.text.toUpperCase() }));
    setProgram((d) => ({ ...d, name: p.program_name, type: p.program_type, stamps_required: p.stamps_required, points_per_visit: p.points_per_visit,
      points_per_currency_unit: p.points_per_euro, spend_goal_cents: p.spend_goal_euros ? p.spend_goal_euros * 100 : null, welcome_stamps: p.welcome_stamps,
      reward_description: p.reward_description, reward_expiry_days: p.reward_expiry_days, terms: p.terms,
      accumulation_rules: { ...d.accumulation_rules, cooldown_minutes: p.cooldown_minutes } }));
    toast.ok("Propuesta cargada en el formulario. Revísala antes de crear.");
  }
  const logo = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api(`/platform/businesses/${create.data.business.id}/logo`, { form });
    },
    onSuccess: () => { setLogoDone(true); toast.ok("Logotipo guardado"); },
    onError: (e) => toast.error(e),
  });

  if (create.data) {
    const r = create.data;
    const copy = (t: string) => navigator.clipboard.writeText(t).then(() => toast.ok("Copiado"));
    return (
      <>
        <PageHeader title="Negocio creado" description={`${r.business.name} ya tiene su espacio, programa, tarjeta, página de registro, QR y usuario administrador.`} />
        <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
          <div className="space-y-4">
            <Card title="Acceso del administrador">
              {r.invite_email_sent ? (
                <p className="flex items-center gap-2 text-sm text-emerald-700"><CheckCircle2 className="size-4" /> Invitación enviada por email a {f.admin_email}.</p>
              ) : (
                <p className="text-sm text-amber-800">No se envió el email de invitación{r.invite_email_error ? `: ${r.invite_email_error}` : ""}. Entrega este enlace por un canal verificado (caduca en 7 días):</p>
              )}
              {r.admin_invite_url && (
                <div className="mt-3 flex gap-2">
                  <Input readOnly value={r.admin_invite_url} className="font-mono text-xs" />
                  <Button variant="secondary" icon={<Copy className="size-4" />} onClick={() => copy(r.admin_invite_url)}>Copiar</Button>
                </div>
              )}
            </Card>
            <Card title="Página de registro de clientes">
              <div className="flex gap-2">
                <Input readOnly value={r.registration_url} className="font-mono text-xs" />
                <Button variant="secondary" icon={<Copy className="size-4" />} onClick={() => copy(r.registration_url)}>Copiar</Button>
              </div>
              <div className="mt-4 flex items-center gap-4">
                <img src={r.qr_png_url} alt="QR de captación" className="size-32 rounded-lg border border-slate-200" />
                <a href={r.qr_png_url} download><Button variant="secondary" icon={<Download className="size-4" />}>Descargar QR</Button></a>
              </div>
            </Card>
            <Card title="Logotipo (opcional)">
              <label className="inline-flex cursor-pointer">
                <input type="file" accept="image/png,image/jpeg,image/webp" className="hidden" onChange={(e) => e.target.files?.[0] && logo.mutate(e.target.files[0])} />
                <span className="inline-flex h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 text-sm font-medium shadow-sm hover:bg-slate-50">
                  <Upload className="size-4" /> {logoDone ? "Cambiar logotipo" : "Subir logotipo"}
                </span>
              </label>
              <p className="mt-2 text-xs text-slate-500">PNG, JPG o WebP. Se recodifica en el servidor y se usa en la tarjeta y en los pases de wallet.</p>
            </Card>
            <div className="flex gap-2">
              <Link to={`/admin/negocios/${r.business.id}`}><Button>Ver ficha del negocio</Button></Link>
              <Button variant="secondary" onClick={() => { create.reset(); setF(initial); setProgram(defaultProgram()); setLogoDone(false); }}>Crear otro</Button>
            </div>
          </div>
          <Preview f={f} program={program} />
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader actions={<Button type="button" variant="secondary" icon={<Sparkles className="size-4" />} onClick={() => setAiOpen(true)}>Proponer con IA</Button>} title="Crear nuevo negocio" description="Al guardar se crean automáticamente: espacio aislado, configuración, programa, tarjeta digital, página de registro, QR de captación y el primer usuario administrador." />
      <form className="grid gap-6 lg:grid-cols-[1fr_360px]" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
        <div className="space-y-6">
          <Card title="1. Datos del negocio">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Nombre comercial" required><Input value={f.name} onChange={(e) => set("name", e.target.value)} required minLength={2} maxLength={160} /></Field>
              <Field label="Sector">
                <Select value={f.sector} onChange={(e) => set("sector", e.target.value)}>
                  <option value="">Selecciona…</option>
                  {SECTORS.map((s) => <option key={s}>{s}</option>)}
                </Select>
              </Field>
              <Field label="Razón social"><Input value={f.legal_name} onChange={(e) => set("legal_name", e.target.value)} /></Field>
              <Field label="NIF/CIF"><Input value={f.tax_id} onChange={(e) => set("tax_id", e.target.value)} /></Field>
              <Field label="Dirección"><Input value={f.address} onChange={(e) => set("address", e.target.value)} /></Field>
              <Field label="Ciudad"><Input value={f.city} onChange={(e) => set("city", e.target.value)} /></Field>
              <Field label="Teléfono"><Input value={f.phone} onChange={(e) => set("phone", e.target.value)} /></Field>
              <Field label="Email del negocio"><Input type="email" value={f.email} onChange={(e) => set("email", e.target.value)} /></Field>
              <Field label="Web"><Input type="url" placeholder="https://" value={f.website} onChange={(e) => set("website", e.target.value)} /></Field>
              <Field label="Política de privacidad (URL)" hint="Se enlaza en la página de registro."><Input type="url" placeholder="https://" value={f.privacy_policy_url} onChange={(e) => set("privacy_policy_url", e.target.value)} /></Field>
              <Field label="País (ISO)"><Input value={f.country} maxLength={2} onChange={(e) => set("country", e.target.value.toUpperCase())} /></Field>
              <Field label="Idioma">
                <Select value={f.locale} onChange={(e) => set("locale", e.target.value)}>
                  <option value="es">Español</option><option value="fr">Français</option><option value="en">English</option><option value="ar">العربية</option>
                </Select>
              </Field>
              <div className="sm:col-span-2"><Field label="Descripción"><Textarea value={f.description} onChange={(e) => set("description", e.target.value)} /></Field></div>
            </div>
          </Card>

          <Card title="2. Administrador y plan">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Nombre del administrador" required><Input value={f.admin_name} onChange={(e) => set("admin_name", e.target.value)} required minLength={2} /></Field>
              <Field label="Email del administrador" required hint="Recibirá la invitación para crear su contraseña."><Input type="email" value={f.admin_email} onChange={(e) => set("admin_email", e.target.value)} required /></Field>
              <Field label="Plan">
                <Select value={f.plan_code} onChange={(e) => set("plan_code", e.target.value)}>
                  {(plans.data || []).filter((p) => p.is_active).map((p) => <option key={p.code} value={p.code}>{p.name} · {(p.price_monthly_cents / 100).toFixed(0)} €/mes</option>)}
                </Select>
              </Field>
              <Field label="Estado inicial">
                <Select value={f.status} onChange={(e) => set("status", e.target.value)}>
                  <option value="active">Activo</option><option value="pending">Pendiente</option>
                </Select>
              </Field>
              <div className="sm:col-span-2"><Toggle checked={f.trial} onChange={(v) => set("trial", v)} label="Empezar con periodo de prueba" description="Usa los días de prueba configurados en el plan." /></div>
            </div>
          </Card>

          <Card title="3. Programa de fidelización">
            <ProgramFields value={program} onChange={setProgram} />
          </Card>

          <Card title="4. Diseño de la tarjeta y registro">
            <div className="grid gap-4 sm:grid-cols-3">
              <Field label="Color principal"><ColorInput value={f.primary_color} onChange={(v) => set("primary_color", v)} /></Field>
              <Field label="Color de acento"><ColorInput value={f.secondary_color} onChange={(v) => set("secondary_color", v)} /></Field>
              <Field label="Color del texto"><ColorInput value={f.text_color} onChange={(v) => set("text_color", v)} /></Field>
            </div>
            <div className="mt-5 grid gap-4 sm:grid-cols-4">
              {(["name", "email", "phone", "birthdate"] as const).map((k) => (
                <Field key={k} label={{ name: "Nombre", email: "Email", phone: "Teléfono", birthdate: "Cumpleaños" }[k]}>
                  <Select value={f.registration_fields[k]} onChange={(e) => set("registration_fields", { ...f.registration_fields, [k]: e.target.value })}>
                    {Object.entries(FIELD_MODES).map(([m, l]) => <option key={m} value={m}>{l}</option>)}
                  </Select>
                </Field>
              ))}
            </div>
          </Card>

          <ErrorBox error={create.error} />
          <div className="flex justify-end gap-2">
            <Link to="/admin/negocios"><Button type="button" variant="secondary">Cancelar</Button></Link>
            <Button type="submit" size="lg" loading={create.isPending}>Crear negocio</Button>
          </div>
        </div>
        <Preview f={f} program={program} />
      </form>
      <AIAssistant open={aiOpen} onClose={() => setAiOpen(false)} mode="platform" initial={{ name: f.name, sector: f.sector, city: f.city, description: f.description }} onUse={useProposal} />
    </>
  );
}

function Preview({ f, program }: { f: Form; program: ProgramDraft }) {
  return (
    <aside className="lg:sticky lg:top-6 lg:self-start">
      <div className="mb-2 text-xs font-medium uppercase tracking-wider text-slate-500">Vista previa de la tarjeta</div>
      <LoyaltyCardView businessName={f.name || "Tu negocio"} programName={program.name} primary={f.primary_color} secondary={f.secondary_color}
        text={f.text_color} type={program.type} stampsRequired={program.stamps_required} stamps={program.welcome_stamps}
        points={program.welcome_points} rewardText={program.reward_description} customerName="Nombre del cliente" />
      <p className="mt-3 text-xs text-slate-500">Vista web de referencia. Los pases reales de Apple Wallet y Google Wallet se generan en el servidor con estos mismos datos cuando las credenciales están configuradas.</p>
    </aside>
  );
}
