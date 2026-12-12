import type { SourceAttachment, SourceDocument } from './source-document'
import { FileImportError } from '@/lib/file-import'

export type ScanPage = { file: File; blocks: SourceDocument['blocks'] }

export function isPhoto(file: File) {
  return file.type.startsWith('image/') || /[.](jpe?g|png|webp|heic|heif)$/i.test(file.name)
}

export function scanAttachment(pages: ScanPage[], compare = false): SourceAttachment {
  if (!pages.length || pages.length > 250) throw new FileImportError('Допустимо от 1 до 250 страниц.')
  const blocks = pages.flatMap(({ blocks }, i) => blocks.map((block, j) => ({
    ...block, id: `p${i + 1}-${block.kind}-${j + 1}`, page: i + 1,
  })))
  const content = blocks.map(b => b.kind === 'text' ? b.text : b.kind === 'table'
    ? [b.caption, ...b.rows.map(row => row.join('\t'))].filter(Boolean).join('\n') : b.caption || '').join('\n\n')
  const images = blocks.reduce((sum, b) => sum + (b.kind === 'illustration' ? b.png?.length || 0 : 0), 0)
  if (blocks.length > 10000 || content.length > 240000 || images > 512000 ||
      new TextEncoder().encode(JSON.stringify(blocks)).length > 1950000) {
    throw new FileImportError('Документ слишком большой. Разделите его на части.')
  }
  return {
    name: `Скан документа · страниц: ${pages.length}`, pages, document: { blocks },
    compare: compare && blocks.some(b => b.kind === 'table' && b.comparable !== false),
  }
}

export function movePage(pages: ScanPage[], from: number, to: number) {
  const next = pages.slice()
  next.splice(to, 0, ...next.splice(from, 1))
  return next
}
