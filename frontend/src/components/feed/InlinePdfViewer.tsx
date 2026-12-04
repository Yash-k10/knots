import React, { useEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Download,
  FileText,
  Loader2,
  Maximize2,
} from "lucide-react";
import {
  GlobalWorkerOptions,
  getDocument,
  type PDFDocumentProxy,
  type RenderTask,
} from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface FriendlyDocumentInfo {
  title: string;
  downloadName: string;
  extension: string;
}

/**
 * Derives a clean, human-readable title and download filename for an uploaded document,
 * replacing auto-generated storage UUIDs with contextual labels.
 */
export function getFriendlyDocumentInfo(
  url: string,
  postContent?: string | null,
  authorFirstName?: string | null
): FriendlyDocumentInfo {
  const cleanUrl = url.split("?")[0];
  const rawName = cleanUrl.split("/").pop() || "document.pdf";
  const lastDot = rawName.lastIndexOf(".");
  const baseName = lastDot > 0 ? rawName.slice(0, lastDot) : rawName;
  const ext = lastDot > 0 ? rawName.slice(lastDot + 1).toUpperCase() : "PDF";
  const extLower = ext.toLowerCase();

  const firstName = authorFirstName?.trim() || "";
  const safeAuthor = firstName.replace(/[^a-zA-Z0-9_-]/g, "");

  if (!UUID_REGEX.test(baseName)) {
    const readable = baseName.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
    return {
      title: readable || "Document",
      downloadName: rawName,
      extension: ext,
    };
  }

  const lowerContent = (postContent || "").toLowerCase();
  let label = "Document";

  if (/\b(resume|cv)\b/.test(lowerContent)) {
    label = firstName ? `${firstName}'s Resume` : "Resume";
  } else if (lowerContent.includes("nptel") && lowerContent.includes("certificate")) {
    label = "NPTEL Certificate";
  } else if (lowerContent.includes("internship") && lowerContent.includes("certificate")) {
    label = "Internship Certificate";
  } else if (lowerContent.includes("completion") && lowerContent.includes("certificate")) {
    label = "Completion Certificate";
  } else if (lowerContent.includes("certificate")) {
    label = firstName ? `${firstName}'s Certificate` : "Certificate";
  } else if (lowerContent.includes("nptel")) {
    label = "NPTEL Document";
  } else if (/\b(circular|notice)\b/.test(lowerContent)) {
    label = "Campus Notice";
  } else if (/\b(report|paper|research)\b/.test(lowerContent)) {
    label = "Research / Project Report";
  } else if (firstName) {
    label = `${firstName}'s Document`;
  }

  const slug = label.replace(/['’]/g, "").replace(/[^a-zA-Z0-9]+/g, "_").replace(/^_|_$/g, "");
  const downloadPrefix =
    safeAuthor && !slug.toLowerCase().startsWith(safeAuthor.toLowerCase())
      ? `${safeAuthor}_${slug}`
      : slug;

  return {
    title: label,
    downloadName: `${downloadPrefix || "Document"}.${extLower}`,
    extension: ext,
  };
}

/**
 * Triggers a direct file download without opening a new browser tab.
 */
export async function triggerDirectDownload(url: string, filename: string): Promise<void> {
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error("Fetch failed");
    const blob = await response.blob();
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  } catch {
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }
}

interface InlinePdfViewerProps {
  url: string;
  title: string;
  downloadName: string;
  onExpand?: () => void;
  variant?: "card" | "modal";
}

export const InlinePdfViewer: React.FC<InlinePdfViewerProps> = ({
  url,
  title,
  downloadName,
  onExpand,
  variant = "card",
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState<number>(0);
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [loading, setLoading] = useState<boolean>(true);
  const [renderFailed, setRenderFailed] = useState<boolean>(false);
  const [isDownloading, setIsDownloading] = useState<boolean>(false);
  const [containerWidth, setContainerWidth] = useState<number>(0);

  // Track inner surface width for crisp, distortion-free canvas scaling
  useEffect(() => {
    const el = surfaceRef.current;
    if (!el) return;
    const updateWidth = () => {
      const width = el.clientWidth;
      if (width > 0) setContainerWidth(width);
    };
    updateWidth();
    const observer = new ResizeObserver(updateWidth);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Load PDF document
  useEffect(() => {
    let cancelled = false;
    let loadedDoc: PDFDocumentProxy | null = null;
    setLoading(true);
    setRenderFailed(false);
    setCurrentPage(1);
    setNumPages(0);

    const loadingTask = getDocument({ url });
    loadingTask.promise
      .then((doc) => {
        if (cancelled) {
          doc.cleanup();
          return;
        }
        loadedDoc = doc;
        setPdfDoc(doc);
        setNumPages(doc.numPages);
      })
      .catch(() => {
        if (!cancelled) {
          setRenderFailed(true);
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
      loadingTask.destroy().catch(() => {});
      if (loadedDoc) {
        loadedDoc.cleanup().catch(() => {});
      }
    };
  }, [url]);

  // Render active page to canvas
  useEffect(() => {
    if (!pdfDoc || !canvasRef.current || containerWidth <= 0) return;
    let cancelled = false;
    let renderTask: RenderTask | null = null;

    const renderPage = async () => {
      try {
        const page = await pdfDoc.getPage(currentPage);
        if (cancelled || !canvasRef.current) return;

        const baseViewport = page.getViewport({ scale: 1 });
        const isLandscape = baseViewport.width > baseViewport.height;
        const paddingOffset = variant === "modal" ? 40 : 32;
        const availWidth = Math.max(containerWidth - paddingOffset, 220);
        const maxCardHeight = isLandscape ? 390 : 420;

        const widthScale = availWidth / baseViewport.width;
        const heightScale = maxCardHeight / baseViewport.height;
        const targetScale =
          variant === "modal"
            ? Math.min(widthScale, (window.innerHeight * 0.72) / baseViewport.height, 2.0)
            : Math.min(widthScale, heightScale, 1.6);

        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const safeScale = Math.max(targetScale, 0.35);
        const viewport = page.getViewport({ scale: safeScale * dpr });

        const canvas = canvasRef.current;
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);

        // Lock CSS width and keep height:auto so aspect ratio NEVER distorts
        const logicalWidth = Math.floor(viewport.width / dpr);
        canvas.style.width = `${logicalWidth}px`;
        canvas.style.maxWidth = "100%";
        canvas.style.height = "auto";

        const canvasContext = canvas.getContext("2d");
        if (!canvasContext) return;

        renderTask = page.render({
          canvasContext,
          viewport,
        });
        await renderTask.promise;
        if (!cancelled) {
          setLoading(false);
        }
      } catch (err: any) {
        if (err?.name !== "RenderingCancelledException" && !cancelled) {
          setRenderFailed(true);
          setLoading(false);
        }
      }
    };

    renderPage();

    return () => {
      cancelled = true;
      if (renderTask) {
        renderTask.cancel();
      }
    };
  }, [pdfDoc, currentPage, containerWidth, variant]);

  const handleDownload = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (isDownloading) return;
    setIsDownloading(true);
    try {
      await triggerDirectDownload(url, downloadName);
    } finally {
      setIsDownloading(false);
    }
  };

  const handlePrevPage = (e: React.MouseEvent) => {
    e.stopPropagation();
    setCurrentPage((p) => Math.max(1, p - 1));
  };

  const handleNextPage = (e: React.MouseEvent) => {
    e.stopPropagation();
    setCurrentPage((p) => Math.min(numPages, p + 1));
  };

  if (variant === "modal") {
    return (
      <div
        ref={surfaceRef}
        className="w-full h-full flex flex-col items-center justify-center bg-[#F3F1FA] p-3 sm:p-5 overflow-auto relative"
      >
        {loading && !renderFailed && (
          <div className="flex flex-col items-center gap-2 text-[#5851A4]">
            <Loader2 className="w-7 h-7 animate-spin text-[#4B63D2]" />
            <span className="text-xs font-semibold">Loading document...</span>
          </div>
        )}

        {renderFailed ? (
          <iframe
            src={`${url}#toolbar=0&navpanes=0&view=FitH`}
            title={title}
            className="w-full h-full border-none rounded-xl bg-white"
          />
        ) : (
          <div className="relative flex flex-col items-center">
            <canvas
              ref={canvasRef}
              className={`rounded-xl shadow-md bg-white border border-[#EAE4F7] max-w-full h-auto ${
                loading ? "opacity-0" : "opacity-100 transition-opacity duration-200"
              }`}
            />
            {numPages > 1 && (
              <div className="mt-3 flex items-center gap-3 bg-white/95 backdrop-blur-sm border border-[#EAE4F7] px-3.5 py-1.5 rounded-full shadow-sm">
                <button
                  type="button"
                  onClick={handlePrevPage}
                  disabled={currentPage <= 1}
                  className="p-1 rounded-full text-[#4B63D2] hover:bg-[#FAF9FD] disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
                  aria-label="Previous page"
                >
                  <ChevronLeft className="w-4 h-4" />
                </button>
                <span className="text-xs font-bold text-[#1E2746] tabular-nums">
                  Page {currentPage} of {numPages}
                </span>
                <button
                  type="button"
                  onClick={handleNextPage}
                  disabled={currentPage >= numPages}
                  className="p-1 rounded-full text-[#4B63D2] hover:bg-[#FAF9FD] disabled:opacity-35 cursor-pointer disabled:cursor-not-allowed"
                  aria-label="Next page"
                >
                  <ChevronRight className="w-4 h-4" />
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      className="my-3 rounded-2xl border border-[#EAE4F7] bg-[#FAF9FD] overflow-hidden shadow-xs hover:border-[#4B63D2]/35 transition-all"
    >
      {/* KNOTS Clean Document Header Bar */}
      <div className="px-3.5 py-2.5 bg-white/90 border-b border-[#EAE4F7] flex items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="w-8 h-8 rounded-xl bg-rose-50 text-rose-500 border border-rose-100 flex items-center justify-center shrink-0">
            <FileText className="w-4 h-4" />
          </div>
          <div className="min-w-0 flex items-center gap-2 flex-wrap">
            <span className="text-xs sm:text-sm font-bold text-[#1E2746] truncate">
              {title}
            </span>
            {numPages > 0 && (
              <span className="text-[11px] font-bold text-[#4B63D2] bg-[#4B63D2]/10 px-2 py-0.5 rounded-full shrink-0">
                {numPages === 1 ? "1 page" : `${currentPage} / ${numPages} pages`}
              </span>
            )}
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={handleDownload}
            disabled={isDownloading}
            title={`Download ${downloadName}`}
            className="px-2.5 py-1.5 rounded-xl bg-[#FAF9FD] hover:bg-[#EAE4F7]/60 text-[#4B63D2] border border-[#EAE4F7] text-xs font-bold flex items-center gap-1.5 transition-colors cursor-pointer disabled:opacity-60"
          >
            {isDownloading ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Download className="w-3.5 h-3.5" />
            )}
            <span className="hidden sm:inline">Download</span>
          </button>

          {onExpand && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onExpand();
              }}
              title="Expand document"
              aria-label="Expand document"
              className="p-1.5 rounded-xl bg-[#FAF9FD] hover:bg-[#EAE4F7]/60 text-[#5851A4] border border-[#EAE4F7] transition-colors cursor-pointer"
            >
              <Maximize2 className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Inline Document Surface */}
      <div
        ref={surfaceRef}
        onClick={onExpand}
        className={`relative group bg-[#F3F1FA] p-3 sm:p-4 flex items-center justify-center min-h-[220px] ${
          onExpand ? "cursor-pointer" : ""
        }`}
      >
        {loading && !renderFailed && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-[#F3F1FA]/80 z-10">
            <Loader2 className="w-6 h-6 animate-spin text-[#4B63D2]" />
            <span className="text-[11px] font-semibold text-[#5851A4]">
              Rendering document...
            </span>
          </div>
        )}

        {renderFailed ? (
          <iframe
            src={`${url}#toolbar=0&navpanes=0&view=FitH`}
            title={title}
            className="w-full h-[380px] rounded-xl border border-[#EAE4F7] bg-white"
          />
        ) : (
          <div className="relative flex items-center justify-center w-full">
            <canvas
              ref={canvasRef}
              className="rounded-xl shadow-sm bg-white border border-[#EAE4F7] block mx-auto"
            />
            {onExpand && !loading && (
              <span className="opacity-0 group-hover:opacity-100 transition-opacity absolute bottom-2 right-2 bg-[#1E2746]/85 text-white text-[11px] font-bold px-3 py-1 rounded-full backdrop-blur-sm shadow-md flex items-center gap-1.5 pointer-events-none">
                <Maximize2 className="w-3 h-3 text-[#FFD21A]" />
                <span>Click to expand</span>
              </span>
            )}

            {/* Multi-page inline navigation arrows */}
            {numPages > 1 && (
              <>
                <button
                  type="button"
                  onClick={handlePrevPage}
                  disabled={currentPage <= 1}
                  aria-label="Previous page"
                  className="absolute left-2 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-white/95 hover:bg-white text-[#1E2746] border border-[#EAE4F7] shadow-md flex items-center justify-center transition-all cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
                >
                  <ChevronLeft className="w-4 h-4" />
                </button>
                <button
                  type="button"
                  onClick={handleNextPage}
                  disabled={currentPage >= numPages}
                  aria-label="Next page"
                  className="absolute right-2 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-white/95 hover:bg-white text-[#1E2746] border border-[#EAE4F7] shadow-md flex items-center justify-center transition-all cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
                >
                  <ChevronRight className="w-4 h-4" />
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
