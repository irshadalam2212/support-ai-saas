/**
 * Sample documents for previewing the knowledge base screen before its server exists.
 * They are never sent to or mixed with real API responses, and the page labels them clearly.
 */
import type { KnowledgeSource } from "@/lib/knowledge.api";

const person = { id: "00000000-0000-4000-8000-000000000001", name: "Sample Admin", email: null };
const at = (day: number, hour = 10) => new Date(Date.UTC(2026, 0, day, hour)).toISOString();

export const SAMPLE_SOURCES: KnowledgeSource[] = [
  {
    id: "00000000-0000-4000-8000-0000000000a1",
    title: "Refund policy",
    file_name: "refund-policy.pdf",
    mime_type: "application/pdf",
    size_bytes: 248_000,
    status: "READY",
    visibility: "CUSTOMERS",
    error_message: null,
    chunk_count: 18,
    uploaded_by: person,
    created_at: at(4),
    updated_at: at(4, 11),
    processed_at: at(4, 11),
  },
  {
    id: "00000000-0000-4000-8000-0000000000a2",
    title: "Getting started guide",
    file_name: "getting-started.md",
    mime_type: "text/markdown",
    size_bytes: 31_500,
    status: "PROCESSING",
    visibility: "INTERNAL",
    error_message: null,
    chunk_count: null,
    uploaded_by: person,
    created_at: at(6),
    updated_at: at(6),
    processed_at: null,
  },
  {
    id: "00000000-0000-4000-8000-0000000000a3",
    title: "Shipping times",
    file_name: "shipping-times.txt",
    mime_type: "text/plain",
    size_bytes: 4_200,
    status: "PENDING",
    visibility: "INTERNAL",
    error_message: null,
    chunk_count: null,
    uploaded_by: person,
    created_at: at(6, 12),
    updated_at: at(6, 12),
    processed_at: null,
  },
  {
    id: "00000000-0000-4000-8000-0000000000a4",
    title: "Scanned warranty card",
    file_name: "warranty-scan.pdf",
    mime_type: "application/pdf",
    size_bytes: 3_400_000,
    status: "FAILED",
    visibility: "INTERNAL",
    error_message: "No text could be found in this PDF. It may be a scanned image.",
    chunk_count: null,
    uploaded_by: person,
    created_at: at(5),
    updated_at: at(5, 10),
    processed_at: null,
  },
];
