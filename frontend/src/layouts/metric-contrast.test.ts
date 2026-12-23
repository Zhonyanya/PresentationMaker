import { expect, it } from 'vitest'
import { inspectCard } from '@/test/metric-cards'
import { contrastRatio, presentationTheme } from '@/theme/presentation-theme'
import { auditMetricContrast } from './layout-audit'
import { buildPresentationScenes } from './registry'

it.each(['#123456', '#F2F4F7', '#777777'])('keeps both metrics readable in preview and PPTX with %s', async primary => {
  const { measurements, warnings } = await inspectCard(primary)
  expect(measurements.map(m => m.value)).toEqual(['ExampleA', '314', 'ExampleB', '159'])
  expect(warnings).toEqual([])
  for (const { scene, pptx } of measurements) {
    expect(pptx).toEqual(scene)
    expect(contrastRatio(pptx[0], pptx[1])).toBeGreaterThanOrEqual(4.5)
  }
  if (primary === '#123456') expect(measurements[0].scene[0]).toBe(primary)
})

it('identifies each low contrast field against its own tile', () => {
  const [scene] = buildPresentationScenes([{
    id: 'm', layout: 'text', title: 'Metrics', body: '',
    composition: { kind: 'metric', values: [
      { label: 'First', value: '314' }, { label: 'Second', value: '159' },
    ] },
  }], presentationTheme)
  const { surface, primary } = presentationTheme.colors
  for (const el of scene.elements) {
    if (el.type !== 'text') continue
    if (el.paragraphs[0]?.text === 'First') el.style.color = surface
    if (el.paragraphs[0]?.text === '159') el.style.color = primary
  }
  expect(auditMetricContrast(scene)).toEqual([
    expect.objectContaining({ code: 'low-contrast', field: 'metricLabel', ratio: 1 }),
    expect.objectContaining({ code: 'low-contrast', field: 'metricValue', ratio: 1 }),
  ])
})
