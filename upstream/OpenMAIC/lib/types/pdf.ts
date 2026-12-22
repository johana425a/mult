/**
 * PDF parsing result types
 * Extended to support advanced features from providers like MinerU
 */

import type { ClassroomImageSource, SourceDocumentLocator } from './generation';

/**
 * Parsed PDF content with text and images
 */
export interface ParsedPdfContent {
  /** Extracted text content from the PDF */
  text: string;

  /** Array of images as base64 data URLs */
  images: string[];

  /**
   * DeepSteam: provenance of each entry in `images` (same order, one-based
   * image_index), as reported by the document reader. Present only when every
   * image carries a real source location.
   */
  image_sources?: ClassroomImageSource[];

  /** Extracted tables (MinerU feature) */
  tables?: Array<{
    page: number;
    data: string[][];
    caption?: string;
  }>;

  /** Extracted formulas (MinerU feature) */
  formulas?: Array<{
    page: number;
    latex: string;
    position?: { x: number; y: number; width: number; height: number };
  }>;

  /** Layout analysis (MinerU feature) */
  layout?: Array<{
    page: number;
    type: 'title' | 'text' | 'image' | 'table' | 'formula';
    content: string;
    position?: { x: number; y: number; width: number; height: number };
  }>;

  /** Metadata about the PDF */
  metadata?: {
    fileName?: string;
    fileSize?: number;
    pageCount: number;
    parser?: string; // 'unpdf' | 'mineru'
    processingTime?: number;
    taskId?: string; // MinerU task ID
    /** Image ID to base64 URL mapping (used in generation pipeline) */
    imageMapping?: Record<string, string>; // e.g., { "img_1": "data:image/png;base64,..." }
    /** PdfImage array with page numbers (used in generation pipeline) */
    pdfImages?: Array<{
      id: string;
      src: string;
      pageNumber: number;
      description?: string;
      width?: number;
      height?: number;
      /**
       * Pool asset id of the image bytes. Present only on cache-rebuilt
       * results in asset-id mode (RFC #1153 part 2 C): a server-backed cache
       * hit names the image's pool asset instead of materializing its bytes.
       */
      assetId?: string;
      /** DeepSteam: reader asset id of the original figure or page image. */
      originalId?: string;
      /** DeepSteam: SHA-256 of the original document that contains this image. */
      sourceDocumentId?: string;
      sourceDocumentName?: string;
      /** DeepSteam: real page/slide/paragraph location in the original. */
      sourceLocator?: SourceDocumentLocator;
    }>;
    [key: string]: unknown;
  };
}

/**
 * Request parameters for PDF parsing
 */
export interface ParsePdfRequest {
  /** PDF file to parse */
  pdf: File;
}

/**
 * Response from PDF parsing API
 */
export interface ParsePdfResponse {
  success: boolean;
  data?: ParsedPdfContent;
  error?: string;
}
