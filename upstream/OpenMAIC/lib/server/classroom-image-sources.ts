// DeepSteam: preserve document-reader figure provenance in classroom generation.
import { imageDimensionsFromDataUrl } from '@openmaic/generation';
import type { ClassroomDocumentContent, ClassroomImageSource, SourceDocumentLocator } from '@/lib/types/generation';
import type { SourceImage } from '@/lib/server/source-grounding';

/** A formula that the application cut out of a page to check its transcription. */
const FORMULA_CROP = 'original_formula_crop';
const numericLocatorKeys = new Set(['page', 'slide', 'paragraph', 'table', 'line_start', 'line_end', 'row', 'image']);
const locatorKeys = new Set([...numericLocatorKeys, 'page_kind', 'sheet', 'part', 'section']);

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function boundedString(value: unknown, max: number): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= max && !/[\u0000-\u001f\u007f]/.test(value);
}

function validLocator(value: unknown): value is SourceDocumentLocator {
  if (!record(value) || Object.keys(value).length === 0) return false;
  for (const [key, item] of Object.entries(value)) {
    if (!locatorKeys.has(key)) return false;
    if (numericLocatorKeys.has(key) && (!Number.isSafeInteger(item) || Number(item) <= 0)) return false;
    if (key === 'page_kind' && (item !== 'pdf_physical' || value.page === undefined)) return false;
    if (key === 'sheet' && !boundedString(item, 128)) return false;
    if (key === 'part' && (typeof item !== 'string' || !/^\/word\/(?:header\d+|footer\d+|footnotes|endnotes|comments)\.xml$/.test(item))) return false;
    if (key === 'section' && item !== 'word_supplement') return false;
  }
  if (value.line_end !== undefined && (value.line_start === undefined || Number(value.line_end) < Number(value.line_start))) return false;
  if (value.image !== undefined && Object.keys(value).length !== 1) return false;
  if ((value.part !== undefined || value.section !== undefined) &&
      (value.part === undefined || value.section !== 'word_supplement' || Object.keys(value).length !== 2)) return false;
  return true;
}

export function validClassroomImageSources(value: unknown, imageCount: number): value is ClassroomImageSource[] {
  return Array.isArray(value) && value.length === imageCount && value.every((item, index) => {
    if (!record(item) || item.image_index !== index + 1) return false;
    if (!boundedString(item.asset_id, 512) || !validLocator(item.locator)) return false;
    if (item.role !== undefined && !['page', 'figure', FORMULA_CROP].includes(item.role as string)) return false;
    if (item.has_figure !== undefined && typeof item.has_figure !== 'boolean') return false;
    if (item.shows !== undefined && !boundedString(item.shows, 200)) return false;
    if (typeof item.document_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(item.document_sha256)) return false;
    return item.source_document_name === undefined || (boundedString(item.source_document_name, 160) && !/[\\/]/.test(item.source_document_name));
  });
}

const WHERE: Array<[keyof SourceDocumentLocator, string]> = [['slide', 'slide'], ['sheet', 'sheet'], ['paragraph', 'paragraph'], ['line_start', 'line']];

export function buildClassroomSourceImages(content?: ClassroomDocumentContent): SourceImage[] {
  if (content?.image_sources !== undefined && !validClassroomImageSources(content.image_sources, content.images.length)) {
    throw new Error('Invalid source image metadata');
  }
  return (content?.images ?? []).map((src, index) => {
    const source = content?.image_sources?.[index];
    const place = source && WHERE.filter(([key]) => source.locator[key] !== undefined).map(([key, word]) => `${word} ${source.locator[key]}`).join(', ');
    return {
      id: `img_${index + 1}`,
      src,
      pageNumber: source?.locator.page ?? 0,
      ...imageDimensionsFromDataUrl(src),
      ...(source ? {
        originalId: source.asset_id,
        sourceDocumentId: source.document_sha256,
        role: source.role === FORMULA_CROP ? 'formula' as const
          : source.role ?? (/^pdf-page:\d+$/.test(source.asset_id) ? 'page' as const : 'figure' as const),
        ...(source.has_figure === undefined ? {} : { hasFigure: source.has_figure }),
        ...(place || source.shows ? { description: [place && `from ${place}`, source.shows].filter(Boolean).join(': ') } : {}),
      } : { role: 'figure' as const }),
    };
  });
}

/** The pictures that a page of the lesson may show: figures, and a whole page of
 * the material only where it may hold a figure that nobody cut out. */
export function picturesForPages(images: SourceImage[]): SourceImage[] {
  return images.filter(image => image.role !== 'page' || (image.hasFigure !== false &&
    !images.some(other => other.role === 'figure' && other.pageNumber > 0 && other.pageNumber === image.pageNumber
      && other.sourceDocumentId === image.sourceDocumentId)));
}
