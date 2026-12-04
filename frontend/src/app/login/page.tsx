"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, CarFront, ShieldCheck } from "lucide-react";
import { useAuth } from "@/context/AuthContext";

export default function LoginPage() {
  const { user, loading, login } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (user) router.replace(user.role === "DRIVER" ? "/driver" : "/rider");
  }, [user, router]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const current = await login(email, password);
      router.replace(current.role === "DRIVER" ? "/driver" : "/rider");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to sign in");
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <div className="page-loading">Checking your account…</div>;
  return (
    <main className="auth-page">
      <section className="auth-side">
        <p className="eyebrow">YOUR CITY, YOUR WAY</p>
        <h1>Good trips start here.</h1>
        <p>Meet a calmer way to get around. Book with confidence, follow every turn, and arrive right on time.</p>
        <div className="map-legend" style={{ marginTop: 22 }}>
          <span className="legend-item"><ShieldCheck size={16} color="#b8aaff" /> Safe, secure payments</span>
        </div>
      </section>
      <section className="auth-panel">
        <span className="brand-mark" style={{ marginBottom: 22 }}><CarFront size={20} /></span>
        <h2>Welcome back</h2>
        <p>Sign in to pick up where you left off.</p>
        <form onSubmit={submit}>
          <div className="field">
            <label htmlFor="email">Email address</label>
            <input id="email" type="email" autoComplete="email" required className="text-input" value={email} onChange={(event) => setEmail(event.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input id="password" type="password" autoComplete="current-password" minLength={8} required className="text-input" value={password} onChange={(event) => setPassword(event.target.value)} />
          </div>
          {error && <p className="form-error">{error}</p>}
          <button className="button button-primary button-full" disabled={busy}>
            {busy ? "Signing in…" : <>Sign in <ArrowRight size={16} /></>}
          </button>
        </form>
        <div className="auth-links">New to Wayfare? <Link href="/register">Create an account</Link></div>
      </section>
    </main>
  );
}
