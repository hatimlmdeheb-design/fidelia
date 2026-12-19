import { useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { Button, ErrorBox, Field, Input, Spinner } from "../../components/ui";
import { LoyaltyCardView } from "../../components/LoyaltyCard";

type Page = {
  business: { name: string; logo_url: string | null; primary_color: string; secondary_color: string; text_color: string; city: string | null; description: string | null; privacy_policy_url: string | null };
  program: { name: string; type: string; stamps_required: number | null; points_per_visit: number | null; reward_description: string | null; welcome_stamps: number; welcome_points: number; terms: string | null; rewards: { name: string; cost: number }[] };
  fields: Record<string, "required" | "optional" | "hidden">;
  consents: Record<"email" | "sms" | "whatsapp", string>;
  terms_text: string;
};

export function Register() {
  const { slug } = useParams();
  const nav = useNavigate();
  const q = useQuery({ queryKey: ["public", slug], queryFn: () => api<Page>(`/public/b/${slug}`), retry: false });
  const [form, setForm] = useState({ name: "", email: "", phone: "", birthdate: "", website: "" });
  const [terms, setTerms] = useState(false);
  const [consents, setConsents] = useState({ email: false, sms: false, whatsapp: false });
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  if (q.isLoading) return <Spinner />;
  if (q.error || !q.data) return <div className="flex min-h-screen items-center justify-center p-6 text-center text-slate-600">Este programa de fidelización no está disponible.</div>;
  const { business: b, program: p, fields } = q.data;
  const show = (f: string) => (fields[f] || (f === "birthdate" ? "hidden" : "optional")) !== "hidden";
  const req = (f: string) => fields[f] === "required";

  async function submit(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const r = await api<{ serial: string; access_key: string }>(`/public/b/${slug}/register`, {
        body: {
          name: form.name || null, email: form.email || null, phone: form.phone || null, birthdate: form.birthdate || null,
          accept_terms: terms, consent_email: consents.email, consent_sms: consents.sms, consent_whatsapp: consents.whatsapp, website: form.website,
        },
      });
      nav(`/tarjeta/${r.serial}?k=${r.access_key}&nueva=1`);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }
  const stamps = p.type === "stamps" || p.type === "visits";
  return (
    <div className="min-h-screen" style={{ background: `linear-gradient(180deg, ${b.primary_color} 0, ${b.primary_color} 260px, #FBF9F5 260px)` }}>
      <div className="mx-auto max-w-md px-4 pb-12 pt-8">
        <div className="mb-6 text-center" style={{ color: b.text_color }}>
          {b.logo_url && <img src={b.logo_url} alt="" className="mx-auto mb-3 size-16 rounded-2xl bg-white object-contain p-2" />}
          <h1 className="text-2xl font-semibold">{b.name}</h1>
          <p className="mt-1 text-sm opacity-80">{p.name}</p>
        </div>
        <div className="flex justify-center"><LoyaltyCardView businessName={b.name} programName={p.name} logoUrl={b.logo_url} primary={b.primary_color} secondary={b.secondary_color} text={b.text_color} type={p.type} stampsRequired={p.stamps_required} stamps={p.welcome_stamps} points={p.welcome_points} rewardText={p.reward_description || p.rewards[0]?.name} /></div>
        <div className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-sm text-slate-700">
            {stamps
              ? <>Consigue <b>{p.stamps_required} sellos</b> y llévate <b>{p.reward_description || p.rewards[0]?.name}</b>.{p.welcome_stamps > 0 && <> ¡Te regalamos {p.welcome_stamps} sello{p.welcome_stamps > 1 ? "s" : ""} por registrarte!</>}</>
              : <>Acumula puntos en cada visita y canjéalos por recompensas.</>}
          </p>
          <form onSubmit={submit} className="mt-5 space-y-4">
            {show("name") && <Field label="Nombre" required={req("name")}><Input autoComplete="name" required={req("name")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>}
            {show("email") && <Field label="Email" required={req("email")}><Input type="email" autoComplete="email" required={req("email")} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>}
            {show("phone") && <Field label="Teléfono" required={req("phone")}><Input type="tel" autoComplete="tel" required={req("phone")} value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} /></Field>}
            {show("birthdate") && <Field label="Fecha de nacimiento" required={req("birthdate")} hint="Para felicitarte en tu cumpleaños"><Input type="date" required={req("birthdate")} value={form.birthdate} onChange={(e) => setForm({ ...form, birthdate: e.target.value })} /></Field>}
            <input tabIndex={-1} autoComplete="off" className="hidden" value={form.website} onChange={(e) => setForm({ ...form, website: e.target.value })} aria-hidden="true" />
            <div className="space-y-3 rounded-xl bg-slate-50 p-3 text-xs text-slate-600">
              <label className="flex gap-2"><input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} className="mt-0.5" required />
                <span>{q.data.terms_text} {b.privacy_policy_url && <a href={b.privacy_policy_url} target="_blank" rel="noreferrer" className="underline">Política de privacidad</a>} <span className="text-red-500">*</span></span></label>
              <p className="pt-1 font-medium text-slate-700">Comunicaciones comerciales (opcional)</p>
              {(["email", "sms", "whatsapp"] as const).filter((ch) => (ch === "email" ? show("email") : show("phone"))).map((ch) => (
                <label key={ch} className="flex gap-2"><input type="checkbox" checked={consents[ch]} onChange={(e) => setConsents({ ...consents, [ch]: e.target.checked })} className="mt-0.5" />
                  <span>{q.data!.consents[ch]}</span></label>
              ))}
            </div>
            <ErrorBox error={error} />
            <Button type="submit" size="lg" loading={loading} className="w-full" style={{ background: b.primary_color, color: b.text_color }}>Obtener mi tarjeta</Button>
          </form>
        </div>
        {p.terms && <p className="mt-4 whitespace-pre-line text-center text-xs text-slate-400">{p.terms}</p>}
      </div>
    </div>
  );
}
