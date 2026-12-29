"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  GitBranch,
  Loader2,
  Lock,
  Mail,
  Moon,
  Sun,
  User,
} from "lucide-react";
import { useTheme } from "@/components/ThemeProvider";
import { loginUser, registerUser } from "@/lib/api";
import { getStoredToken, setStoredAuth } from "@/lib/auth";

export default function LoginPage() {
  const router = useRouter();
  const { theme, toggleTheme } = useTheme();
  const [mode, setMode] = useState<"signin" | "signup">("signin");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (getStoredToken()) {
      router.replace("/");
    }
  }, [router]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setError("Please enter a valid email address.");
      return;
    }
    if (password.length < 6) {
      setError("Password must be at least 6 characters.");
      return;
    }
    if (mode === "signup" && !name.trim()) {
      setError("Please enter your name.");
      return;
    }

    setSubmitting(true);
    try {
      const auth =
        mode === "signup"
          ? await registerUser(name.trim(), trimmedEmail, password)
          : await loginUser(trimmedEmail, password);
      setStoredAuth(auth.token, auth.user);
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="relative flex min-h-screen w-screen items-center justify-center overflow-hidden bg-[#cfd2d4] p-4 text-zinc-900 transition-colors duration-200 dark:bg-[#09090b] dark:text-zinc-100">
      {/* Subtle monochrome ambient glow */}
      <div className="pointer-events-none absolute -top-24 left-1/2 h-96 w-96 -translate-x-1/2 rounded-full bg-white/40 blur-3xl dark:bg-white/[0.04]" />

      {/* Floating theme toggle pill */}
      <div className="fixed bottom-4 left-4 flex flex-col items-center rounded-[22px] border border-white/60 bg-[#e2e4e6]/80 p-1.5 shadow-sm backdrop-blur-md dark:border-white/10 dark:bg-[#141518]">
        <button
          type="button"
          onClick={toggleTheme}
          aria-label="Toggle color theme"
          title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          className="flex h-9 w-9 items-center justify-center rounded-2xl bg-[#1b1c1f] text-zinc-100 transition-transform hover:scale-105 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>

      {/* Main frosted login card */}
      <div className="surface-panel relative w-full max-w-[420px] rounded-[26px] p-7 sm:p-8">
        <div className="mb-6 flex flex-col items-center text-center">
          <div className="mb-3.5 flex h-12 w-12 items-center justify-center rounded-2xl border border-white/15 bg-[#1b1c1f] text-zinc-100 shadow-[0_8px_24px_rgba(0,0,0,0.22)] dark:border-white/10 dark:bg-zinc-100 dark:text-zinc-900">
            <GitBranch className="h-5 w-5" />
          </div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
            Codebase RAG
          </h1>
          <p className="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
            {mode === "signin"
              ? "Sign in to explore and query your repositories."
              : "Create your account to start indexing repositories."}
          </p>
        </div>

        {/* Mode toggle pill */}
        <div className="mb-5 grid grid-cols-2 gap-1 rounded-2xl border border-zinc-300/60 bg-black/[0.04] p-1 dark:border-white/[0.06] dark:bg-white/[0.03]">
          <button
            type="button"
            onClick={() => {
              setMode("signin");
              setError("");
            }}
            className={`rounded-xl py-1.5 text-xs font-medium transition-all ${
              mode === "signin"
                ? "surface-active-pill text-zinc-950 dark:text-zinc-50"
                : "text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-200"
            }`}
          >
            Sign in
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("signup");
              setError("");
            }}
            className={`rounded-xl py-1.5 text-xs font-medium transition-all ${
              mode === "signup"
                ? "surface-active-pill text-zinc-950 dark:text-zinc-50"
                : "text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-200"
            }`}
          >
            Create account
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3.5">
          {mode === "signup" && (
            <div className="space-y-1">
              <label
                htmlFor="name"
                className="px-1 text-[11px] font-medium text-zinc-600 dark:text-zinc-400"
              >
                Full name
              </label>
              <div className="relative">
                <User className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
                <input
                  id="name"
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Alex Mercer"
                  className="w-full rounded-xl border border-zinc-300/80 bg-white/70 py-2.5 pl-9 pr-3 text-sm text-zinc-900 placeholder-zinc-500 transition-colors focus:border-zinc-500 focus:bg-white focus:outline-none dark:border-zinc-800 dark:bg-zinc-900/80 dark:text-zinc-100 dark:focus:border-zinc-600 dark:focus:bg-zinc-900"
                />
              </div>
            </div>
          )}

          <div className="space-y-1">
            <label
              htmlFor="email"
              className="px-1 text-[11px] font-medium text-zinc-600 dark:text-zinc-400"
            >
              Email address
            </label>
            <div className="relative">
              <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
              <input
                id="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                autoComplete="email"
                className="w-full rounded-xl border border-zinc-300/80 bg-white/70 py-2.5 pl-9 pr-3 text-sm text-zinc-900 placeholder-zinc-500 transition-colors focus:border-zinc-500 focus:bg-white focus:outline-none dark:border-zinc-800 dark:bg-zinc-900/80 dark:text-zinc-100 dark:focus:border-zinc-600 dark:focus:bg-zinc-900"
              />
            </div>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="password"
              className="px-1 text-[11px] font-medium text-zinc-600 dark:text-zinc-400"
            >
              Password
            </label>
            <div className="relative">
              <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
              <input
                id="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 6 characters"
                autoComplete={mode === "signin" ? "current-password" : "new-password"}
                className="w-full rounded-xl border border-zinc-300/80 bg-white/70 py-2.5 pl-9 pr-3 text-sm text-zinc-900 placeholder-zinc-500 transition-colors focus:border-zinc-500 focus:bg-white focus:outline-none dark:border-zinc-800 dark:bg-zinc-900/80 dark:text-zinc-100 dark:focus:border-zinc-600 dark:focus:bg-zinc-900"
              />
            </div>
          </div>

          {error && (
            <div className="rounded-xl border border-rose-300 bg-rose-50/90 px-3 py-2 text-xs text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-300">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="mt-1 flex w-full items-center justify-center gap-2 rounded-xl bg-[#1b1c1f] py-2.5 text-sm font-medium text-white shadow-sm transition-all hover:bg-zinc-800 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
          >
            {submitting ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <>
                <span>{mode === "signin" ? "Sign in" : "Create account"}</span>
                <ArrowRight className="h-4 w-4" />
              </>
            )}
          </button>
        </form>
      </div>
    </div>
  );
}
