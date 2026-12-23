import { DOCUMENT_MIME_TYPES } from '../mime';
import type { DocumentExtractorProvider } from '../types';
import { getDocumentExtractorManifestEntry } from './manifest';

/** In the order the workspace reads text files: UTF-16 with its mark, UTF-8, and what Chinese programs without Unicode write. */
function decodeText(buffer: Buffer): string {
  const mark = buffer.length >= 2 ? buffer.readUInt16BE(0) : 0;
  for (const encoding of [mark === 0xfffe ? 'utf-16le' : mark === 0xfeff ? 'utf-16be' : 'utf-8', 'gb18030']) {
    try {
      return new TextDecoder(encoding, { fatal: true }).decode(buffer);
    } catch {
      // Not written in this encoding.
    }
  }
  return new TextDecoder('utf-8').decode(buffer);
}

export const textDocumentExtractorProvider: DocumentExtractorProvider = {
  // Metadata comes from the browser-safe manifest — single source of truth for
  // the extractor identity (RFC #1153 part 1); the implementation is attached
  // here. The 'plain-text' entry is static and pinned by the registry sync test.
  ...getDocumentExtractorManifestEntry('plain-text')!,
  async extract(input) {
    const text = decodeText(input.buffer);
    const isMarkdown =
      input.mimeType === DOCUMENT_MIME_TYPES.markdown || input.mimeType === 'text/x-markdown';
    return {
      metadata: {
        fileName: input.fileName,
        fileSize: input.fileSize,
        mimeType: input.mimeType,
        providerId: 'plain-text',
      },
      blocks: [
        {
          id: 'text_1',
          type: isMarkdown ? 'markdown' : 'text',
          text,
        },
      ],
      assets: [],
      diagnostics: [],
    };
  },
};
