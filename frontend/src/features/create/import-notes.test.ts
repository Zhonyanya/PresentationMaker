import { expect, it } from 'vitest'
import { pdfImportNotes } from './import-notes'

it('совместим с прежним ответом и не предупреждает о прочитанных областях', () => {
  expect(pdfImportNotes(undefined)).toEqual([])
  expect(pdfImportNotes([{ page: 1, status: 'recognized', regions: ['page_ocr'] }])).toEqual([])
})

it('показывает причины раздельно без повторов номера страницы', () => {
  expect(pdfImportNotes([
    { page: 3, status: 'native', regions: ['limit', 'limit', 'no_text'] },
    { page: 4, status: 'limit', regions: ['page_ocr'] },
  ])).toEqual([
    'Достигнут лимит распознавания (стр. 3, 4).',
    'На части изображений текст не найден (стр. 3).',
  ])
})
