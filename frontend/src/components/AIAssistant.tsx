import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { api } from "../lib/api";
import { Badge, Button, ErrorBox, Field, Input, Modal, Textarea, Toggle } from "./ui";
import { PROGRAM_TYPES } from "./ProgramFields";

export type Proposal = {
  program_name: string; program_type: string; stamps_required: number | null; points_per_visit: number | null;
  points_per_euro: number | null; spend_goal_euros: number | null; welcome_stamps: number; reward_description: string;
  reward_expiry_days: number | null; cooldown_minutes: number; terms: string; welcome_message: string;
  colors: { primary: string; secondary: string; text: string };
  rewards: { name: string; cost: number; kind: string }[];
  campaigns: { name: string; channel: string; template_key: string; subject: string; body: string; audience: string }[];
  automations: { name: string; trigger: string; days: number | null; template_key: string }[];
  segments: string[]; rationale: string;
};

type Brief = { name: string; sector?: string; city?: string; description?: string };

/** Asks the AI for a proposal. The admin reviews it; nothing is applied without an explicit action.
 *  mode="platform": returns the proposal to the caller (fills the create form).
 *  mode="business": stores the suggestion and lets the admin choose what to apply. */
export function AIAssistant({ open, onClose, mode, initial, onUse, onApplied }: {
  open: boolean; onClose: () => void; mode: "platform" | "business"; initial: Brief;
  onUse?: (p: Proposal) => void; onApplied?: () => void;
}) {
  const [brief, setBrief] = useState({ ...initial, average_ticket_eur: "", visit_frequency: "", goal: "" });
  const [result, setResult] = useState<{ id?: string; proposal: Proposal; usage: any } | null>(null);
  const [opts, setOpts] = useState({ program: true, colors: true, rewards: true, campaigns: true, automations: true });
  const ask = useMutation({
    mutationFn: () => api(mode === "platform" ? "/platform/ai/program-suggestion" : "/business/ai/program-suggestion", {
      body: { ...brief, average_ticket_eur: brief.average_ticket_eur ? Number(brief.average_ticket_eur) : null, sector: brief.sector || null, city: brief.city || null, description: brief.description || null, visit_frequency: brief.visit_frequency || null, goal: brief.goal || null },
    }),
    onSuccess: setResult,
  });
  const apply = useMutation({
    mutationFn: () => api(`/business/ai/suggestions/${result!.id}/apply`, { body: opts }),
    onSuccess: () => { onApplied?.(); close(); },
  });
  const reject = useMutation({ mutationFn: () => api(`/business/ai/suggestions/${result!.id}/reject`, { method: "POST" }), onSuccess: () => close() });
  function close() { setResult(null); ask.reset(); apply.reset(); onClose(); }
  const p = result?.proposal;

  return (
    <Modal open={open} onClose={close} wide title="Asistente IA de programa"
      footer={!p ? <><Button variant="secondary" onClick={close}>Cancelar</Button><Button icon={<Sparkles className="size-4" />} loading={ask.isPending} disabled={brief.name.trim().length < 2} onClick={() => ask.mutate()}>Generar propuesta</Button></>
        : mode === "platform" ? <><Button variant="secondary" onClick={() => setResult(null)}>Volver a generar</Button><Button onClick={() => { onUse?.(p); close(); }}>Usar en el formulario</Button></>
          : <><Button variant="secondary" loading={reject.isPending} onClick={() => reject.mutate()}>Descartar</Button><Button loading={apply.isPending} onClick={() => apply.mutate()}>Aplicar selección</Button></>}>
      {!p ? (
        <div className="space-y-3">
          <p className="text-sm text-slate-600">Describe el negocio. La IA propone programa, recompensa, colores, mensajes, campañas y automatizaciones. Tú revisas y decides qué aplicar: la IA nunca modifica saldos ni concede recompensas.</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Nombre del negocio" required><Input value={brief.name} onChange={(e) => setBrief({ ...brief, name: e.target.value })} /></Field>
            <Field label="Sector"><Input value={brief.sector || ""} onChange={(e) => setBrief({ ...brief, sector: e.target.value })} /></Field>
            <Field label="Ticket medio (€)"><Input type="number" min={0} value={brief.average_ticket_eur} onChange={(e) => setBrief({ ...brief, average_ticket_eur: e.target.value })} /></Field>
            <Field label="Frecuencia de visita" hint="p. ej. «cada 3-4 semanas»"><Input value={brief.visit_frequency} onChange={(e) => setBrief({ ...brief, visit_frequency: e.target.value })} /></Field>
          </div>
          <Field label="Objetivo" hint="p. ej. «que vuelvan más a menudo entre semana»"><Input value={brief.goal} onChange={(e) => setBrief({ ...brief, goal: e.target.value })} /></Field>
          <Field label="Descripción"><Textarea value={brief.description || ""} onChange={(e) => setBrief({ ...brief, description: e.target.value })} /></Field>
          <ErrorBox error={ask.error} />
        </div>
      ) : (
        <div className="space-y-4 text-sm">
          <div className="rounded-xl p-4" style={{ background: p.colors.primary, color: p.colors.text }}>
            <div className="text-xs uppercase tracking-wider opacity-70">{PROGRAM_TYPES[p.program_type]?.label}</div>
            <div className="font-display text-xl font-semibold">{p.program_name}</div>
            <div className="mt-1">{p.stamps_required ? `${p.stamps_required} sellos → ` : p.points_per_euro ? `${p.points_per_euro} pts/€ → ` : p.spend_goal_euros ? `${p.spend_goal_euros} € → ` : ""}{p.reward_description}</div>
            <div className="mt-2 flex gap-1.5">{[p.colors.primary, p.colors.secondary, p.colors.text].map((c) => <span key={c} className="size-5 rounded-full border border-white/40" style={{ background: c }} />)}</div>
          </div>
          <p className="rounded-lg bg-cream-100 p-3 text-slate-700">{p.rationale}</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <div><h4 className="mb-1 font-semibold">Mensaje de bienvenida</h4><p className="text-slate-600">{p.welcome_message}</p></div>
            <div><h4 className="mb-1 font-semibold">Recompensas extra</h4><ul className="text-slate-600">{p.rewards.map((r, i) => <li key={i}>{r.name} · {r.cost}</li>)}</ul></div>
            <div><h4 className="mb-1 font-semibold">Campañas sugeridas</h4><ul className="space-y-1 text-slate-600">{p.campaigns.map((c, i) => <li key={i}><Badge>{c.channel}</Badge> {c.name}</li>)}</ul></div>
            <div><h4 className="mb-1 font-semibold">Automatizaciones</h4><ul className="text-slate-600">{p.automations.map((a, i) => <li key={i}>{a.name}</li>)}</ul></div>
          </div>
          {p.segments.length > 0 && <div className="flex flex-wrap gap-1">{p.segments.map((s) => <Badge key={s} tone="blue">{s}</Badge>)}</div>}
          {mode === "business" && (
            <div className="grid gap-2 rounded-lg border border-slate-200 p-3 sm:grid-cols-2">
              <Toggle checked={opts.program} onChange={(v) => setOpts({ ...opts, program: v })} label="Reglas del programa" />
              <Toggle checked={opts.colors} onChange={(v) => setOpts({ ...opts, colors: v })} label="Colores de la tarjeta" />
              <Toggle checked={opts.rewards} onChange={(v) => setOpts({ ...opts, rewards: v })} label="Recompensas extra" />
              <Toggle checked={opts.campaigns} onChange={(v) => setOpts({ ...opts, campaigns: v })} label="Campañas como borrador" description="No se envía nada" />
              <Toggle checked={opts.automations} onChange={(v) => setOpts({ ...opts, automations: v })} label="Automatizaciones desactivadas" description="Las activas tú" />
            </div>
          )}
          <p className="text-xs text-slate-400">{result!.usage.model} · {result!.usage.input_tokens + result!.usage.output_tokens} tokens</p>
          <ErrorBox error={apply.error} />
        </div>
      )}
    </Modal>
  );
}
