/** Compare a synthetic metric card in the scene and in its exported slide XML. */
import JSZip from 'jszip'
import { presentationSchema } from '@/domain/presentation'
import { buildPptxBytes } from '@/export/pptx-export'
import { auditPresentation } from '@/layouts/layout-audit'
import { buildPresentationScenes } from '@/layouts/registry'
import type { SceneText } from '@/layouts/scene'
import { resolvePresentationTheme } from '@/theme/theme-presets'

export async function inspectCard(primary: string) {
  const deck = presentationSchema.parse({
    title: 'Synthetic',
    brandbook: { name: 'Test', primary, accent: '#A00000' },
    slides: [
      { id: 'a', layout: 'title', title: 'Example' },
      {
        id: 'b', layout: 'text', title: 'Metrics', body: '',
        composition: { kind: 'metric', values: [
          { label: 'ExampleA', value: '314' }, { label: 'ExampleB', value: '159' },
        ] },
      },
      { id: 'c', layout: 'closing', title: 'End' },
    ],
  })
  const theme = resolvePresentationTheme(deck.themeId, deck.brandbook)
  const scene = buildPresentationScenes(deck.slides, theme)[1]
  const archive = await JSZip.loadAsync(await buildPptxBytes(deck))
  const xml = await archive.file('ppt/slides/slide2.xml')?.async('string')
  if (!xml) throw new Error('Missing slide')
  const shapes = xml.split('<p:sp>').slice(1).map(part => part.split('</p:sp>')[0])
  const fields = scene.elements.filter((el): el is SceneText =>
    el.type === 'text' && (el.field === 'metricLabel' || el.field === 'metricValue'))
  const measurements = fields.map(({ box, style, paragraphs }) => {
    const value = paragraphs[0].text
    const tile = scene.elements.find(el => el.type === 'rect'
      && el.box.x <= box.x && el.box.y <= box.y
      && el.box.x + el.box.w >= box.x + box.w && el.box.y + el.box.h >= box.y + box.h)
    if (tile?.type !== 'rect') throw new Error('Missing metric tile')
    // Match the actual rectangle in the file, even when both fills are identical.
    const expected = [tile.box.x, tile.box.y, tile.box.w, tile.box.h].map(v => v * 914400)
    const rect = shapes.find(part => {
      if (!part.includes('prst="rect"') || part.includes('<a:t>')) return false
      const coords = part.match(/<a:off x="(\d+)" y="(\d+)"\s*\/><a:ext cx="(\d+)" cy="(\d+)"/)
      return coords && expected.every((v, i) => Math.abs(Number(coords[i + 1]) - v) <= 1)
    })
    const run = shapes.find(part => part.includes(`<a:t>${value}</a:t>`))
    const ink = run?.match(/<a:rPr\b[^>]*>.*?<a:srgbClr val="([0-9A-F]{6})"/)?.[1]
    const fill = rect?.match(/<a:solidFill><a:srgbClr val="([0-9A-F]{6})"/)?.[1]
    if (!ink || !fill) throw new Error('Missing exported metric colors for ' + value)
    return { value, scene: [style.color, tile.fill], pptx: ['#' + ink, '#' + fill] }
  })
  return { primary, measurements, warnings: auditPresentation(deck.slides, theme)[1].warnings }
}
