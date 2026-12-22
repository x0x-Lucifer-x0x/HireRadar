"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Inbox } from "lucide-react";
import { api, auth } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { ErrorNote, Input, Label } from "@/components/ui/primitives";

export default function Login() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [missing, setMissing] = useState<string[]>([]);

  useEffect(() => {
    api<{ configured: boolean; missing: string[] }>("/auth/status").then((s) => setMissing(s.missing)).catch(() => {});
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const { token } = await api<{ token: string }>("/auth/login", { method: "POST", json: { password } });
      auth.set(token);
      router.replace("/");
    } catch (err) { setError(err); } finally { setBusy(false); }
  }

  return (
    <main className="grid min-h-screen place-items-center px-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-card border border-line bg-surface p-7 shadow-pop">
        <div className="mb-6 flex items-center gap-2">
          <div className="grid h-8 w-8 place-items-center rounded-lg bg-pine text-white"><Inbox className="h-4 w-4" aria-hidden /></div>
          <span className="font-semibold tracking-tight">AI Job Hunter</span>
        </div>
        <h1 className="text-xl font-semibold tracking-tight">Sign in</h1>
        <p className="mt-1 text-sm text-muted">Enter the dashboard password from your .env file.</p>
        {missing.length > 0 && (
          <p role="alert" className="mt-4 rounded-lg bg-amber-soft px-3 py-2 text-sm text-amber">
            Sign-in is disabled until {missing.join(" and ")} {missing.length > 1 ? "are" : "is"} set in .env, then restart the API.</p>
        )}
        <div className="mt-5 space-y-1.5">
          <Label htmlFor="pw">Password</Label>
          <Input id="pw" type="password" autoFocus autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        <div className="mt-3"><ErrorNote error={error} /></div>
        <Button variant="primary" className="mt-5 w-full" disabled={busy || !password}>{busy ? "Signing in…" : "Sign in"}</Button>
      </form>
    </main>
  );
}
