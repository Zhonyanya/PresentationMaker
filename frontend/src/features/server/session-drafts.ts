import type { CurrentPresentation } from '@/api/server-api'
import type { SourceAttachment } from '@/domain/source-document'
import type { SourceDraft } from '@/store/flow-store'

type Snapshot = { fields: SourceDraft; attachment: SourceAttachment | null }

/** Inactive forms live only in this workspace. The null key is an unsent new presentation. */
export class SessionDrafts {
  private readonly parked = new Map<string | null, Snapshot>()
  private owner: string | null = null

  get hasUnsent() { return this.parked.has(null) }

  // A newly accepted job has an ID before its first document can be read.
  bind(id: string) {
    this.owner = id
    this.parked.delete(id)
  }

  switchTo(next: CurrentPresentation | null, active: Snapshot): Snapshot | null {
    const id = next?.presentation_id ?? null
    if (next && id === this.owner) return null
    const { fields, attachment } = active
    if (this.owner || (next && (fields.text || fields.title || fields.brandbook || attachment || fields.themeId))) {
      this.parked.set(this.owner, active)
    }
    const saved = this.parked.get(id)
    this.parked.delete(id)
    this.owner = id
    return saved ?? {
      fields: {
        text: '', title: '', slideCount: next?.requested_slide_count ?? fields.slideCount,
        brandbook: next?.document?.brandbook, themeId: next?.document?.themeId,
      },
      attachment: null,
    }
  }

  forget(id: string) {
    this.parked.delete(id)
  }

  clear() {
    this.parked.clear()
    this.owner = null
  }
}
