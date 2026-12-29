"use client";

import { useState } from "react";
import { GitBranch, Loader2, Moon, Plus, Sun } from "lucide-react";
import { ingestRepo, RepoInfo } from "@/lib/api";
import { useTheme } from "./ThemeProvider";

interface Props {
  repos: RepoInfo[];
  selectedRepoId: string;
  onSelectRepo: (repoId: string) => void;
  onIngested: (repoId: string) => Promise<void>;
}

export default function RepoIngestBar({
  repos,
  selectedRepoId,
  onSelectRepo,
  onIngested,
}: Props) {
  const { theme, toggleTheme } = useTheme();
  const [repoUrl, setRepoUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  async function handleIngest(e: React.FormEvent) {
    e.preventDefault();
    if (!repoUrl.trim() || loading) return;

    setLoading(true);
    setErrorMsg("");
    setStatusMsg("Cloning & indexing AST chunks...");
    try {
      const res = await ingestRepo(repoUrl.trim());
      setStatusMsg(
        `${res.status.replace(/_/g, " ")} · ${res.files_indexed} files · ${res.chunks_indexed} chunks`
      );
      setRepoUrl("");
      await onIngested(res.repo_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to index repo");
      setStatusMsg("");
    } finally {
      setLoading(false);
    }
  }

  return (
    <header className="sticky top-0 z-10 border-b border-zinc-200/80 bg-white/80 backdrop-blur-md transition-colors duration-200 dark:border-zinc-800/80 dark:bg-[#09090b]/80">
      <div className="flex h-14 items-center gap-3 px-4">
        <div className="flex shrink-0 items-center gap-2 pr-1">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900">
            <GitBranch className="h-3.5 w-3.5" />
          </div>
          <span className="hidden text-sm font-semibold tracking-tight text-zinc-900 dark:text-zinc-100 sm:inline">
            Codebase RAG
          </span>
        </div>

        <form onSubmit={handleIngest} className="flex flex-1 min-w-0 max-w-2xl items-center gap-2">
          <input
            type="url"
            value={repoUrl}
            onChange={(e) => setRepoUrl(e.target.value)}
            placeholder="Paste GitHub repository URL..."
            className="h-9 flex-1 min-w-0 rounded-lg border border-zinc-200 bg-zinc-50 px-3 text-sm text-zinc-900 placeholder-zinc-400 transition-colors focus:border-zinc-400 focus:bg-white focus:outline-none dark:border-zinc-800 dark:bg-zinc-900/70 dark:text-zinc-100 dark:placeholder-zinc-500 dark:focus:border-zinc-600 dark:focus:bg-zinc-900"
          />
          <button
            type="submit"
            disabled={loading || !repoUrl.trim()}
            className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg bg-zinc-900 px-3.5 text-sm font-medium text-white transition-colors hover:bg-zinc-800 disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
          >
            {loading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Plus className="h-3.5 w-3.5" />
            )}
            <span className="hidden sm:inline">{loading ? "Indexing..." : "Index"}</span>
          </button>
        </form>

        <div className="ml-auto flex items-center gap-2">
          {repos.length > 0 && (
            <select
              value={selectedRepoId}
              onChange={(e) => onSelectRepo(e.target.value)}
              className="h-9 max-w-[220px] truncate rounded-lg border border-zinc-200 bg-zinc-50 px-2.5 text-xs font-medium text-zinc-700 transition-colors focus:border-zinc-400 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900/70 dark:text-zinc-300 dark:focus:border-zinc-600"
            >
              {repos.map((r) => (
                <option key={r.repo_id} value={r.repo_id}>
                  {r.repo_id.replace("__", "/")} ({r.chunks_indexed})
                </option>
              ))}
            </select>
          )}

          <button
            type="button"
            onClick={toggleTheme}
            aria-label="Toggle color theme"
            title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-zinc-200 bg-zinc-50 text-zinc-600 transition-colors hover:bg-zinc-100 hover:text-zinc-900 dark:border-zinc-800 dark:bg-zinc-900/70 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
          >
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {(statusMsg || errorMsg) && (
        <div className="border-t border-zinc-200/70 px-4 py-1.5 text-xs dark:border-zinc-800/70">
          {statusMsg && (
            <span className="text-emerald-600 dark:text-emerald-400">{statusMsg}</span>
          )}
          {errorMsg && (
            <span className="text-rose-600 dark:text-rose-400">{errorMsg}</span>
          )}
        </div>
      )}
    </header>
  );
}
