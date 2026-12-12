import React from 'react'

// Tiny line-based regex tokenizer: keywords, strings, comments, numbers, decorators.
// Good enough for demo-quality highlighting of Python / JS / TS / Java-ish code.

const KW = {
  python: 'and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield None True False match case self',
  js: 'abstract any as async await boolean break case catch class const constructor continue debugger declare default delete do else enum export extends false finally for from function get if implements import in instanceof interface let new null number of private protected public readonly return set static string super switch this throw true try type typeof undefined var void while with yield',
  java: 'abstract boolean break byte case catch char class const continue default do double else enum extends final finally float for if implements import instanceof int interface long new null package private protected public return short static super switch this throw throws try void while true false',
  cobol: 'IDENTIFICATION DIVISION PROGRAM-ID PROCEDURE DATA WORKING-STORAGE SECTION PIC MOVE TO PERFORM UNTIL DISPLAY COMPUTE IF ELSE END-IF STOP RUN ADD SUBTRACT MULTIPLY DIVIDE GIVING VALUE',
}
const BUILTINS = 'print len range int str float dict list set tuple open isinstance Decimal dataclass Optional console Math JSON Object Array Promise Number String Date Map Set require module exports'

const kwSets = {}
function kwSet(lang) {
  if (!kwSets[lang]) kwSets[lang] = new Set((KW[lang] || KW.js).split(' '))
  return kwSets[lang]
}
const builtinSet = new Set(BUILTINS.split(' '))

export function langFromPath(path = '') {
  const p = path.toLowerCase()
  if (p.endsWith('.py')) return 'python'
  if (p.endsWith('.java')) return 'java'
  if (p.endsWith('.cbl') || p.endsWith('.cob')) return 'cobol'
  return 'js'
}

const PY_RE = /(#.*$)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(@[\w.]+)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_]\w*)/g
const JS_RE = /(\/\/.*$|\/\*.*?\*\/)|(`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(@[\w.]+)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_$][\w$]*)/g
const COBOL_RE = /(^\s*\*.*$)|("(?:[^"])*"|'(?:[^'])*')|(@@@)|(\b\d+(?:\.\d+)?\b)|([A-Za-z][\w-]*)/g

export function highlightLine(line, lang = 'js') {
  if (!line) return '\u00a0'
  const re = new RegExp((lang === 'python' ? PY_RE : lang === 'cobol' ? COBOL_RE : JS_RE).source, 'gm')
  const kws = kwSet(lang)
  const out = []
  let last = 0
  let m
  let i = 0
  while ((m = re.exec(line)) !== null) {
    if (m.index > last) out.push(line.slice(last, m.index))
    const [tok, com, str, dec, num, ident] = m
    let cls = null
    if (com) cls = 'tok-com'
    else if (str) cls = 'tok-str'
    else if (dec) cls = 'tok-dec'
    else if (num) cls = 'tok-num'
    else if (ident) {
      if (kws.has(lang === 'cobol' ? ident.toUpperCase() : ident)) cls = 'tok-kw'
      else if (builtinSet.has(ident)) cls = 'tok-builtin'
    }
    out.push(cls ? <span key={i++} className={cls}>{tok}</span> : tok)
    last = m.index + tok.length
    if (tok.length === 0) re.lastIndex++
  }
  if (last < line.length) out.push(line.slice(last))
  return out
}
