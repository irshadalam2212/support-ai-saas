/**
 * Knowledge base API client.
 *
 * An API server older than Phase 5 answers these requests with 404; the page then
 * says the knowledge base isn't connected instead of showing an error.
 */
import { z } from "zod";

import { ApiError, getErrorDetail } from "@/lib/api";
import { apiRequest, getFastApiBaseUrl } from "@/lib/fastapi.api";

export const SOURCE_STATUSES = ["PENDING", "PROCESSING", "READY", "FAILED"] as const;
/** INTERNAL documents answer staff only; CUSTOMERS documents can also answer customers. */
export const SOURCE_VISIBILITIES = ["INTERNAL", "CUSTOMERS"] as const;

/** Agreed limits. The server will enforce the same ones. */
export const ACCEPTED_FILES = {
  extensions: [".pdf", ".txt", ".md"],
  mimeTypes: ["application/pdf", "text/plain", "text/markdown"],
  maxBytes: 5 * 1024 * 1024,
  label: "PDF, TXT, or Markdown, up to 5 MB",
};

const timestamp = z.string().datetime({ offset: true });

const sourceSchema = z.object({
  id: z.string().uuid(),
  title: z.string(),
  file_name: z.string(),
  mime_type: z.string(),
  size_bytes: z.number().int().nonnegative(),
  status: z.enum(SOURCE_STATUSES),
  visibility: z.enum(SOURCE_VISIBILITIES),
  error_message: z.string().nullable(),
  chunk_count: z.number().int().nonnegative().nullable(),
  uploaded_by: z.object({ id: z.string().uuid(), name: z.string().nullable(), email: z.string().nullable() }).nullable(),
  created_at: timestamp,
  updated_at: timestamp,
  processed_at: timestamp.nullable(),
});

const sourceListSchema = z.object({
  items: z.array(sourceSchema),
  total: z.number().int().nonnegative(),
  page: z.number().int().positive(),
  page_size: z.number().int().positive(),
});

export type SourceStatus = (typeof SOURCE_STATUSES)[number];
export type SourceVisibility = (typeof SOURCE_VISIBILITIES)[number];
export type KnowledgeSource = z.infer<typeof sourceSchema>;
export type KnowledgeSourceList = z.infer<typeof sourceListSchema>;

function sourcesPath(workspaceId: string, sourceId?: string) {
  const base = `/workspaces/${encodeURIComponent(workspaceId)}/knowledge/sources`;
  return sourceId ? `${base}/${encodeURIComponent(sourceId)}` : base;
}

// Only https links are followed, so a bad response can never run script in the page.
const downloadLinkSchema = z.object({ url: z.url({ protocol: /^https$/ }), expires_in: z.number().int().positive() });

/** Documents still processing after this long count as stuck; the server then allows a retry. */
export const STUCK_AFTER_MS = 15 * 60 * 1000;

export function isStuck(source: KnowledgeSource, now = Date.now()) {
  return (source.status === "PENDING" || source.status === "PROCESSING") && now - Date.parse(source.updated_at) > STUCK_AFTER_MS;
}

/** True when the server answers but has no knowledge base endpoints yet. */
export function isNotConnected(error: unknown) {
  return error instanceof ApiError && (error.status === 404 || error.status === 405) && error.message === "Not Found";
}

function toSource(result: unknown): KnowledgeSource {
  const parsed = sourceSchema.safeParse(result);
  if (!parsed.success) throw new Error("SupportAI returned an unexpected knowledge source.");
  return parsed.data;
}

export async function listSources(
  accessToken: string,
  workspaceId: string,
  { q, status, page, pageSize }: { q: string; status: SourceStatus | null; page: number; pageSize: number },
): Promise<KnowledgeSourceList> {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (q.trim()) params.set("q", q.trim());
  if (status) params.set("status", status);
  const result = await apiRequest(`${sourcesPath(workspaceId)}?${params}`, accessToken, "GET");
  const parsed = sourceListSchema.safeParse(result);
  if (!parsed.success) throw new Error("SupportAI returned an unexpected list of knowledge sources.");
  return parsed.data;
}

/** Uploads one file. XMLHttpRequest is used because fetch cannot report upload progress. */
export function uploadSource(
  accessToken: string,
  workspaceId: string,
  file: File,
  title: string,
  visibility: SourceVisibility,
  onProgress: (percent: number) => void,
  signal?: AbortSignal,
): Promise<KnowledgeSource> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    const form = new FormData();
    form.append("file", file);
    if (title.trim()) form.append("title", title.trim());
    form.append("visibility", visibility);

    request.open("POST", `${getFastApiBaseUrl()}${sourcesPath(workspaceId)}`);
    request.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    request.setRequestHeader("Accept", "application/json");
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    request.onload = () => {
      let body: unknown;
      try {
        body = JSON.parse(request.responseText);
      } catch {
        body = null;
      }
      if (request.status >= 200 && request.status < 300) {
        try {
          resolve(toSource(body));
        } catch (error) {
          reject(error);
        }
        return;
      }
      reject(new ApiError(getErrorDetail(body) ?? `Upload failed (HTTP ${request.status}).`, request.status));
    };
    request.onerror = () => reject(new Error("Could not reach SupportAI. Check your connection and try again."));
    request.onabort = () => reject(new DOMException("Upload cancelled", "AbortError"));
    signal?.addEventListener("abort", () => request.abort());
    request.send(form);
  });
}

/** Owners and admins choose whether customers may get answers from a document. */
export async function updateSourceVisibility(accessToken: string, workspaceId: string, sourceId: string, visibility: SourceVisibility) {
  return toSource(await apiRequest(sourcesPath(workspaceId, sourceId), accessToken, "PATCH", { visibility }));
}

export async function retrySource(accessToken: string, workspaceId: string, sourceId: string) {
  return toSource(await apiRequest(`${sourcesPath(workspaceId, sourceId)}/retry`, accessToken, "POST"));
}

/** A link to the original file that works for about a minute. */
export async function getDownloadLink(accessToken: string, workspaceId: string, sourceId: string): Promise<string> {
  const parsed = downloadLinkSchema.safeParse(await apiRequest(`${sourcesPath(workspaceId, sourceId)}/download`, accessToken, "GET"));
  if (!parsed.success) throw new Error("SupportAI returned an unexpected download link.");
  return parsed.data.url;
}

export async function deleteSource(accessToken: string, workspaceId: string, sourceId: string): Promise<void> {
  await apiRequest(sourcesPath(workspaceId, sourceId), accessToken, "DELETE");
}

/** Checks a file before upload so people get an answer straight away. */
export function checkFile(file: File): string | null {
  const name = file.name.toLowerCase();
  if (!ACCEPTED_FILES.extensions.some((extension) => name.endsWith(extension))) {
    return `“${file.name}” is not a supported file type. Use ${ACCEPTED_FILES.label}.`;
  }
  if (file.size === 0) return `“${file.name}” is empty.`;
  if (file.size > ACCEPTED_FILES.maxBytes) return `“${file.name}” is larger than 5 MB.`;
  return null;
}

export function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
