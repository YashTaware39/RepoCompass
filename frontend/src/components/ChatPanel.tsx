"use client";

import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown, { Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowUp,
  Loader2,
  RotateCcw,
  Search,
  Sparkles,
} from "lucide-react";
import { ChatMessagePayload, streamQuery } from "@/lib/api";
import { StoredMessage } from "@/lib/chatHistory";
import { FileTypeIcon, InlineCitationLink } from "./CitationBadge";
import MermaidBlock from "./MermaidBlock";

const SINGLE_CITE_INNER =
  /^`?([A-Za-z0-9_./\\-]+(?:\.[A-Za-z0-9]+)?):(\d+)(?:\s*[-–—]\s*(\d+))?`?$/;

const BRACKETED_CITATION_PATTERN =
  /`?\\?\[(`?[^\[\]\n]+?:\d+(?:\s*[-–—]\s*\d+)?`?(?:,\s*`?[^\[\]\n]+?:\d+(?:\s*[-–—]\s*\d+)?`?)*)\\?\]`?/g;

const REMARK_PLUGINS = [remarkGfm];

const allowCiteUrlTransform = (url: string) =>
  url.startsWith("cite://") ? url : url;

function formatCitationsAsLinks(markdown: string): string {
  const segments = markdown.split(/(^```[\s\S]*?^```)/gm);
  return segments
    .map((segment) => {
      if (segment.startsWith("```")) return segment;
      return segment.replace(BRACKETED_CITATION_PATTERN, (fullMatch, inner: string) => {
        const parts = inner.split(",").map((p) => p.trim());
        const links: string[] = [];
        for (const part of parts) {
          const m = SINGLE_CITE_INNER.exec(part);
          if (!m) return fullMatch;
          const filePath = m[1];
          const start = m[2];
          const end = m[3] || start;
          links.push(
            `[${filePath}:${start}-${end}](cite://${encodeURIComponent(filePath)}#${start}-${end})`
          );
        }
        return links.join(" ");
      });
    })
    .join("");
}

type Message = StoredMessage;

interface MessageItemProps {
  msg: Message;
  isLastStreaming: boolean;
  onSelectCitation: (filePath: string, startLine: number, endLine: number) => void;
  onEnlargeImage: (img: { src: string; alt: string }) => void;
}

const MessageItem = memo(function MessageItem({
  msg,
  isLastStreaming,
  onSelectCitation,
  onEnlargeImage,
}: MessageItemProps) {
  const formattedContent = useMemo(
    () =>
      formatCitationsAsLinks(
        msg.content || (isLastStreaming ? "Thinking..." : "")
      ),
    [msg.content, isLastStreaming]
  );

  const markdownComponents = useMemo<Components>(
    () => ({
      img({ src, alt, ...props }) {
        const srcStr = typeof src === "string" ? src : "";
        return (
          <img
            src={srcStr}
            alt={alt || "Diagram"}
            onClick={() =>
              srcStr && onEnlargeImage({ src: srcStr, alt: alt || "Image" })
            }
            title="Click to enlarge"
            className="my-3 max-h-96 cursor-zoom-in rounded-xl border border-zinc-300/70 object-contain transition-opacity hover:opacity-90 dark:border-zinc-800"
            {...props}
          />
        );
      },
      a({ href, children, ...props }) {
        if (href?.startsWith("cite://")) {
          const raw = href.slice("cite://".length);
          const [encodedPath, range] = raw.split("#");
          const filePath = decodeURIComponent(encodedPath || "");
          const [startStr, endStr] = (range || "1-1").split("-");
          const startLine = Number.parseInt(startStr, 10) || 1;
          const endLine = Number.parseInt(endStr || startStr, 10) || startLine;
          return (
            <InlineCitationLink
              filePath={filePath}
              startLine={startLine}
              endLine={endLine}
              onClick={() => onSelectCitation(filePath, startLine, endLine)}
            />
          );
        }
        return (
          <a
            href={href}
            target="_blank"
            rel="noreferrer"
            className="underline decoration-zinc-400 underline-offset-2 hover:text-zinc-950 dark:hover:text-white"
            {...props}
          >
            {children}
          </a>
        );
      },
      code({ className, children, ...props }) {
        const match = /language-(\w+)/.exec(className || "");
        if (match?.[1] === "mermaid") {
          return <MermaidBlock chart={String(children)} />;
        }
        if (!className) {
          const raw = String(children).trim().replace(/^\[|\]$/g, "");
          const citeMatch = SINGLE_CITE_INNER.exec(raw);
          if (citeMatch) {
            const filePath = citeMatch[1];
            const startLine = Number.parseInt(citeMatch[2], 10) || 1;
            const endLine =
              Number.parseInt(citeMatch[3] || citeMatch[2], 10) || startLine;
            return (
              <InlineCitationLink
                filePath={filePath}
                startLine={startLine}
                endLine={endLine}
                onClick={() => onSelectCitation(filePath, startLine, endLine)}
              />
            );
          }
        }
        return (
          <code className={className} {...props}>
            {children}
          </code>
        );
      },
    }),
    [onSelectCitation, onEnlargeImage]
  );

  if (msg.role === "user") {
    return (
      <div className="chat-message-row animate-message-in flex justify-end">
        <div className="max-w-[80%] rounded-2xl bg-zinc-900 px-4 py-2.5 text-[14px] leading-relaxed text-zinc-50 shadow-sm dark:bg-zinc-100 dark:text-zinc-900">
          {msg.content}
        </div>
      </div>
    );
  }

  return (
    <div className="chat-message-row animate-message-in space-y-3">
      {msg.rewrittenQuery && (
        <div className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-zinc-300/70 bg-white/50 px-2.5 py-1 text-[11px] text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900/80 dark:text-zinc-400">
          <Search className="h-3 w-3 shrink-0" />
          <span className="truncate font-mono">{msg.rewrittenQuery}</span>
        </div>
      )}

      <div className="md-prose break-words">
        <ReactMarkdown
          remarkPlugins={REMARK_PLUGINS}
          urlTransform={allowCiteUrlTransform}
          components={markdownComponents}
        >
          {formattedContent}
        </ReactMarkdown>
      </div>

      {msg.citations && msg.citations.length > 0 && (
        <div className="pt-2">
          <p className="mb-1.5 text-[10.5px] font-medium uppercase tracking-wider text-zinc-500">
            Sources
          </p>
          <div className="flex flex-wrap gap-1.5">
            {msg.citations.map((c, idx) => (
              <button
                key={`${c.file_path}:${c.start_line}-${idx}`}
                type="button"
                onClick={() =>
                  onSelectCitation(c.file_path, c.start_line, c.end_line)
                }
                title={`${c.file_path}:${c.start_line}-${c.end_line}`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/70 bg-white/55 px-2 py-1 font-mono text-[11.5px] text-zinc-700 transition-colors hover:bg-white/90 hover:text-zinc-950 dark:border-zinc-800 dark:bg-zinc-900/70 dark:text-[#7da3c9] dark:hover:border-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-sky-300"
              >
                <FileTypeIcon
                  filePath={c.file_path}
                  className="h-3.5 w-3.5 shrink-0 opacity-85"
                />
                <span>
                  {c.file_path}
                  <span className="text-zinc-400 dark:text-zinc-500">
                    :{c.start_line}-{c.end_line}
                  </span>
                  {c.symbol_name ? (
                    <span className="text-zinc-400 dark:text-zinc-500">
                      {" "}
                      ({c.symbol_name})
                    </span>
                  ) : null}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
});

interface ComposerProps {
  disabled: boolean;
  streaming: boolean;
  placeholder: string;
  onSubmit: (text: string) => void;
}

/**
 * Isolated composer component so typing NEVER re-renders the message list.
 */
const ChatComposer = memo(function ChatComposer({
  disabled,
  streaming,
  placeholder,
  onSubmit,
}: ComposerProps) {
  const [input, setInput] = useState("");

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || disabled || streaming) return;
    setInput("");
    onSubmit(trimmed);
  }

  return (
    <div className="px-6 pb-5 pt-2">
      <form
        onSubmit={handleSubmit}
        className="mx-auto flex max-w-3xl items-center gap-2 rounded-2xl border border-white/80 bg-white/95 p-1.5 pl-4 shadow-sm focus-within:bg-white focus-within:shadow dark:border-white/10 dark:bg-zinc-900 dark:focus-within:border-white/20"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={disabled || streaming}
          placeholder={placeholder}
          className="flex-1 bg-transparent py-1.5 text-sm text-zinc-900 placeholder-zinc-500 focus:outline-none disabled:opacity-50 dark:text-zinc-100 dark:placeholder-zinc-500"
        />
        <button
          type="submit"
          disabled={disabled || !input.trim() || streaming}
          aria-label="Send message"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-zinc-900 text-white transition-colors hover:bg-zinc-800 disabled:opacity-30 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
        >
          {streaming ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <ArrowUp className="h-4 w-4" />
          )}
        </button>
      </form>
    </div>
  );
});

interface Props {
  repoId: string;
  sessionId: string;
  initialMessages: Message[];
  externalPrompt?: { id: number; text: string } | null;
  onMessagesChange: (messages: Message[]) => void;
  onNewChat: () => void;
  onSelectCitation: (filePath: string, startLine: number, endLine: number) => void;
}

const SUGGESTED_QUESTIONS = [
  "Give me a high-level architecture overview of this repository.",
  "Where is the main entry point and how are requests routed?",
  "Draw a Mermaid diagram of the core data flow.",
];

export default function ChatPanel({
  repoId,
  sessionId,
  initialMessages,
  externalPrompt,
  onMessagesChange,
  onNewChat,
  onSelectCitation,
}: Props) {
  const [messages, setMessages] = useState<Message[]>(initialMessages);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState("");
  const [enlargedImage, setEnlargedImage] = useState<{ src: string; alt: string } | null>(null);

  const messagesRef = useRef<Message[]>(messages);
  const pendingTokenRef = useRef("");
  const tokenTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  messagesRef.current = messages;

  useEffect(() => {
    setMessages(initialMessages);
    setError("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId]);

  useEffect(() => {
    if (messages.length > 0 && !streaming) {
      onMessagesChange(messages);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages, streaming]);

  useEffect(() => {
    if (externalPrompt && repoId && !streaming) {
      void ask(externalPrompt.text);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [externalPrompt?.id]);

  const ask = useCallback(
    async (questionText: string) => {
      if (!repoId || !questionText.trim() || streaming) return;

      const q = questionText.trim();
      const historyPayload: ChatMessagePayload[] = messagesRef.current
        .filter((m) => m.content.trim().length > 0)
        .slice(-6)
        .map((m) => ({ role: m.role, content: m.content }));

      setError("");
      setStreaming(true);

      setMessages((prev) => [
        ...prev,
        { role: "user", content: q },
        { role: "assistant", content: "", citations: [], rewrittenQuery: null },
      ]);

      try {
        await streamQuery(
          repoId,
          q,
          historyPayload,
          (citations, rewrittenQuery) => {
            setMessages((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last?.role === "assistant") {
                next[next.length - 1] = {
                  ...last,
                  citations,
                  rewrittenQuery,
                };
              }
              return next;
            });
          },
          (token) => {
            pendingTokenRef.current += token;
            if (tokenTimerRef.current) return;
            tokenTimerRef.current = setTimeout(() => {
              const chunk = pendingTokenRef.current;
              pendingTokenRef.current = "";
              tokenTimerRef.current = null;
              if (!chunk) return;
              setMessages((prev) => {
                const next = [...prev];
                const last = next[next.length - 1];
                if (last?.role === "assistant") {
                  next[next.length - 1] = { ...last, content: last.content + chunk };
                }
                return next;
              });
            }, 40);
          },
          () => {}
        );
      } catch (err) {
        setError(err instanceof Error ? err.message : "Query failed");
      } finally {
        if (tokenTimerRef.current) clearTimeout(tokenTimerRef.current);
        tokenTimerRef.current = null;
        const remaining = pendingTokenRef.current;
        pendingTokenRef.current = "";
        if (remaining) {
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            if (last?.role === "assistant") {
              next[next.length - 1] = { ...last, content: last.content + remaining };
            }
            return next;
          });
        }
        setStreaming(false);
      }
    },
    [repoId, streaming]
  );

  const handleEnlargeImage = useCallback((img: { src: string; alt: string }) => {
    setEnlargedImage(img);
  }, []);

  return (
    <div className="flex h-full flex-col">
      {/* Subtle panel top bar */}
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-zinc-300/60 px-6 dark:border-white/[0.06]">
        <div className="flex items-center gap-2 overflow-hidden">
          <h2 className="truncate text-sm font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
            {repoId ? repoId.replace("__", "/") : "Assistant"}
          </h2>
          {messages.length > 0 && (
            <span className="hidden rounded-full border border-zinc-300/70 bg-white/50 px-2 py-0.5 text-[10.5px] font-medium text-zinc-500 dark:border-zinc-800 dark:bg-zinc-900/70 dark:text-zinc-400 sm:inline">
              {Math.min(messages.length, 6)} context msgs
            </span>
          )}
        </div>

        {messages.length > 0 && (
          <button
            type="button"
            onClick={onNewChat}
            disabled={streaming}
            className="inline-flex items-center gap-1.5 rounded-full border border-zinc-300/70 bg-white/50 px-2.5 py-1 text-xs font-medium text-zinc-700 transition-colors hover:bg-white/80 disabled:opacity-40 dark:border-zinc-800 dark:bg-zinc-900/70 dark:text-zinc-300 dark:hover:bg-zinc-800"
          >
            <RotateCcw className="h-3 w-3" />
            <span>New chat</span>
          </button>
        )}
      </div>

      {/* Scrollable conversation area */}
      <div className="flex-1 overflow-y-auto px-6 py-6 overscroll-contain">
        <div className="mx-auto max-w-3xl space-y-6">
          {messages.length === 0 ? (
            <div className="mt-14 flex flex-col items-center text-center">
              <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-2xl surface-active-pill text-zinc-800 dark:text-zinc-100">
                <Sparkles className="h-5 w-5" />
              </div>
              <h1 className="text-2xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
                {repoId ? repoId.replace("__", "/") : "Codebase Assistant"}
              </h1>
              <p className="mt-1.5 max-w-md text-sm text-zinc-600 dark:text-zinc-400">
                {repoId
                  ? "Ask about architecture, routes, or flows. Click any citation pill to inspect the exact source code."
                  : "Index a GitHub repository from the sidebar to begin exploring."}
              </p>

              {repoId && (
                <div className="mt-8 grid w-full max-w-xl gap-2.5">
                  {SUGGESTED_QUESTIONS.map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => ask(q)}
                      className="rounded-xl border border-white/70 bg-white/45 px-4 py-3 text-left text-sm text-zinc-800 shadow-sm transition-all hover:bg-white/75 dark:border-white/[0.07] dark:bg-white/[0.03] dark:text-zinc-300 dark:hover:bg-white/[0.07]"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : (
            messages.map((msg, i) => (
              <MessageItem
                key={i}
                msg={msg}
                isLastStreaming={streaming && i === messages.length - 1}
                onSelectCitation={onSelectCitation}
                onEnlargeImage={handleEnlargeImage}
              />
            ))
          )}

          {error && (
            <div className="rounded-xl border border-rose-300 bg-rose-50/90 px-3.5 py-2.5 text-xs text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-300">
              {error}
            </div>
          )}
        </div>
      </div>

      {/* Isolated floating composer */}
      <ChatComposer
        disabled={!repoId}
        streaming={streaming}
        placeholder={
          repoId
            ? "Ask anything about this repository..."
            : "Index a repository first..."
        }
        onSubmit={ask}
      />

      {/* Enlarged image lightbox */}
      {enlargedImage && (
        <div
          className="animate-overlay-in fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-6 backdrop-blur-sm"
          onClick={() => setEnlargedImage(null)}
        >
          <img
            src={enlargedImage.src}
            alt={enlargedImage.alt}
            onClick={(e) => e.stopPropagation()}
            className="max-h-[90vh] max-w-[92vw] rounded-2xl border border-white/10 object-contain shadow-2xl"
          />
        </div>
      )}
    </div>
  );
}


