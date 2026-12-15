// The pieces of the Docs editor TipTap does not ship: page breaks, paragraph
// indent and line spacing, comments, find & replace, and picture width.
// Each one maps 1:1 onto something backend/app/docfile.py reads and writes, so
// what is typed here is what Word opens.
import { Extension, Mark, Node, mergeAttributes } from '@tiptap/core'
import Image from '@tiptap/extension-image'
import { Plugin, PluginKey, TextSelection } from '@tiptap/pm/state'
import type { EditorState, Transaction } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import type { Node as PMNode } from '@tiptap/pm/model'

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    pageBreak: { setPageBreak: () => ReturnType }
    blockFormat: {
      indent: () => ReturnType
      outdent: () => ReturnType
      setLineHeight: (v: string | null) => ReturnType
    }
    comment: {
      setComment: (id: string) => ReturnType
      unsetCommentById: (id: string) => ReturnType
    }
    search: {
      setSearch: (term: string, caseSensitive?: boolean) => ReturnType
      gotoMatch: (dir: 1 | -1) => ReturnType
      replaceMatch: (text: string) => ReturnType
      replaceAll: (text: string) => ReturnType
    }
  }
}

/** A hard page break — Word's Ctrl+Enter. Drawn as a labelled divider. */
export const PageBreak = Node.create({
  name: 'pageBreak',
  group: 'block',
  atom: true,
  selectable: true,
  parseHTML() { return [{ tag: 'div[data-page-break]' }] },
  renderHTML({ HTMLAttributes }) {
    return ['div', mergeAttributes(HTMLAttributes, { 'data-page-break': '', class: 'de-pb' }), ['span', {}, 'Page break']]
  },
  addCommands() {
    return {
      setPageBreak: () => ({ chain }) =>
        chain().insertContent([{ type: 'pageBreak' }, { type: 'paragraph' }]).run(),
    }
  },
  addKeyboardShortcuts() {
    return { 'Mod-Enter': () => this.editor.commands.setPageBreak() }
  },
})

const BLOCKS = ['paragraph', 'heading']
const STEP_PX = 48   // 1.27 cm at 96 dpi — one Word tab stop

function eachBlock(state: EditorState, tr: Transaction, fn: (node: PMNode, pos: number) => void) {
  const { from, to } = state.selection
  state.doc.nodesBetween(from, to, (node, pos) => {
    if (BLOCKS.includes(node.type.name)) { fn(node, pos); return false }
    return true
  })
  return tr
}

/** Indent (in tab steps) and line spacing, as paragraph attributes. */
export const BlockFormat = Extension.create({
  name: 'blockFormat',
  addGlobalAttributes() {
    return [{
      types: BLOCKS,
      attributes: {
        indent: {
          default: 0,
          parseHTML: (el) => Number(el.getAttribute('data-indent') || 0) || 0,
          renderHTML: (a) => a.indent ? { 'data-indent': a.indent, style: `margin-left:${a.indent * STEP_PX}px` } : {},
        },
        lineHeight: {
          default: null,
          parseHTML: (el) => el.style.lineHeight || null,
          renderHTML: (a) => a.lineHeight ? { style: `line-height:${a.lineHeight}` } : {},
        },
      },
    }]
  },
  addCommands() {
    const shift = (d: number) => () => ({ state, tr, dispatch }: { state: EditorState; tr: Transaction; dispatch?: (tr: Transaction) => void }) => {
      eachBlock(state, tr, (node, pos) => {
        const v = Math.max(0, Math.min(8, (node.attrs.indent || 0) + d))
        tr.setNodeMarkup(pos, undefined, { ...node.attrs, indent: v })
      })
      if (dispatch) dispatch(tr)
      return true
    }
    return {
      indent: shift(1),
      outdent: shift(-1),
      setLineHeight: (v) => ({ state, tr, dispatch }) => {
        eachBlock(state, tr, (node, pos) => { tr.setNodeMarkup(pos, undefined, { ...node.attrs, lineHeight: v }) })
        if (dispatch) dispatch(tr)
        return true
      },
    }
  },
  addKeyboardShortcuts() {
    const inList = () => this.editor.isActive('listItem') || this.editor.isActive('taskItem')
    return {
      Tab: () => {
        if (this.editor.isActive('table')) return false
        if (inList()) return this.editor.commands.sinkListItem(this.editor.isActive('taskItem') ? 'taskItem' : 'listItem')
        return this.editor.commands.indent()
      },
      'Shift-Tab': () => {
        if (this.editor.isActive('table')) return false
        if (inList()) return this.editor.commands.liftListItem(this.editor.isActive('taskItem') ? 'taskItem' : 'listItem')
        return this.editor.commands.outdent()
      },
    }
  },
})

/** A comment anchor. The thread itself lives in the document's meta. */
export const Comment = Mark.create({
  name: 'comment',
  inclusive: false,
  addAttributes() {
    return {
      commentId: {
        default: null,
        parseHTML: (el) => el.getAttribute('data-comment-id'),
        renderHTML: (a) => ({ 'data-comment-id': a.commentId }),
      },
    }
  },
  parseHTML() { return [{ tag: 'span[data-comment-id]' }] },
  renderHTML({ HTMLAttributes }) { return ['span', mergeAttributes(HTMLAttributes, { class: 'de-cmt' }), 0] },
  addCommands() {
    return {
      setComment: (id) => ({ commands }) => commands.setMark(this.name, { commentId: id }),
      unsetCommentById: (id) => ({ state, tr, dispatch }) => {
        const type = state.schema.marks.comment
        state.doc.descendants((node, pos) => {
          if (!node.isText) return
          const m = node.marks.find((x) => x.type === type && x.attrs.commentId === id)
          if (m) tr.removeMark(pos, pos + node.nodeSize, m)
        })
        if (dispatch) dispatch(tr)
        return true
      },
    }
  },
})

/** A picture with a width, so a resized picture keeps its size in Word. */
export const SizedImage = Image.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      width: {
        default: null,
        parseHTML: (el) => Number(el.getAttribute('width')) || null,
        renderHTML: (a) => a.width ? { width: a.width } : {},
      },
    }
  },
})

// ---------------------------------------------------------------- search

export type SearchState = { term: string; caseSensitive: boolean; results: { from: number; to: number }[]; index: number }
export const searchKey = new PluginKey<SearchState>('docSearch')

function findAll(doc: PMNode, term: string, cs: boolean) {
  const out: { from: number; to: number }[] = []
  if (!term) return out
  const needle = cs ? term : term.toLowerCase()
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true
    let text = ''
    const map: number[] = []
    node.forEach((child, offset) => {
      if (child.isText) {
        for (let i = 0; i < child.text!.length; i++) map.push(pos + 1 + offset + i)
        text += child.text
      } else { text += '￼'; map.push(pos + 1 + offset) }
    })
    const hay = cs ? text : text.toLowerCase()
    let i = hay.indexOf(needle)
    while (i >= 0 && out.length < 5000) {
      out.push({ from: map[i], to: map[i + needle.length - 1] + 1 })
      i = hay.indexOf(needle, i + Math.max(1, needle.length))
    }
    return false
  })
  return out
}

export const Search = Extension.create({
  name: 'search',
  addProseMirrorPlugins() {
    return [new Plugin<SearchState>({
      key: searchKey,
      state: {
        init: () => ({ term: '', caseSensitive: false, results: [], index: 0 }),
        apply(tr, old, _o, state) {
          const meta = tr.getMeta(searchKey) as Partial<SearchState> | undefined
          if (!meta && !tr.docChanged) return old
          const next = { ...old, ...(meta || {}) }
          next.results = findAll(state.doc, next.term, next.caseSensitive)
          if (next.index >= next.results.length) next.index = Math.max(0, next.results.length - 1)
          return next
        },
      },
      props: {
        decorations(state) {
          const s = searchKey.getState(state)
          if (!s || !s.results.length) return DecorationSet.empty
          return DecorationSet.create(state.doc, s.results.map((r, i) =>
            Decoration.inline(r.from, r.to, { class: i === s.index ? 'de-find cur' : 'de-find' })))
        },
      },
    })]
  },
  addCommands() {
    const select = (tr: Transaction, r?: { from: number; to: number }) => {
      if (r) tr.setSelection(TextSelection.create(tr.doc, r.from, r.to)).scrollIntoView()
      return tr
    }
    return {
      setSearch: (term, caseSensitive = false) => ({ tr, dispatch }) => {
        if (dispatch) dispatch(tr.setMeta(searchKey, { term, caseSensitive, index: 0 }))
        return true
      },
      gotoMatch: (dir) => ({ state, tr, dispatch }) => {
        const s = searchKey.getState(state)
        if (!s || !s.results.length) return false
        const n = s.results.length
        const index = (s.index + dir + n) % n
        if (dispatch) dispatch(select(tr.setMeta(searchKey, { index }), s.results[index]))
        return true
      },
      replaceMatch: (text) => ({ state, tr, dispatch }) => {
        const s = searchKey.getState(state)
        const r = s?.results[s.index]
        if (!r) return false
        if (dispatch) dispatch(tr.insertText(text, r.from, r.to))
        return true
      },
      replaceAll: (text) => ({ state, tr, dispatch }) => {
        const s = searchKey.getState(state)
        if (!s || !s.results.length) return false
        // Back to front, so earlier positions stay valid.
        for (const r of [...s.results].reverse()) tr.insertText(text, r.from, r.to)
        if (dispatch) dispatch(tr)
        return true
      },
    }
  },
})

/** A picture file as a data URL, scaled to at most `max` pixels wide. Photos
 *  from a phone are 4000px and 5 MB; the document only needs a page's width. */
export async function imageToDataUrl(file: File, max = 1600): Promise<string> {
  const url = URL.createObjectURL(file)
  try {
    const img = await new Promise<HTMLImageElement>((res, rej) => {
      const i = new window.Image()
      i.onload = () => res(i); i.onerror = () => rej(new Error('That picture could not be read'))
      i.src = url
    })
    const scale = Math.min(1, max / Math.max(1, img.naturalWidth))
    const w = Math.max(1, Math.round(img.naturalWidth * scale))
    const h = Math.max(1, Math.round(img.naturalHeight * scale))
    const c = document.createElement('canvas')
    c.width = w; c.height = h
    c.getContext('2d')!.drawImage(img, 0, 0, w, h)
    const png = file.type === 'image/png' || file.type === 'image/gif'
    return c.toDataURL(png ? 'image/png' : 'image/jpeg', 0.86)
  } finally { URL.revokeObjectURL(url) }
}
