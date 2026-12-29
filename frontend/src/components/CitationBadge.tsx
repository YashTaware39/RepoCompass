"use client";

import {
  Braces,
  FileCode2,
  FileJson,
  FileText,
  FileType,
  Terminal,
} from "lucide-react";

function getBasename(filePath: string): string {
  const parts = filePath.split(/[/\\]/);
  return parts[parts.length - 1] || filePath;
}

export function FileTypeIcon({
  filePath,
  className = "h-3.5 w-3.5 shrink-0",
}: {
  filePath: string;
  className?: string;
}) {
  const lower = filePath.toLowerCase();

  // React atom icon for .tsx / .jsx
  if (lower.endsWith(".tsx") || lower.endsWith(".jsx")) {
    return (
      <svg
        viewBox="-11.5 -10.23174 23 20.46348"
        className={`${className} text-sky-600 dark:text-sky-400/80`}
        fill="none"
        aria-hidden="true"
      >
        <circle cx="0" cy="0" r="2.05" fill="currentColor" />
        <g stroke="currentColor" strokeWidth="1.2">
          <ellipse rx="11" ry="4.2" />
          <ellipse rx="11" ry="4.2" transform="rotate(60)" />
          <ellipse rx="11" ry="4.2" transform="rotate(120)" />
        </g>
      </svg>
    );
  }

  if (lower.endsWith(".ts") || lower.endsWith(".js") || lower.endsWith(".mjs")) {
    return <FileCode2 className={`${className} text-sky-600 dark:text-sky-400/80`} />;
  }
  if (lower.endsWith(".py")) {
    return <FileCode2 className={`${className} text-amber-600 dark:text-amber-400/80`} />;
  }
  if (lower.endsWith(".json")) {
    return <FileJson className={`${className} text-amber-600 dark:text-amber-400/80`} />;
  }
  if (lower.endsWith(".md") || lower.endsWith(".txt")) {
    return <FileText className={`${className} text-zinc-500 dark:text-zinc-400`} />;
  }
  if (lower.endsWith(".css") || lower.endsWith(".scss") || lower.endsWith(".html")) {
    return <Braces className={`${className} text-indigo-600 dark:text-indigo-400/80`} />;
  }
  if (lower.endsWith(".sh") || lower.endsWith(".yml") || lower.endsWith(".yaml")) {
    return <Terminal className={`${className} text-emerald-600 dark:text-emerald-400/80`} />;
  }

  return <FileType className={`${className} text-zinc-500 dark:text-zinc-400`} />;
}

interface InlineCitationProps {
  filePath: string;
  startLine: number;
  endLine: number;
  onClick: () => void;
}

export function InlineCitationLink({
  filePath,
  startLine,
  endLine,
  onClick,
}: InlineCitationProps) {
  const basename = getBasename(filePath);
  const rangeLabel = startLine === endLine ? `${startLine}` : `${startLine}-${endLine}`;

  return (
    <button
      type="button"
      onClick={onClick}
      title={`${filePath}:${rangeLabel}`}
      className="mx-0.5 inline-flex items-baseline gap-1 whitespace-nowrap rounded-md border border-zinc-200/90 bg-zinc-100/90 px-1.5 py-[1px] font-mono text-[12px] font-medium text-zinc-700 transition-colors hover:border-zinc-300 hover:bg-zinc-200/70 hover:text-zinc-950 dark:border-zinc-800 dark:bg-zinc-900/90 dark:text-[#7da3c9] dark:hover:border-zinc-700 dark:hover:bg-zinc-800/90 dark:hover:text-sky-300 align-baseline"
    >
      <FileTypeIcon
        filePath={filePath}
        className="relative top-[2px] h-3.5 w-3.5 shrink-0 opacity-85"
      />
      <span>
        {basename}
        <span className="text-[11px] font-normal text-zinc-400 dark:text-zinc-500">
          :{rangeLabel}
        </span>
      </span>
    </button>
  );
}
