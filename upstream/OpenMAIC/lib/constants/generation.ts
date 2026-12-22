/**
 * Constants for PDF content generation
 * Shared between client and server code
 */

// DeepSteam r9: upper bound on bundled source text held in one lesson prompt
// (characters). This bounds memory only; it is never used to clip a source.
// The selected model's real context window decides whether a source fits, and
// a larger source is refused with a request for a smaller complete scope.
// Matches MAX_PDF_CONTENT_CHARS in @openmaic/generation.
export const MAX_PDF_CONTENT_CHARS = 4 * 1024 * 1024;

// Maximum number of images to send as vision content parts
export const MAX_VISION_IMAGES = 20;

// Size cap for one course material document (bytes), enforced by the extract
// route on both the multipart and asset-id forms and by the vision-image
// resolution (`resolveVisionImagesForPrompt`) so an oversized asset is
// rejected at `identify` — before any bytes are materialized.
export const MAX_EXTRACT_DOCUMENT_FILE_SIZE_BYTES = 50 * 1024 * 1024;
