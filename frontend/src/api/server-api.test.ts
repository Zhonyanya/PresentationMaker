import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import JSZip from 'jszip'
import { createServerApi } from './server-api'
import { presentationSchema } from '@/domain/presentation'
import { buildPptxBytes } from '@/export/pptx-export'

const id = '11111111-1111-4111-8111-111111111111'
const document = JSON.parse(readFileSync(new URL('../../../backend/app/ml/fixtures/all-layouts.json', import.meta.url), 'utf8'))
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

describe('серверный контракт v1', () => {
  it('передаёт на проверку только версию и номер слайда, сохраняет частичный результат', async () => {
    const data = { checked: 1, skipped: 1, issues: [{
      fragment: 'Запуск', quote: 'План запуска', page: 2, block: 'a', start: 0, stop: 12, reason: 'status',
    }] }
    const mock = vi.fn().mockResolvedValueOnce(json({ csrf_token: 'csrf' })).mockResolvedValueOnce(json(data))
    const api = createServerApi({ baseUrl: '', fetch: mock })
    expect(await api.review(id, 'current', 2, new AbortController().signal)).toEqual(data)
    const [path, init] = mock.mock.calls[1]
    expect(path).toBe(`/api/v1/presentations/${id}/review`)
    expect(init.headers['X-CSRF-Token']).toBe('csrf')
    expect(JSON.parse(init.body)).toEqual({ document_token: 'current', slide: 2 })
  })

  it('общая фикстура Python проходит Zod и экспортируется редактируемым PPTX без мутации', async () => {
    const value = presentationSchema.parse(document)
    const before = JSON.stringify(value)
    const pptx = await buildPptxBytes(value, { includeNotes: true })
    const zip = await JSZip.loadAsync(pptx)
    for (let n = 1; n <= 6; n++) {
      const xml = await zip.file(`ppt/slides/slide${n}.xml`)!.async('string')
      expect(xml).toContain('<p:txBody>')
      expect(xml).toContain(value.slides[n - 1].title)
    }
    expect(await zip.file('ppt/notesSlides/notesSlide3.xml')!.async('string')).toContain('Заметки докладчика')
    expect(JSON.stringify(value)).toBe(before)
  })

  it('получает CSRF, отправляет slideCount и ключ, принимает 202, а не документ', async () => {
    const mock = vi.fn().mockResolvedValueOnce(json({ csrf_token: 'csrf' })).mockResolvedValueOnce(json({ presentation_id: id, job_id: id, status_url: `/api/v1/jobs/${id}` }, 202))
    const api = createServerApi({ baseUrl: '', fetch: mock })
    const result = await api.generate({ text: 'я'.repeat(100), slideCount: 8 }, 'stable-key')
    expect(result.job_id).toBe(id)
    expect(mock.mock.calls[1][0]).toBe('/api/v1/presentations')
    expect(mock.mock.calls[1][1]).toMatchObject({ credentials: 'include', headers: { 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'stable-key' } })
    expect(JSON.parse(mock.mock.calls[1][1].body).slideCount).toBe(8)
  })

  it('передаёт PDF-блоки с пустыми ячейками в обычное задание сравнений', async () => {
    const source = { blocks: [{ id: 'p1-table-1', kind: 'table', rows: [['Группа', null]] }] }
    const mock = vi.fn()
      .mockResolvedValueOnce(json({ csrf_token: 'csrf' }))
      .mockResolvedValueOnce(json({ ...source, import_report: [{ page: 1, status: 'native', regions: ['limit'] }] }))
      .mockResolvedValueOnce(json({ presentation_id: id, job_id: id, status_url: '/job' }, 202))
    const api = createServerApi({ baseUrl: '', fetch: mock })
    const file = new File(['%PDF-'], 'report.pdf')
    const extracted = await api.readPdfSource(file)
    expect(extracted.import_report?.[0].regions).toEqual(['limit'])
    await api.generate({ source: extracted, mode: 'comparisons', slideCount: 5 }, 'stable-key')
    expect(mock.mock.calls[1][0]).toBe('/api/v1/presentations/pdf-source')
    expect(mock.mock.calls[1][1].body).toBe(file)
    expect(mock.mock.calls[2][0]).toBe('/api/v1/presentations')
    expect(JSON.parse(mock.mock.calls[2][1].body)).toEqual({ source, mode: 'comparisons', slideCount: 5 })
  })

  it.each([[401, 'unauthorized'], [403, 'forbidden'], [404, 'not_found'], [409, 'conflict']])('явно различает HTTP %i', async (status, code) => {
    const api = createServerApi({ baseUrl: '', fetch: vi.fn(async () => json({ error: { code: 'SAFE_ERROR', message: 'Ошибка' } }, Number(status))) })
    await expect(api.current(id)).rejects.toMatchObject({ code, status })
  })

  it.each([[502, 'server'], [504, 'timeout'], [413, 'validation']])('HTML-ответ прокси %i даёт понятную ошибку, а не «неверный формат»', async (status, code) => {
    const api = createServerApi({ baseUrl: '', fetch: vi.fn(async () => new Response('<html>nginx</html>', { status: Number(status) })) })
    await expect(api.current(id)).rejects.toMatchObject({ code, status })
  })

  it('при устаревшем CSRF-токене берёт новый и повторяет запрос один раз', async () => {
    const accepted = { presentation_id: id, job_id: id, status_url: `/api/v1/jobs/${id}` }
    const mock = vi.fn()
      .mockResolvedValueOnce(json({ csrf_token: 'old' }))
      .mockResolvedValueOnce(json({ error: { code: 'CSRF_REJECTED', message: 'Обновите сессию' } }, 403))
      .mockResolvedValueOnce(json({ csrf_token: 'new' }))
      .mockResolvedValueOnce(json(accepted, 202))
    const api = createServerApi({ baseUrl: '', fetch: mock })
    await expect(api.generate({ text: 'я'.repeat(100), slideCount: 8 }, 'same-key')).resolves.toMatchObject({ job_id: id })
    expect(mock).toHaveBeenCalledTimes(4)
    expect(mock.mock.calls[3][1]).toMatchObject({ headers: { 'X-CSRF-Token': 'new', 'Idempotency-Key': 'same-key' } })
  })

  it('другие 403 не повторяет', async () => {
    const mock = vi.fn()
      .mockResolvedValueOnce(json({ csrf_token: 'csrf' }))
      .mockResolvedValue(json({ error: { code: 'ORIGIN_REJECTED', message: 'Нет' } }, 403))
    const api = createServerApi({ baseUrl: '', fetch: mock })
    await expect(api.generate({ text: 'я'.repeat(100), slideCount: 8 }, 'k')).rejects.toMatchObject({ code: 'forbidden' })
    expect(mock).toHaveBeenCalledTimes(2)
  })

  it('список, удаление презентации и аккаунта отправляют DELETE с CSRF и экранированным ID', async () => {
    const item = { presentation_id: id, title: 'Доклад', slide_count: 6, updated_at: '2026-10-31T10:00:00+00:00', active: false }
    const mock = vi.fn()
      .mockResolvedValueOnce(json({ presentations: [item] }))
      .mockResolvedValueOnce(json({ csrf_token: 'csrf' }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    const api = createServerApi({ baseUrl: '', fetch: mock })
    expect(await api.list()).toEqual([item])
    await api.remove(id)
    expect(mock.mock.calls[2][0]).toBe(`/api/v1/presentations/${id}`)
    expect(mock.mock.calls[2][1]).toMatchObject({ method: 'DELETE', headers: { 'X-CSRF-Token': 'csrf' } })
    await api.deleteAccount('пароль')
    expect(mock.mock.calls[3][0]).toBe('/api/v1/auth/me')
    expect(JSON.parse(mock.mock.calls[3][1].body)).toEqual({ password: 'пароль' })
  })

  it('не принимает невалидный документ и не нормализует ID повторно', async () => {
    // Копия: общая фикстура не должна меняться, даже если проверка ниже упадёт
    const broken = structuredClone(document)
    broken.slides[0].layout = 'unknown'
    const mock = vi.fn()
      .mockResolvedValueOnce(json({ presentation_id: id, document, document_token: 'token', requested_slide_count: 8, slide_count: 6, active_job: null }))
      .mockResolvedValueOnce(json({ presentation_id: id, document: broken, document_token: 'token', requested_slide_count: 8, slide_count: 6, active_job: null }))
    const api = createServerApi({ baseUrl: '', fetch: mock })
    expect((await api.current(id)).document?.slides.map((s) => s.id)).toEqual(document.slides.map((s: { id: string }) => s.id))
    await expect(api.current(id)).rejects.toMatchObject({ code: 'invalid_response' })
  })
})

describe('ошибки и смена пользователя', () => {
  const failure = (status: number) => json({ error: { code: 'X', message: 'Сообщение сервера' } }, status)

  it('401 сообщает приложению об окончании сессии, кроме неудачного входа', async () => {
    const dispatch = vi.fn()
    vi.stubGlobal('dispatchEvent', dispatch)
    try {
      const mock = vi.fn().mockResolvedValueOnce(failure(401))
        .mockResolvedValueOnce(json({ csrf_token: 'csrf' })).mockResolvedValueOnce(failure(401))
      const api = createServerApi({ baseUrl: '', fetch: mock })
      await expect(api.me()).rejects.toMatchObject({ code: 'unauthorized' })
      expect(dispatch).toHaveBeenCalledTimes(1)
      expect(dispatch.mock.calls[0][0].type).toBe('pm:unauthorized')
      await expect(api.authenticate('login', 'user', 'неверный')).rejects.toMatchObject({ code: 'unauthorized' })
      expect(dispatch).toHaveBeenCalledTimes(1)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('ответ, пришедший после выхода, не применяется к новому пользователю', async () => {
    let resolve!: (response: Response) => void
    const api = createServerApi({ baseUrl: '', fetch: vi.fn(() => new Promise<Response>((r) => { resolve = r })) })
    const pending = api.me()
    api.forget()
    resolve(json({ user: { id, login: 'прежний' } }))
    await expect(pending).rejects.toMatchObject({ code: 'aborted' })
  })

  it('отмена вызывающим — aborted, истечение времени — timeout', async () => {
    const hang = vi.fn((_: unknown, init: RequestInit) => new Promise<Response>((_, reject) => {
      init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    }))
    const caller = new AbortController()
    const pending = createServerApi({ baseUrl: '', fetch: hang as unknown as typeof fetch }).status(id, caller.signal)
    caller.abort()
    await expect(pending).rejects.toMatchObject({ code: 'aborted' })
    const slow = createServerApi({ baseUrl: '', fetch: hang as unknown as typeof fetch, requestTimeoutMs: 5 })
    await expect(slow.status(id)).rejects.toMatchObject({ code: 'timeout' })
  })

  it('коды ответа и сбои сети сводятся к понятным категориям', async () => {
    const api = (response: () => Promise<Response>) => createServerApi({ baseUrl: '', fetch: vi.fn(response) })
    await expect(api(async () => failure(429)).list()).rejects.toMatchObject({ code: 'rate_limited', message: 'Сообщение сервера' })
    await expect(api(async () => failure(404)).list()).rejects.toMatchObject({ code: 'not_found' })
    await expect(api(async () => { throw new TypeError('Failed to fetch') }).list()).rejects.toMatchObject({ code: 'network' })
    await expect(api(async () => new Response('<html>ok</html>', { status: 200 })).list()).rejects.toMatchObject({ code: 'invalid_response' })
    // Страница прокси вместо JSON: категория берётся из статуса
    await expect(api(async () => new Response('<html>Bad Gateway</html>', { status: 502 })).list()).rejects.toMatchObject({ code: 'server' })
  })
})

it('передаёт фото как файл и использует распознанный текст в генерации', async () => {
  const source = { blocks: [{ id: 'p1-text', kind: 'text', page: 1, text: 'Продажи выросли на 12 процентов.' }] }
  const review = [{ key: '0.3', word: '12', confidence: 96, crop: 'data:image/jpeg;base64,QQ==' }]
  const mock = vi.fn()
    .mockResolvedValueOnce(json({ csrf_token: 'csrf' }))
    .mockResolvedValueOnce(json({ ...source, review }))
    .mockResolvedValueOnce(json({ presentation_id: id, job_id: id, status_url: '/job' }, 202))
  const api = createServerApi({ baseUrl: '', fetch: mock })
  const file = new File(['photo'], 'scan.jpg', { type: 'image/jpeg' })
  const extracted = await api.readPhotoSource(file)
  expect(extracted.review).toEqual(review)
  expect(mock.mock.calls[1][0]).toBe('/api/v1/presentations/photo-source')
  expect(mock.mock.calls[1][1].body).toBe(file)
  expect(mock.mock.calls[1][1].headers['X-CSRF-Token']).toBe('csrf')
  await api.generate({ source: extracted, slideCount: 5 }, 'photo-key')
  expect(JSON.parse(mock.mock.calls[2][1].body)).toEqual({ source, slideCount: 5 })
})
