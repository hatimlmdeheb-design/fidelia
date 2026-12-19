import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import type { Me } from "../../lib/auth";
import { Button, ErrorBox, Field, Input } from "../../components/ui";

function Shell({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="hidden flex-col justify-between bg-navy-900 p-12 text-cream-100 lg:flex">
        <div className="flex items-center gap-2.5">
          <div className="flex size-9 items-center justify-center rounded-lg bg-plum-600"><div className="size-4 rounded-full border-[3px] border-cream-100" /></div>
          <span className="font-display text-xl font-semibold">Fidelia</span>
        </div>
        <div>
          <h2 className="font-display text-4xl font-semibold leading-tight">Clientes que vuelven.<br />Sin tarjetas de cartón.</h2>
          <p className="mt-4 max-w-md text-steel-200">Tarjetas de fidelización en Apple Wallet y Google Wallet, campañas y automatizaciones para tu negocio, desde un solo panel.</p>
        </div>
        <div className="text-xs text-steel-400">© {new Date().getFullYear()} Fidelia</div>
      </div>
      <div className="flex items-center justify-center p-6">
        <div className="w-full max-w-sm">
          <h1 className="text-2xl font-semibold text-navy-900">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-slate-500">{subtitle}</p>}
          <div className="mt-8">{children}</div>
        </div>
      </div>
    </div>
  );
}

export function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const nav = useNavigate();
  const [params] = useSearchParams();
  const qc = useQueryClient();
  async function submit(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const me = await api<Me>("/auth/login", { body: { email, password } });
      qc.setQueryData(["me"], me);
      const next = params.get("next");
      nav(next && next.startsWith("/") ? next : me.is_superadmin ? "/admin" : "/app", { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }
  return (
    <Shell title="Inicia sesión" subtitle="Accede al panel de tu negocio">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Email"><Input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label="Contraseña"><Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        <ErrorBox error={error} />
        <Button type="submit" loading={loading} className="w-full" size="lg">Entrar</Button>
        <Link to="/recuperar" className="block text-center text-sm text-slate-500 hover:text-navy-900">¿Has olvidado tu contraseña?</Link>
      </form>
    </Shell>
  );
}

function PasswordForm({ endpoint, title, subtitle, cta }: { endpoint: string; title: string; subtitle: string; cta: string }) {
  const [params] = useSearchParams();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [done, setDone] = useState(false);
  const nav = useNavigate();
  const qc = useQueryClient();
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (password !== confirm) return setError({ message: "Las contraseñas no coinciden" } as any);
    setLoading(true);
    setError(null);
    try {
      const me = await api<Me | undefined>(endpoint, { body: { token: params.get("token"), password } });
      if (me) {
        qc.setQueryData(["me"], me);
        nav(me.is_superadmin ? "/admin" : "/app", { replace: true });
      } else setDone(true);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }
  if (done) return <Shell title="Contraseña actualizada" subtitle="Ya puedes iniciar sesión."><Link to="/login"><Button className="w-full">Ir a iniciar sesión</Button></Link></Shell>;
  return (
    <Shell title={title} subtitle={subtitle}>
      <form onSubmit={submit} className="space-y-4">
        <Field label="Nueva contraseña" hint="Mínimo 10 caracteres, con mayúsculas, minúsculas y un número.">
          <Input type="password" autoComplete="new-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <Field label="Repite la contraseña"><Input type="password" autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
        <ErrorBox error={error} />
        <Button type="submit" loading={loading} className="w-full" size="lg">{cta}</Button>
      </form>
    </Shell>
  );
}

export const AcceptInvite = () => <PasswordForm endpoint="/auth/invite/accept" title="Activa tu cuenta" subtitle="Crea tu contraseña para entrar al panel." cta="Activar y entrar" />;
export const Reset = () => <PasswordForm endpoint="/auth/password/reset" title="Nueva contraseña" subtitle="Elige una contraseña segura." cta="Guardar contraseña" />;

export function Forgot() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      await api("/auth/password/forgot", { body: { email } });
      setSent(true);
    } catch (err) {
      setError(err);
    }
  }
  return (
    <Shell title="Recuperar contraseña" subtitle="Te enviaremos un enlace para crear una nueva.">
      {sent ? (
        <p className="rounded-lg bg-cream-100 p-4 text-sm text-navy-900">Si existe una cuenta con ese email, recibirás un enlace en unos minutos.</p>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <Field label="Email"><Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <ErrorBox error={error} />
          <Button type="submit" className="w-full" size="lg">Enviar enlace</Button>
        </form>
      )}
      <Link to="/login" className="mt-4 block text-center text-sm text-slate-500">Volver</Link>
    </Shell>
  );
}
