import { describe, expect, it } from 'vitest'
import { movePage, scanAttachment, type ScanPage } from './scan'
import { serverGenerateRequestSchema } from './source-document'

const first: ScanPage = {
  file: new File(['secret-original'], 'one.jpg'),
  blocks: [{ id: 'p1-text', kind: 'text', page: 1, text: 'Страница с описанием результатов.' }],
}
const second: ScanPage = {
  file: new File(['second'], 'two.jpg'),
  blocks: [{ id: 'p1-text', kind: 'text', page: 1, text: 'Таблица продаж' },
    { id: 'p1-table', kind: 'table', rows: [['Город', 'Итог'], ['Омск', null], ['Тула', '120']] }],
}

describe('Сканирование документа', () => {
  it('переносит текст и таблицы вместе, обновляет номера и исключает снимки из запроса', () => {
    const pages = [first, second]
    const scan = scanAttachment(movePage(pages, 1, 0), true)
    const request = serverGenerateRequestSchema.parse({ source: scan.document, slideCount: 8 })
    expect(scan.document.blocks.map(b => b.page)).toEqual([1, 1, 2])
    expect(new Set(scan.document.blocks.map(b => b.id)).size).toBe(3)
    expect(scan.document.blocks[1]).toMatchObject({ rows: [['Город', 'Итог'], ['Омск', null], ['Тула', '120']] })
    expect(JSON.stringify(request)).not.toContain('one.jpg')
    expect(pages[0]).toBe(first)
    expect(scan.compare).toBe(true)
  })
  it('после удаления таблицы сбрасывает сравнения и перенумеровывает страницы', () => {
    const scan = scanAttachment([first], true)
    expect(scan.compare).toBe(false)
    expect(scan.document.blocks[0].page).toBe(1)
  })
  it('проверяет ограничения всего документа', () => {
    expect(() => scanAttachment(Array(251).fill(first))).toThrow()
    expect(() => scanAttachment([{ ...first, blocks: [{ id: 'a', kind: 'text', text: 'a'.repeat(240001) }] }])).toThrow()
  })
})
