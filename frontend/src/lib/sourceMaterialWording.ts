const INTERNAL_WORDING_PATTERNS: ReadonlyArray<readonly [RegExp, string]> = [
  [/\bactive\s+knowledge[-\s]+packs?\b/gi, 'current source material'],
  [/\bknowledge[-\s]+packs?\b/gi, 'source material'],
  [/\btopic[-\s]+context\b/gi, 'source material'],
  [/\bfrozen[-\s]+(?:session[-\s]+)?prefix\b/gi, 'established lesson material'],
  [/\bactive[-\s]+packs?\b/gi, 'current source material'],
  [/\bpacks?\b/gi, 'source material'],
]

function preserveLeadingCase(match: string, replacement: string): string {
  if (/^[A-Z]/.test(match) && /^[a-z]/.test(replacement)) {
    return replacement.slice(0, 1).toUpperCase() + replacement.slice(1)
  }
  return replacement
}

/** Replace internal pack/context names with plain source-material wording. */
export function neutralizeSourceMaterialWording(text: string): string {
  let neutral = String(text ?? '')
  for (const [pattern, replacement] of INTERNAL_WORDING_PATTERNS) {
    neutral = neutral.replace(pattern, (match) => preserveLeadingCase(match, replacement))
  }
  return neutral
}
