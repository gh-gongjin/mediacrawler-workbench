import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

const GUARDED_FILES = [
  'src/components/library/SemanticAndMcpDialogs.tsx',
  'src/components/library/VideoLocalizeDialog.tsx',
  'src/components/settings/EngineConsoleSection.tsx',
  'src/components/layout/CommandPalette.tsx',
]

describe('WebUI design system guard', () => {
  for (const relPath of GUARDED_FILES) {
    it(`${relPath} follows token, select, and dialog overflow rules`, () => {
      const fullPath = path.resolve(process.cwd(), relPath)
      const content = fs.readFileSync(fullPath, 'utf-8')
      expect(content).not.toMatch(/<select\b/)
      expect(content).not.toContain('bg-accent text-white')
      expect(content).not.toMatch(/\bbg-panel\b/)
      expect(content).not.toMatch(/(?<!app-)\bbg-surface\b/)
      if (content.includes('<DialogContent')) {
        expect(content).toMatch(/max-h-\[/)
      }
    })
  }
})
