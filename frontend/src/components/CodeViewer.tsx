"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Copy, X } from "lucide-react";
import { FileTypeIcon } from "./CitationBadge";

interface Props {
  filePath: string;
  content: string;
  highlightStart?: number;
  highlightEnd?: number;
  loading: boolean;
  onClose: () => void;
}

export default function CodeViewer({
  filePath,
  content,
  highlightStart,
  highlightEnd,
  loading,
  onClose,
}: Props) {
  const highlightRef = useRef<HTMLDivElement | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (highlightRef.current) {
      highlightRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [filePath, highlightStart, content]);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  async function handleCopy() {
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Ignore clipboard errors
    }
  }

  const lines = content.split("\n");

  return (
    <div className="flex h-full flex-col overflow-hidden rounded-2xl border border-white/70 bg-[#ebedee]/95 shadow-2xl backdrop-blur-xl dark:border-white/10 dark:bg-[#111216]/95">
      <div className="flex h-12 shrink-0 items-center justify-between border-b border-zinc-300/70 bg-white/50 px-4 dark:border-zinc-800/80 dark:bg-zinc-900/50">
        <div className="flex items-center gap-2 overflow-hidden">
          <FileTypeIcon filePath={filePath} className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate font-mono text-xs font-medium text-zinc-800 dark:text-zinc-200">
            {filePath}
          </span>
          {highlightStart && highlightEnd && (
            <span className="shrink-0 rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[10.5px] font-medium text-sky-700 dark:text-sky-300">
              L{highlightStart}–{highlightEnd}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={handleCopy}
            className="rounded-lg p-1.5 text-zinc-500 transition-colors hover:bg-black/5 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-white/10 dark:hover:text-zinc-100"
            title="Copy file contents"
          >
            {copied ? (
              <Check className="h-3.5 w-3.5 text-emerald-500" />
            ) : (
              <Copy className="h-3.5 w-3.5" />
            )}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-500 transition-colors hover:bg-black/5 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-white/10 dark:hover:text-zinc-100"
            title="Close inspector (Esc)"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-auto font-mono text-[12px] leading-[1.65]">
        {loading ? (
          <div className="p-6 text-xs text-zinc-500 dark:text-zinc-400">
            Loading file...
          </div>
        ) : (
          <div className="min-w-max py-3">
            {lines.map((line, idx) => {
              const lineNum = idx + 1;
              const isHighlighted =
                highlightStart !== undefined &&
                highlightEnd !== undefined &&
                lineNum >= highlightStart &&
                lineNum <= highlightEnd;
              const isFirstHighlighted = lineNum === highlightStart;

              return (
                <div
                  key={lineNum}
                  ref={isFirstHighlighted ? highlightRef : null}
                  className={`flex px-3.5 transition-colors ${
                    isHighlighted
                      ? "border-l-2 border-sky-600 bg-sky-500/15 dark:border-sky-400 dark:bg-sky-400/12"
                      : "border-l-2 border-transparent hover:bg-black/[0.03] dark:hover:bg-white/[0.03]"
                  }`}
                >
                  <span className="w-10 shrink-0 select-none pr-3 text-right text-zinc-400 dark:text-zinc-600">
                    {lineNum}
                  </span>
                  <pre className="whitespace-pre text-zinc-800 dark:text-zinc-200">
                    {line || " "}
                  </pre>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
