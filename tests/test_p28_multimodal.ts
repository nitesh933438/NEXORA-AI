/**
 * Phase 28: Multimodal AI, Document & File Intelligence Frontend Unit Tests
 *
 * Covers:
 * - Client-side allowlist/blocklist/size/traversal pre-upload validation
 * - File size & structured metadata formatting
 * - Multimodal status labels (including backend OCR/vision statuses)
 * - SSE turn attachment metadata extraction
 */
import assert from "node:assert/strict";
import {
  SUPPORTED_UPLOAD_EXTENSIONS,
  BLOCKED_UPLOAD_EXTENSIONS,
  MAX_CLIENT_UPLOAD_BYTES,
  getFileExtension,
  validateClientFileBeforeUpload,
  formatFileSize,
  buildMultimodalStatusLabel,
  formatAttachmentStructureSummary,
  extractTurnAttachments,
} from "../frontend/src/utils/chatStream";

// ---------------------------------------------------------------------------
// 1. Pre-Upload Extension, Security Blocklist, Size & Traversal Validation
// ---------------------------------------------------------------------------
{
  assert.ok(SUPPORTED_UPLOAD_EXTENSIONS.includes(".pdf"));
  assert.ok(SUPPORTED_UPLOAD_EXTENSIONS.includes(".docx"));
  assert.ok(SUPPORTED_UPLOAD_EXTENSIONS.includes(".xlsx"));
  assert.ok(SUPPORTED_UPLOAD_EXTENSIONS.includes(".csv"));
  assert.ok(SUPPORTED_UPLOAD_EXTENSIONS.includes(".png"));
  assert.ok(BLOCKED_UPLOAD_EXTENSIONS.includes(".exe"));
  assert.ok(BLOCKED_UPLOAD_EXTENSIONS.includes(".svg"));
  assert.ok(BLOCKED_UPLOAD_EXTENSIONS.includes(".docm"));

  assert.equal(getFileExtension("report.Q4.PDF"), ".pdf");
  assert.equal(getFileExtension("README"), "");

  assert.deepEqual(
    validateClientFileBeforeUpload({ name: "financial_report.pdf", size: 2048 }),
    { valid: true, extension: ".pdf" }
  );
  assert.deepEqual(
    validateClientFileBeforeUpload({ name: "screenshot.webp", size: 102400 }),
    { valid: true, extension: ".webp" }
  );

  // Blocked dangerous files
  const blockedExe = validateClientFileBeforeUpload({ name: "installer.exe", size: 500 });
  assert.equal(blockedExe.valid, false);
  assert.match(blockedExe.reason, /blocked by security policy/i);

  const blockedSvg = validateClientFileBeforeUpload({ name: "diagram.svg", size: 500 });
  assert.equal(blockedSvg.valid, false);
  assert.match(blockedSvg.reason, /blocked by security policy/i);

  const blockedMacro = validateClientFileBeforeUpload({ name: "invoice.docm", size: 500 });
  assert.equal(blockedMacro.valid, false);

  // Traversal / null-byte / empty / oversize
  const traversal = validateClientFileBeforeUpload({ name: "../../etc/passwd.txt", size: 50 });
  assert.equal(traversal.valid, false);
  assert.match(traversal.reason, /unsafe path characters/i);

  const emptyFile = validateClientFileBeforeUpload({ name: "notes.txt", size: 0 });
  assert.equal(emptyFile.valid, false);
  assert.match(emptyFile.reason, /empty/i);

  const oversized = validateClientFileBeforeUpload({
    name: "big_deck.pdf",
    size: MAX_CLIENT_UPLOAD_BYTES + 1,
  });
  assert.equal(oversized.valid, false);
  assert.match(oversized.reason, /exceeds/i);
}

// ---------------------------------------------------------------------------
// 2. Formatting & Status Badges
// ---------------------------------------------------------------------------
{
  assert.equal(formatFileSize(512), "512 B");
  assert.equal(formatFileSize(2048), "2.0 KB");
  assert.equal(formatFileSize(2 * 1024 * 1024), "2.00 MB");

  assert.equal(
    buildMultimodalStatusLabel({ processing_status: "uploading" }),
    "Uploading & scanning…"
  );
  assert.equal(
    buildMultimodalStatusLabel({ processing_status: "ready", ocr_status: "local_tesseract_completed" }),
    "Ready · OCR extracted"
  );
  assert.equal(
    buildMultimodalStatusLabel({ processing_status: "ready", ocr_status: "vision_model_only" }),
    "Ready · Vision ready"
  );
  assert.equal(
    buildMultimodalStatusLabel({ processing_status: "ready", ocr_status: "not_applicable" }),
    "Ready · Verified"
  );
  assert.equal(
    buildMultimodalStatusLabel({ processing_status: "failed", error_message: "EICAR detected" }),
    "Failed: EICAR detected"
  );

  const pdfSummary = formatAttachmentStructureSummary({
    file_id: "mfile_1",
    filename: "spec.pdf",
    mime_type: "application/pdf",
    detected_format: "pdf",
    media_category: "document",
    size_bytes: 4096,
    processing_status: "ready",
    structured_metadata: { page_count: 12 },
  });
  assert.equal(pdfSummary, "PDF · 4.0 KB · 12 pages");

  const imgSummary = formatAttachmentStructureSummary({
    file_id: "mfile_2",
    filename: "chart.png",
    mime_type: "image/png",
    detected_format: "png",
    media_category: "image",
    size_bytes: 1536,
    processing_status: "ready",
    structured_metadata: { width: 1280, height: 720 },
  });
  assert.equal(imgSummary, "PNG · 1.5 KB · 1280×720");
}

// ---------------------------------------------------------------------------
// 3. SSE Turn Attachment Extraction
// ---------------------------------------------------------------------------
{
  const refs = extractTurnAttachments({
    event: "start",
    data: {
      conversation_id: "conv_1",
      attachments: [
        {
          file_id: "mfile_abc123",
          filename: "q4_budget.xlsx",
          media_category: "document",
          detected_format: "xlsx",
          size_bytes: 8400,
        },
        {
          file_id: "mfile_img999",
          filename: "architecture.png",
          media_category: "image",
          detected_format: "png",
          size_bytes: 42000,
        },
        { bad: true },
      ],
    },
  });
  assert.equal(refs.length, 2);
  assert.equal(refs[0].file_id, "mfile_abc123");
  assert.equal(refs[1].media_category, "image");

  assert.deepEqual(extractTurnAttachments({ event: "done", data: {} }), []);
}

console.log("Phase 28 Multimodal Frontend Unit Tests PASSED!");
