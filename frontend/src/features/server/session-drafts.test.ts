import { expect, it } from 'vitest'
import type { CurrentPresentation } from '@/api/server-api'
import { SessionDrafts } from './session-drafts'

function current(id: string): CurrentPresentation {
  return { presentation_id: id, document_token: null, document: null,
    requested_slide_count: 7, slide_count: null, active_job: null }
}

const form = {
  fields: {
    title: 'A', text: 'Source A', slideCount: 9, themeId: 'urfu' as const,
    brandbook: { name: 'A', primary: '#123456', accent: '#654321' },
  },
  attachment: { name: 'A.pdf', compare: true, document: { blocks: [] } },
}

it('keeps form data and attachment with the accepted ID across A → B → A', () => {
  const drafts = new SessionDrafts()
  drafts.bind('A')
  expect(drafts.switchTo(current('A'), form)).toBeNull()
  const b = drafts.switchTo(current('B'), form)!
  expect(b).toEqual({ fields: { title: '', text: '', slideCount: 7 }, attachment: null })
  expect(drafts.switchTo(current('A'), b)).toEqual(form)
})

it('recovers unsent work after a library visit without leaking it to the opened document', () => {
  const drafts = new SessionDrafts()
  const b = drafts.switchTo(current('B'), form)!
  expect(b.fields.text).toBe('')
  expect(drafts.hasUnsent).toBe(true)
  expect(drafts.switchTo(null, b)).toEqual(form)
  expect(drafts.hasUnsent).toBe(false)
})

it.each(['delete', 'logout'])('discards inactive private drafts on %s', operation => {
  const drafts = new SessionDrafts()
  drafts.bind('A')
  const b = drafts.switchTo(current('B'), form)!
  if (operation === 'delete') drafts.forget('A')
  else drafts.clear()
  const a = drafts.switchTo(current('A'), b)!
  expect(a.fields.text).toBe('')
  expect(a.attachment).toBeNull()
})
