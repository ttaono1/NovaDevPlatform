declare module 'turndown' {
  interface Options {
    headingStyle?: 'setext' | 'atx'
    hr?: string
    bulletListMarker?: '-' | '+' | '*'
    codeBlockStyle?: 'indented' | 'fenced'
    fence?: '```' | '~~~'
    emDelimiter?: '_' | '*'
    strongDelimiter?: '**' | '__'
    linkStyle?: 'inlined' | 'referenced'
  }
  export default class TurndownService {
    constructor(options?: Options)
    turndown(input: string | HTMLElement): string
  }
}
