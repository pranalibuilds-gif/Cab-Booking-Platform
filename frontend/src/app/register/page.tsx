"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { CarFront, UserRound } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import type { UserRole } from "@/lib/types";

export default function RegisterPage() {
  const { user, loading, register } = useAuth();
  const router = useRouter();
  const [role, setRole] = useState<UserRole>("RIDER");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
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
      const current = await register({ full_name: fullName, email, phone, password, role });
      router.replace(current.role === "DRIVER" ? "/driver" : "/rider");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to create account");
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <div className="page-loading">Checking your account…</div>;
  return (
    <main className="auth-page">
      <section className="auth-side">
        <p className="eyebrow">A BETTER WAY TO MOVE</p>
        <h1>Make room for the good part.</h1>
        <p>Whether you’re heading across town or helping someone get there, your next trip is just around the corner.</p>
      </section>
      <section className="auth-panel">
        <span className="brand-mark" style={{ marginBottom: 22 }}><CarFront size={20} /></span>
        <h2>Create your account</h2>
        <p>Choose how you’d like to use Wayfare.</p>
        <form onSubmit={submit}>
          <div className="role-select" aria-label="Account type">
            <button type="button" className={role === "RIDER" ? "role-option selected" : "role-option"} onClick={() => setRole("RIDER")}>
              <UserRound size={17} /> I’m a rider
            </button>
            <button type="button" className={role === "DRIVER" ? "role-option selected" : "role-option"} onClick={() => setRole("DRIVER")}>
              <CarFront size={17} /> I’m a driver
            </button>
          </div>
          <div className="field">
            <label htmlFor="name">Full name</label>
            <input id="name" autoComplete="name" required className="text-input" value={fullName} onChange={(event) => setFullName(event.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="email">Email address</label>
            <input id="email" type="email" autoComplete="email" required className="text-input" value={email} onChange={(event) => setEmail(event.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="phone">Phone number</label>
            <input id="phone" type="tel" autoComplete="tel" required minLength={3} className="text-input" value={phone} onChange={(event) => setPhone(event.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="password">Password <span className="muted">(8 characters minimum)</span></label>
            <input id="password" type="password" autoComplete="new-password" minLength={8} maxLength={128} required className="text-input" value={password} onChange={(event) => setPassword(event.target.value)} />
          </div>
          {error && <p className="form-error">{error}</p>}
          <button className="button button-primary button-full" disabled={busy}>{busy ? "Creating account…" : "Create account"}</button>
        </form>
        <div className="auth-links">Already have an account? <Link href="/login">Sign in</Link></div>
      </section>
    </main>
  );
}
