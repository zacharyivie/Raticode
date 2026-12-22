import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createMarkdownRenderer } from 'vitepress'

test('RT Computer Use links to headings that VitePress renders on the page', async () => {
  const site = new URL('../', import.meta.url)
  const source = readFileSync(new URL('docs/rem/computer-use.md', site), 'utf8')
  const renderer = await createMarkdownRenderer(fileURLToPath(site))
  const html = renderer.render(source)
  const ids = new Set([...html.matchAll(/\sid="([^"]+)"/g)].map((match) => match[1]))
  for (const [, target] of source.matchAll(/\]\(#([^)]+)\)/g)) {
    assert.ok(ids.has(target), `Missing heading for #${target}`)
  }
})

test('the phone privacy policy explains live audio and how to stop it', () => {
  const policy = readFileSync(new URL('../docs/privacy.md', import.meta.url), 'utf8')
  const mobile = policy.split('## Raticode Mobile')[1]
  assert.doesNotMatch(mobile, /only after you tap send/i)
  assert.match(mobile, /RT Computer Use.*audio.*paired computer/i)
  assert.match(mobile, /wake word.*Stop/i)
})
