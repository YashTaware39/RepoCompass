"use client";

import { memo, useEffect, useId, useMemo, useRef, useState } from "react";
import mermaid from "mermaid";
import { Download, Maximize2, RotateCcw, X, ZoomIn, ZoomOut } from "lucide-react";
import { useTheme } from "./ThemeProvider";

function parseSvgDimensions(svgText: string): { width: number; height: number } {
  const vbMatch = /viewBox=["']\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s*["']/i.exec(
    svgText
  );
  if (vbMatch) {
    const w = Number.parseFloat(vbMatch[3]);
    const h = Number.parseFloat(vbMatch[4]);
    if (w > 0 && h > 0) return { width: w, height: h };
  }
  const wMatch = /\bwidth=["']([\d.]+)(?:px)?["']/i.exec(svgText);
  const hMatch = /\bheight=["']([\d.]+)(?:px)?["']/i.exec(svgText);
  const w = wMatch ? Number.parseFloat(wMatch[1]) : 1200;
  const h = hMatch ? Number.parseFloat(hMatch[1]) : 700;
  return { width: w || 1200, height: h || 700 };
}

/**
 * Strip inline max-width/width="100%" so the SVG renders crisply at any explicit pixel size.
 */
function normalizeSvgForViewer(svgText: string, width: number, height: number): string {
  return svgText.replace(/<svg([^>]*)>/i, (_full, attrs: string) => {
    const cleaned = attrs
      .replace(/\sstyle=["'][^"']*["']/gi, "")
      .replace(/\swidth=["'][^"']*["']/gi, "")
      .replace(/\sheight=["'][^"']*["']/gi, "");
    return `<svg${cleaned} width="${width}" height="${height}" style="display:block;max-width:none;">`;
  });
}

function MermaidBlock({ chart }: { chart: string }) {
  const { theme } = useTheme();
  const id = useId().replace(/:/g, "");
  const [svg, setSvg] = useState<string>("");
  const [failed, setFailed] = useState<boolean>(false);
  const [expanded, setExpanded] = useState<boolean>(false);

  // Pan & zoom state for lightbox viewer
  const [zoom, setZoom] = useState<number>(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState<boolean>(false);
  const dragStartRef = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let active = true;
    const trimmed = chart.trim();
    if (!trimmed) return;

    mermaid.initialize({
      startOnLoad: false,
      theme: theme === "dark" ? "dark" : "neutral",
      securityLevel: "loose",
      suppressErrorRendering: true,
    });

    const renderId = `mermaid-${id}-${theme}`;

    (async () => {
      try {
        await mermaid.parse(trimmed);
        const { svg: rendered } = await mermaid.render(renderId, trimmed);
        if (active) {
          setSvg(rendered);
          setFailed(false);
        }
      } catch {
        const orphan = document.getElementById(`d${renderId}`);
        orphan?.remove();
        if (active) {
          setFailed(true);
        }
      }
    })();

    return () => {
      active = false;
    };
  }, [chart, id, theme]);

  const dims = useMemo(() => (svg ? parseSvgDimensions(svg) : { width: 1200, height: 700 }), [svg]);
  const viewerSvg = useMemo(
    () => (svg ? normalizeSvgForViewer(svg, dims.width, dims.height) : ""),
    [svg, dims]
  );

  function resetView() {
    if (viewportRef.current) {
      const rect = viewportRef.current.getBoundingClientRect();
      const fitX = (rect.width - 64) / dims.width;
      const fitY = (rect.height - 64) / dims.height;
      const initialZoom = Math.min(Math.max(Math.min(fitX, fitY), 0.5), 1.4);
      setZoom(+initialZoom.toFixed(2));
    } else {
      setZoom(1);
    }
    setPan({ x: 0, y: 0 });
  }

  useEffect(() => {
    if (!expanded) return;
    resetView();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expanded]);

  useEffect(() => {
    if (!expanded) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setExpanded(false);
      if (e.key === "+" || e.key === "=") setZoom((z) => Math.min(5, +(z * 1.2).toFixed(2)));
      if (e.key === "-") setZoom((z) => Math.max(0.25, +(z / 1.2).toFixed(2)));
      if (e.key === "0") resetView();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expanded]);

  function handleWheel(e: React.WheelEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    setZoom((prev) => Math.min(5, Math.max(0.25, +(prev * factor).toFixed(3))));
  }

  function handlePointerDown(e: React.PointerEvent<HTMLDivElement>) {
    if (e.button !== 0) return;
    setIsDragging(true);
    dragStartRef.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y };
    e.currentTarget.setPointerCapture(e.pointerId);
  }

  function handlePointerMove(e: React.PointerEvent<HTMLDivElement>) {
    if (!isDragging || !dragStartRef.current) return;
    const dx = e.clientX - dragStartRef.current.x;
    const dy = e.clientY - dragStartRef.current.y;
    setPan({ x: dragStartRef.current.panX + dx, y: dragStartRef.current.panY + dy });
  }

  function handlePointerUp(e: React.PointerEvent<HTMLDivElement>) {
    setIsDragging(false);
    dragStartRef.current = null;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
  }

  function handleDownloadSvg() {
    if (!viewerSvg) return;
    const blob = new Blob([viewerSvg], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "diagram.svg";
    a.click();
    URL.revokeObjectURL(url);
  }

  if (failed || !svg) {
    return (
      <pre className="my-3 overflow-x-auto rounded-xl border border-zinc-300/70 bg-white/60 p-3.5 font-mono text-xs text-zinc-700 dark:border-zinc-800 dark:bg-zinc-900/70 dark:text-zinc-300">
        {chart}
      </pre>
    );
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setExpanded(true)}
        title="Click to enlarge diagram"
        className="diagram-contain group relative my-3 block w-full cursor-zoom-in overflow-x-auto rounded-xl border border-zinc-300/70 bg-white/60 p-4 text-left transition-colors hover:border-zinc-400 dark:border-zinc-800 dark:bg-zinc-900/60 dark:hover:border-zinc-600"
      >
        <span className="pointer-events-none absolute right-2.5 top-2.5 inline-flex items-center gap-1 rounded-lg border border-zinc-300/80 bg-white/90 px-2 py-1 text-[11px] font-medium text-zinc-700 opacity-0 shadow-sm transition-opacity group-hover:opacity-100 dark:border-zinc-700 dark:bg-zinc-900/90 dark:text-zinc-200">
          <Maximize2 className="h-3 w-3" />
          <span>Expand</span>
        </span>
        <div
          className="flex justify-center [&_svg]:max-w-full [&_svg]:h-auto"
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      </button>

      {expanded && (
        <div
          className="fixed inset-0 z-50 flex flex-col bg-black/65 p-4 backdrop-blur-sm dark:bg-black/80"
          onClick={() => setExpanded(false)}
        >
          {/* Lightbox toolbar */}
          <div
            className="mx-auto mb-3 flex w-full max-w-[94vw] items-center justify-between rounded-2xl border border-white/20 bg-white/90 px-4 py-2 shadow-lg dark:border-white/10 dark:bg-[#141518]/95"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center gap-3 text-xs text-zinc-700 dark:text-zinc-300">
              <span className="font-medium">Diagram Viewer · {Math.round(zoom * 100)}%</span>
              <span className="hidden text-[11px] text-zinc-500 sm:inline">
                Scroll to zoom · Drag to pan · Double-click to reset
              </span>
            </div>

            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => setZoom((z) => Math.max(0.25, +(z / 1.25).toFixed(2)))}
                className="rounded-lg p-1.5 text-zinc-600 hover:bg-black/5 dark:text-zinc-300 dark:hover:bg-white/10"
                title="Zoom out (-)"
              >
                <ZoomOut className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={resetView}
                className="rounded-lg p-1.5 text-zinc-600 hover:bg-black/5 dark:text-zinc-300 dark:hover:bg-white/10"
                title="Reset view (0)"
              >
                <RotateCcw className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => setZoom((z) => Math.min(5, +(z * 1.25).toFixed(2)))}
                className="rounded-lg p-1.5 text-zinc-600 hover:bg-black/5 dark:text-zinc-300 dark:hover:bg-white/10"
                title="Zoom in (+)"
              >
                <ZoomIn className="h-4 w-4" />
              </button>
              <div className="mx-1 h-4 w-px bg-zinc-300 dark:bg-zinc-700" />
              <button
                type="button"
                onClick={handleDownloadSvg}
                className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs text-zinc-700 hover:bg-black/5 dark:text-zinc-300 dark:hover:bg-white/10"
                title="Download SVG"
              >
                <Download className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">SVG</span>
              </button>
              <button
                type="button"
                onClick={() => setExpanded(false)}
                className="rounded-lg p-1.5 text-zinc-600 hover:bg-black/5 dark:text-zinc-300 dark:hover:bg-white/10"
                title="Close (Esc)"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          {/* Interactive pan & zoom canvas */}
          <div
            ref={viewportRef}
            onWheel={handleWheel}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
            onDoubleClick={resetView}
            onClick={(e) => e.stopPropagation()}
            className={`relative mx-auto flex w-full max-w-[94vw] flex-1 select-none items-center justify-center overflow-hidden rounded-2xl border border-white/20 bg-[#f4f5f6] shadow-2xl dark:border-white/10 dark:bg-[#111216] ${
              isDragging ? "cursor-grabbing" : "cursor-grab"
            }`}
          >
            <div
              style={{
                transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
                transformOrigin: "center center",
                willChange: "transform",
              }}
              dangerouslySetInnerHTML={{ __html: viewerSvg }}
            />
          </div>
        </div>
      )}
    </>
  );
}

export default memo(MermaidBlock);
