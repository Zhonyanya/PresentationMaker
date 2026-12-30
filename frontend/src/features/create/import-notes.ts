import type { PdfSourceImport } from '@/domain/source-document'

const messages = new Map([
  ['limit', 'Достигнут лимит распознавания'],
  ['timeout', 'Не хватило времени на распознавание'],
  ['unavailable', 'Распознавание недоступно'],
  ['missing_language', 'Не удалось загрузить языки распознавания'],
  ['failed', 'Ошибка при чтении изображения'],
  ['margin_only', 'Удалось прочитать только колонтитулы'],
  ['table_only', 'Прочитана таблица. Проверьте текст вокруг неё'],
  ['table_overlap', 'Проверьте порядок текста и таблицы'],
  ['no_text', 'На странице не найден текст'],
  ['image_without_text', 'На части изображений текст не найден'],
])

export function pdfImportNotes(report: PdfSourceImport['import_report']): string[] {
  const groups = new Map<string, Set<number>>()
  for (const { page, status, regions } of report ?? []) {
    const reasons = [status, ...regions.map(code => code === 'no_text' ? 'image_without_text' : code)]
    for (const code of reasons) {
      const message = messages.get(code)
      if (!message) continue
      if (!groups.has(message)) groups.set(message, new Set())
      groups.get(message)!.add(page)
    }
  }
  return Array.from(groups, ([message, pages]) => `${message} (стр. ${[...pages].join(', ')}).`)
}
