/** Compare a synthetic metric card in the scene and in its exported slide XML. */
import JSZip from 'jszip'
import { presentationSchema } from '@/domain/presentation'
import { buildPptxBytes } from '@/export/pptx-export'
import { auditPresentation } from '@/layouts/layout-audit'
import { buildPresentationScenes } from '@/layouts/registry'
import type { SceneText } from '@/layouts/scene'
import { resolvePresentationTheme } from '@/theme/theme-presets'

async function inspectCard(primary: string) {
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
  const label = scene.elements.find((el): el is SceneText =>
    el.type === 'text' && el.field === 'metricLabel')
  if (!label) throw new Error('Missing metric label')
  const box = label.box
  const tile = scene.elements.find(el => el.type === 'rect'
    && el.box.x <= box.x && el.box.y <= box.y
    && el.box.x + el.box.w >= box.x + box.w && el.box.y + el.box.h >= box.y + box.h)
  if (tile?.type !== 'rect') throw new Error('Missing metric tile')

  const archive = await JSZip.loadAsync(await buildPptxBytes(deck))
  const xml = await archive.file('ppt/slides/slide2.xml')?.async('string')
  if (!xml) throw new Error('Missing slide')
  const shapes = xml.split('<p:sp>').slice(1).map(part => part.split('</p:sp>')[0])
  const textColor = (value: string) => {
    const shape = shapes.find(part => part.includes(`<a:t>${value}</a:t>`))
    const color = shape?.match(/<a:srgbClr val="(.*?)"/)?.[1]
    if (!color) throw new Error('Missing text color')
    return color
  }
  return {
    primary, background: tile.fill, label: label.style.color,
    warnings: auditPresentation(deck.slides, theme)[1].warnings.length,
    exportedLabel: textColor('ExampleA'), exportedValue: textColor('314'),
    exportedTileColorPresent: shapes.some(part => !part.includes('<a:t>')
      && part.includes(`<a:srgbClr val="${tile.fill.replace('#', '')}"`)),
  }
}

console.log(JSON.stringify([await inspectCard('#123456'), await inspectCard('#F2F4F7')]))
