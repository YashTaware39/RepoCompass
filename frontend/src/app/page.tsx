"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Clock,
  FolderGit2,
  Home as HomeIcon,
  Loader2,
  LogOut,
  MessageSquare,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import ChatPanel from "@/components/ChatPanel";
import CodeViewer from "@/components/CodeViewer";
import { useTheme } from "@/components/ThemeProvider";
import {
  fetchFile,
  fetchMe,
  fetchRepos,
  IngestProgress,
  RepoInfo,
  streamIngestRepo,
} from "@/lib/api";
import { AuthUser, clearStoredAuth, getStoredToken } from "@/lib/auth";
import {
  ChatSession,
  createSessionId,
  deriveTitle,
  loadChatSessions,
  saveChatSessions,
  StoredMessage,
} from "@/lib/chatHistory";

export default function Home() {
  const router = useRouter();
  const { theme, toggleTheme } = useTheme();
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authChecked, setAuthChecked] = useState(false);

  const [repos, setRepos] = useState<RepoInfo[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [searchFilter, setSearchFilter] = useState("");

  // Persistent chat history state
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string>(() =>
    createSessionId()
  );
  const [historyLoaded, setHistoryLoaded] = useState(false);

  // Ingest repo state
  const [repoUrl, setRepoUrl] = useState("");
  const [showIngestInput, setShowIngestInput] = useState(false);
  const [ingesting, setIngesting] = useState(false);
  const [ingestProgress, setIngestProgress] = useState<IngestProgress | null>(null);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const ingestAbortRef = useRef<AbortController | null>(null);

  // On-demand citation code drawer (only opens when user clicks a citation)
  const [viewerFile, setViewerFile] = useState<string | null>(null);
  const [viewerContent, setViewerContent] = useState("");
  const [highlightRange, setHighlightRange] = useState<{
    start?: number;
    end?: number;
  }>({});
  const [loadingFile, setLoadingFile] = useState(false);

  // Verify JWT session with backend before showing the workspace
  useEffect(() => {
    const token = getStoredToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    let cancelled = false;
    fetchMe()
      .then((me) => {
        if (!cancelled) {
          setUser(me);
          setAuthChecked(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          clearStoredAuth();
          router.replace("/login");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  // Load saved chat sessions scoped to the signed-in user
  useEffect(() => {
    if (!user?.id) return;
    const saved = loadChatSessions(user.id);
    setSessions(saved);
    if (saved.length > 0) {
      setActiveSessionId(saved[0].id);
      if (saved[0].repoId) {
        setSelectedRepoId(saved[0].repoId);
      }
    } else {
      setActiveSessionId(createSessionId());
      setSelectedRepoId("");
    }
    setHistoryLoaded(true);
  }, [user?.id]);

  // Persist sessions whenever they change (debounced to avoid blocking typing/streaming)
  useEffect(() => {
    if (!historyLoaded || !user?.id) return;
    const timer = setTimeout(() => {
      saveChatSessions(sessions, user.id);
    }, 400);
    return () => clearTimeout(timer);
  }, [sessions, historyLoaded, user?.id]);

  const refreshRepos = useCallback(
    async (preferRepoId?: string) => {
      try {
        const list = await fetchRepos();
        setRepos(list);
        if (preferRepoId) {
          setSelectedRepoId(preferRepoId);
        } else if (list.length > 0 && !selectedRepoId) {
          setSelectedRepoId(list[0].repo_id);
        }
      } catch {
        // Backend may not be running yet
      }
    },
    [selectedRepoId]
  );

  useEffect(() => {
    if (authChecked) {
      refreshRepos();
    }
  }, [authChecked, refreshRepos]);

  const filteredRepos = useMemo(() => {
    const q = searchFilter.trim().toLowerCase();
    if (!q) return repos;
    return repos.filter((r) => r.repo_id.toLowerCase().includes(q));
  }, [repos, searchFilter]);

  const activeSession = useMemo(
    () => sessions.find((s) => s.id === activeSessionId) ?? null,
    [sessions, activeSessionId]
  );

  const visibleHistory = useMemo(() => {
    const list = selectedRepoId
      ? sessions.filter((s) => s.repoId === selectedRepoId)
      : sessions;
    return [...list].sort((a, b) => b.updatedAt - a.updatedAt);
  }, [sessions, selectedRepoId]);

  const handleMessagesChange = useCallback(
    (nextMessages: StoredMessage[]) => {
      if (!selectedRepoId || nextMessages.length === 0) return;
      setSessions((prev) => {
        const existingIdx = prev.findIndex((s) => s.id === activeSessionId);
        const updated: ChatSession = {
          id: activeSessionId,
          repoId: selectedRepoId,
          title: deriveTitle(nextMessages),
          updatedAt: Date.now(),
          messages: nextMessages,
        };
        if (existingIdx >= 0) {
          const copy = [...prev];
          copy[existingIdx] = updated;
          return copy.sort((a, b) => b.updatedAt - a.updatedAt);
        }
        return [updated, ...prev];
      });
    },
    [activeSessionId, selectedRepoId]
  );

  function handleNewChat() {
    setActiveSessionId(createSessionId());
    setViewerFile(null);
    setViewerContent("");
  }

  function handleSelectSession(session: ChatSession) {
    setSelectedRepoId(session.repoId);
    setActiveSessionId(session.id);
    setViewerFile(null);
    setViewerContent("");
  }

  function handleDeleteSession(id: string) {
    setSessions((prev) => prev.filter((s) => s.id !== id));
    if (id === activeSessionId) {
      setActiveSessionId(createSessionId());
    }
  }

  function handleCancelIngest() {
    ingestAbortRef.current?.abort();
  }

  async function runIngest(targetUrl: string, forceReindex: boolean) {
    if (!targetUrl.trim() || ingesting) return;

    const controller = new AbortController();
    ingestAbortRef.current = controller;

    setIngesting(true);
    setErrorMsg("");
    setStatusMsg("");
    setIngestProgress({ stage: "cloning", message: "Starting ingestion..." });
    try {
      const res = await streamIngestRepo(
        targetUrl.trim(),
        forceReindex,
        (prog) => setIngestProgress(prog),
        controller.signal
      );
      const timing =
        res.chunk_ms && res.chunk_ms > 0 ? ` · ${Math.round(res.chunk_ms)}ms` : "";
      const reuseNote =
        res.chunks_reused && res.chunks_reused > 0 && res.chunks_embedded === 0
          ? " (cached)"
          : res.chunks_reused && res.chunks_reused > 0
            ? ` (${res.chunks_reused} cached, ${res.chunks_embedded ?? 0} new)`
            : "";
      setStatusMsg(
        `${res.files_indexed} files · ${res.chunks_indexed} chunks${timing}${reuseNote}`
      );
      setRepoUrl("");
      setShowIngestInput(false);
      await refreshRepos(res.repo_id);
      if (!forceReindex) {
        setActiveSessionId(createSessionId());
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setStatusMsg("Indexing canceled");
        setErrorMsg("");
      } else {
        setErrorMsg(err instanceof Error ? err.message : "Failed to index repo");
        setStatusMsg("");
      }
    } finally {
      ingestAbortRef.current = null;
      setIngesting(false);
      setIngestProgress(null);
    }
  }

  async function handleIngest(e: React.FormEvent) {
    e.preventDefault();
    await runIngest(repoUrl, false);
  }

  async function handleSelectCitation(
    filePath: string,
    startLine: number,
    endLine: number
  ) {
    if (!selectedRepoId) return;
    setViewerFile(filePath);
    setHighlightRange({ start: startLine, end: endLine });
    setLoadingFile(true);
    try {
      const res = await fetchFile(selectedRepoId, filePath);
      setViewerContent(res.content);
    } catch (err) {
      setViewerContent(
        err instanceof Error ? `Error loading file: ${err.message}` : "Error loading file"
      );
    } finally {
      setLoadingFile(false);
    }
  }

  function handleSignOut() {
    clearStoredAuth();
    router.replace("/login");
  }

  if (!authChecked) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-[#cfd2d4] dark:bg-[#09090b]" />
    );
  }

  return (
    <div className="relative flex h-screen w-screen gap-3 overflow-hidden bg-[#cfd2d4] p-3 text-zinc-900 transition-colors duration-200 dark:bg-[#09090b] dark:text-zinc-100">
      {/* 1. Floating slim icon rail */}
      <aside className="flex shrink-0 flex-col items-center justify-between gap-3">
        <div className="flex flex-col items-center gap-1 rounded-[22px] border border-white/15 bg-[#1b1c1f] p-1.5 shadow-[0_10px_30px_rgba(0,0,0,0.22)] dark:border-white/10 dark:bg-[#141518]">
          {/* Slider toggle: collapse sidebar so chat goes full screen */}
          <button
            type="button"
            onClick={() => setSidebarOpen((v) => !v)}
            title={sidebarOpen ? "Full screen chat" : "Show sidebar"}
            aria-label={sidebarOpen ? "Expand chat to full screen" : "Show sidebar"}
            className={`flex h-9 w-9 items-center justify-center rounded-2xl transition-colors ${
              !sidebarOpen
                ? "bg-white/15 text-white"
                : "text-zinc-400 hover:bg-white/10 hover:text-white"
            }`}
          >
            {sidebarOpen ? (
              <PanelLeftClose className="h-4 w-4" />
            ) : (
              <PanelLeftOpen className="h-4 w-4" />
            )}
          </button>

          <button
            type="button"
            onClick={() => setSidebarOpen(true)}
            title="Home"
            className={`flex h-9 w-9 items-center justify-center rounded-2xl transition-colors ${
              sidebarOpen
                ? "bg-white/15 text-white"
                : "text-zinc-400 hover:bg-white/10 hover:text-white"
            }`}
          >
            <HomeIcon className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={() => {
              setSidebarOpen(true);
              setShowIngestInput(true);
            }}
            title="Index new repository"
            className="flex h-9 w-9 items-center justify-center rounded-2xl text-zinc-400 transition-colors hover:bg-white/10 hover:text-white"
          >
            <Plus className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={handleNewChat}
            title="New chat"
            className="flex h-9 w-9 items-center justify-center rounded-2xl text-zinc-400 transition-colors hover:bg-white/10 hover:text-white"
          >
            <MessageSquare className="h-4 w-4" />
          </button>
        </div>

        {/* Bottom theme toggle rail pill */}
        <div className="flex flex-col items-center rounded-[22px] border border-white/60 bg-[#e2e4e6]/80 p-1.5 shadow-sm backdrop-blur-md dark:border-white/10 dark:bg-[#141518]">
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
      </aside>

      {/* 2. Main frosted bento container */}
      <div className="surface-panel flex flex-1 overflow-hidden rounded-[26px]">
        {/* Collapsible sidebar */}
        {sidebarOpen && (
          <nav className="hidden w-[264px] shrink-0 flex-col border-r border-zinc-300/60 p-4 dark:border-white/[0.06] md:flex">
            {/* Compact user header */}
            <div className="mb-5 flex items-center justify-between gap-2 px-1">
              <div className="flex min-w-0 items-center gap-2.5">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-white/80 bg-zinc-900 text-xs font-semibold text-white shadow-sm dark:border-white/10 dark:bg-zinc-100 dark:text-zinc-900">
                  {user?.initials || "CR"}
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                    {user?.name || "Codebase RAG"}
                  </p>
                  <p className="truncate text-[11px] text-zinc-500 dark:text-zinc-400">
                    {user?.email || `${repos.length} indexed`}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={handleSignOut}
                title="Sign out"
                aria-label="Sign out"
                className="shrink-0 rounded-lg p-1.5 text-zinc-500 transition-colors hover:bg-black/5 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-white/10 dark:hover:text-zinc-100"
              >
                <LogOut className="h-3.5 w-3.5" />
              </button>
            </div>

            {/* Repositories section */}
            <div className="mb-1 flex items-center justify-between px-1">
              <span className="text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                Repositories
              </span>
              <button
                type="button"
                onClick={() => setShowIngestInput((v) => !v)}
                className="flex h-5 w-5 items-center justify-center rounded-full text-zinc-600 transition-colors hover:bg-black/5 dark:text-zinc-400 dark:hover:bg-white/10"
                title="Add repository"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>

            {showIngestInput && (
              <form onSubmit={handleIngest} className="mb-2.5 space-y-1.5">
                <input
                  type="url"
                  value={repoUrl}
                  onChange={(e) => setRepoUrl(e.target.value)}
                  placeholder="https://github.com/owner/repo"
                  autoFocus
                  className="w-full rounded-xl border border-zinc-300/80 bg-white/70 px-2.5 py-1.5 text-xs text-zinc-900 placeholder-zinc-500 focus:border-zinc-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
                />
                <button
                  type="submit"
                  disabled={ingesting || !repoUrl.trim()}
                  className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-zinc-900 py-1.5 text-xs font-medium text-white transition-colors hover:bg-zinc-800 disabled:opacity-40 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
                >
                  {ingesting && <Loader2 className="h-3 w-3 animate-spin" />}
                  <span>{ingesting ? "Indexing..." : "Index Repo"}</span>
                </button>
              </form>
            )}

            {(ingestProgress || statusMsg || errorMsg) && (
              <div className="mb-2.5 rounded-xl border border-white/60 bg-white/45 p-2 text-[11px] dark:border-white/[0.06] dark:bg-white/[0.03]">
                {ingestProgress && (
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-1.5 text-zinc-700 dark:text-zinc-300">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
                        <span className="truncate">{ingestProgress.message}</span>
                      </div>
                      <button
                        type="button"
                        onClick={handleCancelIngest}
                        title="Cancel indexing"
                        aria-label="Cancel indexing"
                        className="shrink-0 rounded p-0.5 text-zinc-500 transition-colors hover:bg-black/10 hover:text-rose-600 dark:text-zinc-400 dark:hover:bg-white/10 dark:hover:text-rose-400"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                    {typeof ingestProgress.total === "number" &&
                      ingestProgress.total > 0 && (
                        <div className="h-1 w-full overflow-hidden rounded-full bg-zinc-300/70 dark:bg-zinc-800">
                          <div
                            className="h-full rounded-full bg-zinc-900 transition-all duration-300 dark:bg-zinc-100"
                            style={{
                              width: `${Math.min(
                                100,
                                Math.round(
                                  ((ingestProgress.done ?? 0) / ingestProgress.total) * 100
                                )
                              )}%`,
                            }}
                          />
                        </div>
                      )}
                  </div>
                )}
                {!ingestProgress && statusMsg && (
                  <p className="text-emerald-700 dark:text-emerald-400">{statusMsg}</p>
                )}
                {!ingestProgress && errorMsg && (
                  <p className="break-words text-rose-700 dark:text-rose-400">{errorMsg}</p>
                )}
              </div>
            )}

            {/* Search filter */}
            {repos.length > 1 && (
              <div className="relative mb-2">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-400" />
                <input
                  type="text"
                  value={searchFilter}
                  onChange={(e) => setSearchFilter(e.target.value)}
                  placeholder="Search"
                  className="w-full rounded-xl border border-zinc-300/70 bg-white/40 py-1.5 pl-8 pr-2.5 text-xs text-zinc-800 placeholder-zinc-500 focus:bg-white/70 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900/50 dark:text-zinc-200"
                />
              </div>
            )}

            <div className="max-h-[168px] space-y-1 overflow-y-auto pr-0.5">
              {filteredRepos.length === 0 ? (
                <button
                  type="button"
                  onClick={() => setShowIngestInput(true)}
                  className="w-full rounded-xl border border-dashed border-zinc-400/70 px-3 py-3 text-left text-xs text-zinc-600 hover:bg-white/40 dark:border-zinc-700 dark:text-zinc-400 dark:hover:bg-white/5"
                >
                  + Index your first GitHub repo
                </button>
              ) : (
                filteredRepos.map((repo) => {
                  const isActive = repo.repo_id === selectedRepoId;
                  const shortName = repo.repo_id.split("__")[1] || repo.repo_id;
                  return (
                    <button
                      key={repo.repo_id}
                      type="button"
                      onClick={() => {
                        setSelectedRepoId(repo.repo_id);
                        const latest = sessions.find((s) => s.repoId === repo.repo_id);
                        setActiveSessionId(latest ? latest.id : createSessionId());
                        setViewerFile(null);
                        setViewerContent("");
                      }}
                      title={repo.repo_id.replace("__", "/")}
                      className={`flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-[13px] transition-all ${
                        isActive
                          ? "surface-active-pill font-medium text-zinc-950 dark:text-zinc-50"
                          : "text-zinc-700 hover:bg-white/40 dark:text-zinc-300 dark:hover:bg-white/[0.04]"
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <FolderGit2 className="h-3.5 w-3.5 shrink-0 opacity-75" />
                        <span className="truncate">{shortName}</span>
                      </span>
                      <span className="shrink-0 rounded-full bg-black/[0.06] px-1.5 py-0.5 text-[10px] font-medium text-zinc-600 dark:bg-white/10 dark:text-zinc-300">
                        {repo.chunks_indexed}
                      </span>
                    </button>
                  );
                })
              )}
            </div>

            {/* History section */}
            <div className="mt-4 flex min-h-0 flex-1 flex-col border-t border-zinc-300/60 pt-3 dark:border-white/[0.06]">
              <div className="mb-1.5 flex items-center justify-between px-1">
                <span className="text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                  History
                </span>
                <button
                  type="button"
                  onClick={handleNewChat}
                  className="text-[11px] font-medium text-zinc-600 transition-colors hover:text-zinc-950 dark:text-zinc-400 dark:hover:text-zinc-100"
                  title="Start a new chat"
                >
                  + New
                </button>
              </div>

              <div className="flex-1 space-y-1 overflow-y-auto pr-0.5">
                {visibleHistory.length === 0 ? (
                  <p className="px-2 py-2 text-[11.5px] text-zinc-500 dark:text-zinc-500">
                    No saved chats yet.
                  </p>
                ) : (
                  visibleHistory.map((session) => {
                    const isActive = session.id === activeSessionId;
                    return (
                      <div
                        key={session.id}
                        className={`group flex items-center gap-1 rounded-xl px-2 py-1.5 text-[12.5px] transition-all ${
                          isActive
                            ? "surface-active-pill font-medium text-zinc-950 dark:text-zinc-50"
                            : "text-zinc-700 hover:bg-white/40 dark:text-zinc-300 dark:hover:bg-white/[0.04]"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => handleSelectSession(session)}
                          className="flex min-w-0 flex-1 items-center gap-2 text-left"
                          title={session.title}
                        >
                          <Clock className="h-3.5 w-3.5 shrink-0 opacity-60" />
                          <span className="truncate">{session.title}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteSession(session.id)}
                          className="hidden shrink-0 rounded-md p-1 text-zinc-400 transition-colors hover:bg-black/10 hover:text-rose-600 group-hover:block dark:hover:bg-white/10 dark:hover:text-rose-400"
                          title="Delete chat"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          </nav>
        )}

        {/* Full-width main chat panel */}
        <main className="flex-1 overflow-hidden">
          <ChatPanel
            repoId={selectedRepoId}
            sessionId={activeSessionId}
            initialMessages={activeSession?.messages ?? []}
            onMessagesChange={handleMessagesChange}
            onNewChat={handleNewChat}
            onSelectCitation={handleSelectCitation}
          />
        </main>
      </div>

      {/* 3. On-demand Code Inspector drawer (ONLY visible after clicking a citation) */}
      {viewerFile && (
        <div className="fixed inset-0 z-40 flex justify-end bg-black/25 p-3 backdrop-blur-[2px] dark:bg-black/55">
          <button
            type="button"
            aria-label="Close code inspector"
            onClick={() => setViewerFile(null)}
            className="flex-1 cursor-default"
          />
          <div className="h-full w-full max-w-2xl">
            <CodeViewer
              filePath={viewerFile}
              content={viewerContent}
              highlightStart={highlightRange.start}
              highlightEnd={highlightRange.end}
              loading={loadingFile}
              onClose={() => setViewerFile(null)}
            />
          </div>
        </div>
      )}
    </div>
  );
}
