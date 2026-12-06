'use strict';

// The editor of the program column in the web version of pytunium: the counterpart of editor.py.  It shows
// the program with line numbers and breakpoints in a gutter, syntax highlighting, completion, a bar for
// finding text and going to a line, and the keys of editor.py.  The parts of the editor that do not need a
// window are the functions of editing.py, which the editor calls through the bridge (bridge.py).
//
// The text is a textarea, whose own text is transparent: a layer behind it (the backdrop) shows the text with
// its colors and the backgrounds of the lines.  The textarea keeps the cursor, the selection and the undo
// history of the browser; the changes that the editor makes itself are inserted with execCommand, so that
// they can be undone.  Breakpoints move with their lines when lines are inserted or deleted above them, as
// the marks of editor.py do.

const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform) || /mac/i.test(navigator.userAgentData?.platform ?? '');

function escapeHtml(text) {
  return text.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
}

// Python counts the characters of a string in code points, JavaScript in UTF-16 units.
function hasSurrogates(text) {
  return /[\uD800-\uDFFF]/.test(text);
}

function pointsToUnits(text, points) {
  if (!hasSurrogates(text)) {
    return points;
  }
  let units = 0;
  for (let i = 0; i < points && units < text.length; i++) {
    units += text.codePointAt(units) > 0xffff ? 2 : 1;
  }
  return units;
}

function unitsToPoints(text, units) {
  return hasSurrogates(text) ? Array.from(text.slice(0, units)).length : units;
}

// the modifiers of a key event as a string, e.g. "SM" for Shift+Command
function modifiers(e) {
  return (e.shiftKey ? 'S' : '') + (e.ctrlKey ? 'C' : '') + (e.altKey ? 'A' : '') + (e.metaKey ? 'M' : '');
}

const MOD = IS_MAC ? 'M' : 'C';                     // Command on macOS, Ctrl elsewhere
const SYNTAX_TAGS = ['directive', 'comment', 'string', 'insn', 'labeltxt'];   // increasing priority
const INSET = 8;                                    // border (2) and padding (6) of the text

class Popup {
  // The list of the completions below the cursor.  The focus stays in the text: the editor passes ↑, ↓,
  // Return, Tab and Esc to the list while it is shown, and the list follows the text typed after the start
  // of the completion.
  static MAX_ROWS = 10;

  constructor(editor) {
    this.ed = editor;
    this.el = document.createElement('div');
    this.el.className = 'popup';
    this.el.hidden = true;
    document.body.append(this.el);
    this.el.addEventListener('mousedown', (e) => {
      e.preventDefault();               // the focus stays in the text
      const row = e.target.closest('.row');
      if (row) {
        this.select(Number(row.dataset.index));
        this.accept();
      }
    });
    this.visible = false;
    this.candidates = [];
    this.shown = [];
    this.index = 0;
    this.start = 0;                     // the offset where the completed text begins
  }

  open(start, candidates) {
    this.start = start;
    this.candidates = candidates;
    this.visible = true;
    this.fill(candidates);
    this.reposition();
  }

  fill(shown) {
    this.shown = shown;
    const lw = Math.max(...shown.map((c) => c.label.length));
    let dw = Math.max(...shown.map((c) => c.detail.length));
    if (dw > 24) {
      dw = 0;                           // too long for a column of its own
    }
    const rows = shown.map((c) => {
      let row = c.label.padEnd(lw);
      if (c.detail || dw) {
        row += '  ' + c.detail.padEnd(dw);
      }
      if (c.hint) {
        row += '  ' + c.hint;
      }
      return row.trimEnd();
    });
    this.el.innerHTML = rows.map((row, i) =>
      `<div class="row${shown[i].simulated ? '' : ' dim'}" data-index="${i}">${escapeHtml(row)}</div>`).join('');
    const ed = this.ed;
    this.el.style.font = ed.codeFont();
    this.el.style.lineHeight = `${ed.lh}px`;
    this.el.style.height = `${Math.min(Popup.MAX_ROWS, rows.length) * ed.lh + 2}px`;
    const scrollbar = rows.length > Popup.MAX_ROWS ? 16 : 0;
    this.el.style.width = `${Math.min(Math.max(...rows.map((r) => r.length)) + 1, 90) * ed.cw + 10 + scrollbar}px`;
    this.el.hidden = false;
    this.select(0);
  }

  select(i) {
    this.index = Math.max(0, Math.min(i, this.shown.length - 1));
    for (const row of this.el.children) {
      row.classList.toggle('selected', Number(row.dataset.index) === this.index);
    }
    const row = this.el.children[this.index];
    const top = row.offsetTop;
    if (top < this.el.scrollTop) {
      this.el.scrollTop = top;
    } else if (top + row.offsetHeight > this.el.scrollTop + this.el.clientHeight) {
      this.el.scrollTop = top + row.offsetHeight - this.el.clientHeight;
    }
  }

  move(delta) {
    this.select(this.index + delta);
  }

  // Puts the list below the beginning of the completed word (above it if there is no room below).
  reposition() {
    if (!this.visible) {
      return;
    }
    const box = this.ed.offsetBox(this.start);
    if (box === null) {
      this.close();
      return;
    }
    const width = this.el.offsetWidth;
    const height = this.el.offsetHeight;
    const x = Math.max(0, Math.min(box.x - 4, window.innerWidth - width - 4));
    let y = box.y + box.h + 2;
    if (y + height > window.innerHeight && box.y - height - 2 >= 0) {
      y = box.y - height - 2;
    }
    this.el.style.left = `${x}px`;
    this.el.style.top = `${y}px`;
  }

  // Shows only the completions that fit the text typed meanwhile.
  refilter() {
    if (!this.visible) {
      return;
    }
    const ed = this.ed;
    const caret = ed.ta.selectionEnd;
    const text = ed.ta.value;
    if (caret < this.start || text.slice(this.start, caret).includes('\n')) {
      this.close();
      return;
    }
    const typed = text.slice(this.start, caret);
    const shown = this.candidates.filter((c) => c.insert.startsWith(typed));
    if (shown.length === 0) {
      this.close();
    } else if (shown.length !== this.shown.length || shown.some((c, i) => c !== this.shown[i])) {
      this.fill(shown);
      this.reposition();
    }
  }

  accept() {
    if (!this.visible) {
      return;
    }
    const c = this.shown[this.index];
    const ed = this.ed;
    const caret = ed.ta.selectionEnd;
    const typed = ed.ta.value.slice(this.start, caret);
    this.close();
    if (c.insert.startsWith(typed)) {
      ed.edit(caret, caret, c.insert.slice(typed.length));
      ed.see(ed.ta.selectionEnd);
    }
    ed.showHint(c);
  }

  close() {
    if (this.visible) {
      this.visible = false;
      this.el.hidden = true;
    }
  }
}

class Editor {
  // parent: the element that receives the editor.  py: the module bridge.py.  The callbacks: onChange after
  // every change of the text, onEscape when Esc gives the keys back to the simulation, onFocus(focused) when
  // the text gets or loses the focus, onMessage(text) for a message (e.g. what a completed instruction does).
  constructor(parent, { py, indentWidth, onChange, onEscape, onFocus, onMessage }) {
    this.py = py;
    this.indentWidth = indentWidth;
    this.onChange = onChange;
    this.onEscape = onEscape;
    this.onFocus = onFocus;
    this.onMessage = onMessage;
    this.bpLines = new Set();           // the lines with a breakpoint
    this.errLines = new Set();
    this.current = null;                // the line of the next instruction
    this.previous = null;               // the line of the instruction executed before
    this.found = [];                    // the beginnings of the occurrences found
    this.foundLength = 0;
    this.findMode = null;               // "find" or "line" while the bar is shown
    this.findOrigin = 0;
    this.syntaxCache = new Map();
    this.renderJob = null;
    this.fontSize = 14;
    this.build(parent);
    this.popup = new Popup(this);
    this.setText('');
  }

  build(parent) {
    parent.innerHTML = `
      <div class="ed-main">
        <div class="gutter"><div class="gutter-inner"></div></div>
        <div class="code">
          <div class="backdrop"><div class="backdrop-inner"></div></div>
          <textarea class="text" spellcheck="false" wrap="off" autocomplete="off" autocorrect="off"
                    autocapitalize="off" aria-label="Program"></textarea>
        </div>
      </div>
      <div class="findbar" hidden>
        <span class="find-label">Find</span>
        <input class="find-entry" type="text" spellcheck="false" autocomplete="off">
        <span class="find-info"></span>
        <button class="find-prev" tabindex="-1" title="previous">↑</button>
        <button class="find-next" tabindex="-1" title="next">↓</button>
        <button class="find-close" tabindex="-1" title="close">✕</button>
      </div>`;
    const $ = (selector) => parent.querySelector(selector);
    this.root = parent;
    this.gutter = $('.gutter');
    this.gutterInner = $('.gutter-inner');
    this.code = $('.code');
    this.backdrop = $('.backdrop-inner');
    this.ta = $('.text');
    this.findbar = $('.findbar');
    this.findLabel = $('.find-label');
    this.findEntry = $('.find-entry');
    this.findInfo = $('.find-info');
    this.bPrev = $('.find-prev');
    this.bNext = $('.find-next');
    for (const b of [this.bPrev, this.bNext, $('.find-close')]) {
      b.addEventListener('mousedown', (e) => e.preventDefault());
    }
    this.bPrev.addEventListener('click', () => this.findNext(-1));
    this.bNext.addEventListener('click', () => this.findNext(1));
    $('.find-close').addEventListener('click', () => this.closeFind());

    const ta = this.ta;
    ta.addEventListener('input', () => this.changed());
    ta.addEventListener('scroll', () => {
      this.syncScroll();
      this.popup.reposition();
    });
    ta.addEventListener('focus', () => {
      this.scheduleRender();
      this.onFocus(true);
    });
    ta.addEventListener('blur', () => {
      this.popup.close();
      this.scheduleRender();
      this.onFocus(false);
    });
    ta.addEventListener('mousedown', () => this.popup.close());
    ta.addEventListener('keydown', (e) => {
      if (this.key(e)) {
        e.preventDefault();
        e.stopPropagation();
      }
    });
    ta.addEventListener('keyup', () => this.popup.refilter());
    this.gutter.addEventListener('mousedown', (e) => {
      e.preventDefault();
      this.gutterClick(e);
    });
    this.gutter.addEventListener('wheel', (e) => {
      e.preventDefault();
      ta.scrollTop += e.deltaMode === 1 ? e.deltaY * this.lh : e.deltaY;
    }, { passive: false });
    new ResizeObserver(() => this.scheduleRender()).observe(this.code);

    const entry = this.findEntry;
    entry.addEventListener('input', () => this.findChanged());
    entry.addEventListener('keydown', (e) => {
      const m = modifiers(e);
      const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      let handled = true;
      if (k === 'Enter' && (m === '' || m === 'S')) {
        this.findReturn(m === 'S' ? -1 : 1);
      } else if (k === 'Escape') {
        this.closeFind();
      } else if (k === 'g' && (m === MOD || m === 'S' + MOD)) {
        this.findNext(m === MOD ? 1 : -1);
      } else if (k === 'f' && m === MOD) {
        this.openFind();
      } else if (k === 'l' && m === MOD) {
        this.openGoto();
      } else {
        handled = false;
      }
      if (handled) {
        e.preventDefault();
        e.stopPropagation();
      }
    });
  }

  // -- fonts ----------------------------------------------------------------------------------------------

  codeFont(bold = false) {
    return `${bold ? 'bold ' : ''}${this.fontSize}px ${getComputedStyle(document.documentElement)
      .getPropertyValue('--code-family')}`;
  }

  // Sets the size of the font; the width of a character and the height of a line follow from it.
  setFont(size, lineHeight) {
    this.fontSize = size;
    this.lh = lineHeight;
    const canvas = document.createElement('canvas').getContext('2d');
    canvas.font = this.codeFont();
    this.cw = canvas.measureText('0').width;
    this.bulletWidth = canvas.measureText('●').width;
    this.root.style.setProperty('--lh', `${lineHeight}px`);
    this.popup.close();
    this.scheduleRender();
  }

  // -- the text -------------------------------------------------------------------------------------------

  getText() {
    return this.ta.value;
  }

  lineCount() {
    return this.lines.length;
  }

  lineText(line) {
    return this.lines[line - 1] ?? '';
  }

  // The offset of column col (in UTF-16 units) of line (counted from 1).
  offset(line, col = 0) {
    let offset = 0;
    for (let i = 0; i < line - 1 && i < this.lines.length; i++) {
      offset += this.lines[i].length + 1;
    }
    return offset + col;
  }

  lineEnd(line) {
    return this.offset(line, this.lineText(line).length);
  }

  // The line (counted from 1) and the column of an offset.
  position(offset) {
    const before = this.ta.value.slice(0, offset);
    const start = before.lastIndexOf('\n') + 1;
    let line = 1;
    for (let i = before.indexOf('\n'); i >= 0; i = before.indexOf('\n', i + 1)) {
      line++;
    }
    return { line, col: offset - start };
  }

  // Shows a new text: forgets the undo history and the breakpoints.
  setText(text) {
    this.popup.close();
    this.ta.value = text;
    this.text = text;
    this.lines = text.split('\n');
    this.ta.setSelectionRange(0, 0);
    this.ta.scrollTop = 0;
    this.ta.scrollLeft = 0;
    this.setBreakpoints([]);
    this.scheduleRender();
  }

  // Shows a new version of the text (e.g. changed by another editor) and keeps the position of the cursor,
  // the visible part and the breakpoints.
  replaceText(text) {
    const caret = this.ta.selectionEnd;
    const top = this.ta.scrollTop;
    const bps = [...this.bpLines];
    this.setText(text);
    this.ta.setSelectionRange(Math.min(caret, text.length), Math.min(caret, text.length));
    this.ta.scrollTop = top;
    this.setBreakpoints(bps.filter((b) => b <= this.lineCount()));
  }

  focusText() {
    this.ta.focus({ preventScroll: true });
  }

  hasFocus() {
    return document.activeElement === this.ta;
  }

  // Puts the cursor at the beginning of the text of the line.
  gotoLine(line, focus = true) {
    line = Math.max(1, Math.min(line, this.lineCount()));
    const text = this.lineText(line);
    const offset = this.offset(line, text.length - text.replace(/^[ \t]+/, '').length);
    this.ta.setSelectionRange(offset, offset);
    if (focus) {
      this.focusText();
    }
    this.see(offset);
    this.scheduleRender();
  }

  // Puts the cursor at the end of the line.
  gotoLineEnd(line) {
    const offset = this.lineEnd(line);
    this.ta.setSelectionRange(offset, offset);
    this.see(offset);
  }

  changed() {
    const text = this.ta.value;
    if (text === this.text) {
      return;
    }
    const old = this.text;
    this.text = text;
    this.lines = text.split('\n');
    this.moveBreakpoints(old, text);
    if (this.popup.visible) {
      let first = 0;
      while (first < old.length && old[first] === text[first]) {
        first++;
      }
      if (first < this.popup.start) {
        this.popup.close();
      } else {
        this.popup.refilter();
      }
    }
    this.scheduleRender();
    this.onChange();
  }

  // Replaces the text between start and end, so that Undo can undo it, and selects the range from selStart
  // to selEnd afterwards (if given).
  edit(start, end, text, selStart = null, selEnd = null, direction = 'forward') {
    const ta = this.ta;
    if (document.activeElement !== ta) {
      this.focusText();
    }
    ta.setSelectionRange(start, end);
    let done;
    if (text === '') {
      done = start === end || document.execCommand('delete');
    } else {
      done = document.execCommand('insertText', false, text);
    }
    if (!done) {
      ta.setRangeText(text, start, end, 'end');
      this.changed();
    }
    if (selStart !== null) {
      ta.setSelectionRange(selStart, selEnd ?? selStart, direction);
    }
  }

  markErrorLines(lines) {
    this.errLines = new Set(lines);
    this.scheduleRender();
  }

  // Marks the line of the next instruction (or of the one being executed) and the line of the instruction
  // executed before (null: none).
  setLineMarks(current, previous) {
    this.current = current;
    this.previous = previous;
    this.scheduleRender();
  }

  // Scrolls the program so that the line is visible with a few lines of context around it.
  showLine(line) {
    const ta = this.ta;
    const visible = (ta.clientHeight - 12) / this.lh;
    const top = ta.scrollTop / this.lh;
    const bottom = top + visible;
    if (line - 1 < top + 2 || line > bottom - 3) {
      ta.scrollTop = Math.max(0, line - 1 - visible / 3) * this.lh;
    }
  }

  // Scrolls the text so that the offset is visible.
  see(offset) {
    const ta = this.ta;
    const { line, col } = this.position(offset);
    const top = (line - 1) * this.lh;
    const height = ta.clientHeight - 12;
    if (top < ta.scrollTop) {
      ta.scrollTop = top;
    } else if (top + this.lh > ta.scrollTop + height) {
      ta.scrollTop = top + this.lh - height;
    }
    const x = this.visualColumn(this.lineText(line).slice(0, col)) * this.cw;
    const width = ta.clientWidth - 12;
    if (x < ta.scrollLeft) {
      ta.scrollLeft = Math.max(0, x - 4 * this.cw);
    } else if (x + this.cw > ta.scrollLeft + width) {
      ta.scrollLeft = x + 4 * this.cw - width;
    }
  }

  visualColumn(text) {
    let column = 0;
    for (const c of text) {
      column = c === '\t' ? column + 8 - column % 8 : column + 1;
    }
    return column;
  }

  // The box of the character at the offset in the coordinates of the window (null if it is not visible).
  offsetBox(offset) {
    const { line, col } = this.position(offset);
    const rect = this.code.getBoundingClientRect();
    const x = rect.left + INSET + this.visualColumn(this.lineText(line).slice(0, col)) * this.cw - this.ta.scrollLeft;
    const y = rect.top + INSET + (line - 1) * this.lh - this.ta.scrollTop;
    if (y + this.lh < rect.top || y > rect.bottom || x < rect.left - 1 || x > rect.right) {
      return null;
    }
    return { x, y, h: this.lh };
  }

  // -- breakpoints ----------------------------------------------------------------------------------------

  toggleBreakpoint(line) {
    if (this.bpLines.has(line)) {
      this.setBreakpoints([...this.bpLines].filter((b) => b !== line));
    } else if (this.py.is_instruction_line(this.lineText(line))) {
      this.setBreakpoints([...this.bpLines, line]);
    } else {
      this.onMessage('Breakpoints can only be set on lines with an instruction.');
    }
  }

  setBreakpoints(lines) {
    this.bpLines = new Set(lines);
    this.scheduleRender();
  }

  // Removes the breakpoints that are not on one of the valid lines.
  retainBreakpoints(valid) {
    const lines = new Set(valid);
    this.setBreakpoints([...this.bpLines].filter((b) => lines.has(b)));
  }

  // Moves the breakpoints after the text has changed from old to text, as Tk moves the marks of editor.py:
  // the lines before and after the changed lines keep their breakpoints; if the number of the changed lines
  // stays the same, so do their breakpoints; otherwise, a breakpoint at the beginning of a changed line moves
  // as a mark of gravity right moves when the changed characters are replaced.
  moveBreakpoints(old, text) {
    if (this.bpLines.size === 0) {
      return;
    }
    const a = old.split('\n');
    const b = text.split('\n');
    const n = Math.min(a.length, b.length);
    let p = 0;
    while (p < n && a[p] === b[p]) {
      p++;
    }
    let s = 0;
    while (s < n - p && a[a.length - 1 - s] === b[b.length - 1 - s]) {
      s++;
    }
    const aEnd = a.length - s;
    const bEnd = b.length - s;
    const result = new Set();
    for (const line of this.bpLines) {
      const i = line - 1;
      if (i < p) {
        result.add(line);
      } else if (i >= aEnd) {
        result.add(line + b.length - a.length);
      } else if (aEnd === bEnd) {
        result.add(line);
      } else {
        const am = a.slice(p, aEnd).join('\n');
        const bm = b.slice(p, bEnd).join('\n');
        const m = Math.min(am.length, bm.length);
        let start = 0;
        while (start < m && am[start] === bm[start]) {
          start++;
        }
        let r = 0;
        while (r < m - start && am[am.length - 1 - r] === bm[bm.length - 1 - r]) {
          r++;
        }
        const oldEnd = am.length - r;
        const newEnd = bm.length - r;
        let offset = a.slice(p, i).reduce((sum, l) => sum + l.length + 1, 0);
        if (offset > oldEnd) {
          offset += newEnd - oldEnd;
        } else if (offset >= start) {
          offset = newEnd;
        }
        result.add(p + 1 + (bm.slice(0, offset).match(/\n/g) ?? []).length);
      }
    }
    this.bpLines = new Set([...result].filter((l) => l >= 1 && l <= b.length));
  }

  gutterClick(e) {
    const rect = this.gutter.getBoundingClientRect();
    const y = e.clientY - rect.top - INSET + this.ta.scrollTop;
    const line = Math.floor(y / this.lh) + 1;
    if (y >= 0 && line <= this.lineCount()) {
      this.toggleBreakpoint(line);
    }
  }

  // -- drawing --------------------------------------------------------------------------------------------

  scheduleRender() {
    if (this.renderJob === null) {
      this.renderJob = requestAnimationFrame(() => this.render());
    }
  }

  // The spans [start, end, tag] of the syntax highlighting of the lines (editing.highlight_spans).
  syntax(lines) {
    const missing = [...new Set(lines.filter((line) => !this.syntaxCache.has(line)))];
    if (missing.length) {
      if (this.syntaxCache.size > 20000) {
        this.syntaxCache.clear();
      }
      const spans = JSON.parse(this.py.highlight(JSON.stringify(missing)));
      missing.forEach((line, i) => {
        this.syntaxCache.set(line, spans[i].map(([s, e, tag]) =>
          [pointsToUnits(line, s), pointsToUnits(line, e), tag]));
      });
    }
    return lines.map((line) => this.syntaxCache.get(line));
  }

  render() {
    this.renderJob = null;
    const lines = this.lines;
    const spans = this.syntax(lines);
    const ta = this.ta;
    // the occurrences found and the selection (shown here while the text does not have the focus)
    const backgrounds = lines.map(() => []);
    let offset = 0;
    const ranges = this.found.map((start) => [start, start + this.foundLength, 'found']);
    if (!this.hasFocus() && ta.selectionStart !== ta.selectionEnd) {
      ranges.push([ta.selectionStart, ta.selectionEnd, 'isel']);
    }
    const starts = lines.map((line) => {
      const start = offset;
      offset += line.length + 1;
      return start;
    });
    for (const [start, end, cls] of ranges) {
      // the first line that ends after start
      let lo = 0;
      let hi = lines.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (starts[mid] + lines[mid].length < start) {
          lo = mid + 1;
        } else {
          hi = mid;
        }
      }
      for (let i = lo; i < lines.length && starts[i] < end; i++) {
        const s = Math.max(start, starts[i]) - starts[i];
        const e = Math.min(end, starts[i] + lines[i].length + 1) - starts[i];
        if (s < e) {
          backgrounds[i].push([s, Math.min(e, lines[i].length), cls, e > lines[i].length]);
        }
      }
    }
    const html = lines.map((line, i) => {
      const number = i + 1;
      const cls = number === this.current ? 'current' : number === this.previous ? 'previous'
        : this.errLines.has(number) ? 'errline' : '';
      const cuts = new Set([0, line.length]);
      for (const [s, e] of spans[i]) {
        cuts.add(s);
        cuts.add(e);
      }
      for (const [s, e] of backgrounds[i]) {
        cuts.add(s);
        cuts.add(e);
      }
      const points = [...cuts].sort((x, y) => x - y);
      let inner = '';
      for (let k = 0; k + 1 < points.length; k++) {
        const s = points[k];
        const e = points[k + 1];
        let tag = null;
        let priority = -1;
        for (const [ss, se, t] of spans[i]) {
          if (ss <= s && e <= se && SYNTAX_TAGS.indexOf(t) > priority) {
            tag = t;
            priority = SYNTAX_TAGS.indexOf(t);
          }
        }
        const classes = [];
        if (tag) {
          classes.push(`s-${tag}`);
        }
        for (const [bs, be, bc] of backgrounds[i]) {
          if (bs <= s && e <= be && !classes.includes(bc)) {
            classes.push(bc);
          }
        }
        const piece = escapeHtml(line.slice(s, e));
        inner += classes.length ? `<span class="${classes.join(' ')}">${piece}</span>` : piece;
      }
      // a selection that contains the end of the line
      if (backgrounds[i].some(([, , bc, eol]) => bc === 'isel' && eol)) {
        inner += '<span class="isel"> </span>';
      }
      return `<div class="ln${cls ? ' ' + cls : ''}">${inner}</div>`;
    }).join('');
    this.backdrop.innerHTML = html;
    this.syncScroll();
  }

  syncScroll() {
    const ta = this.ta;
    this.backdrop.style.width = `${Math.max(ta.scrollWidth, ta.clientWidth)}px`;
    this.backdrop.style.transform = `translate(${-ta.scrollLeft}px, ${-ta.scrollTop}px)`;
    this.renderGutter();
  }

  renderGutter() {
    const ta = this.ta;
    const last = this.lineCount();
    const digits = Math.max(3, String(last).length);
    const width = Math.ceil(this.cw * (digits + 2) + this.bulletWidth) + 6;
    this.gutter.style.width = `${width}px`;
    const first = Math.max(1, Math.floor(ta.scrollTop / this.lh));
    const end = Math.min(last, first + Math.ceil(this.gutter.clientHeight / this.lh) + 1);
    let html = '';
    for (let line = first; line <= end; line++) {
      const top = INSET + (line - 1) * this.lh - ta.scrollTop;
      const cls = line === this.current ? 'current' : line === this.previous ? 'previous'
        : this.errLines.has(line) ? 'errline' : '';
      html += `<div class="gl${cls ? ' ' + cls : ''}" style="top:${top}px">`
        + (this.bpLines.has(line) ? '<span class="bp">●</span>' : '')
        + `<span class="num">${line}</span></div>`;
    }
    this.gutterInner.innerHTML = html;
  }

  // -- keys -----------------------------------------------------------------------------------------------

  // Handles a key in the text; true if the key has been handled (as "break" in Tk).
  key(e) {
    const m = modifiers(e);
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    const popup = this.popup;
    if (popup.visible && m === '') {
      const page = Popup.MAX_ROWS - 1;
      const moves = { ArrowUp: -1, ArrowDown: 1, PageUp: -page, PageDown: page };
      if (k in moves) {
        popup.move(moves[k]);
        return true;
      }
    }
    if (k === 'Tab' && !e.ctrlKey && !e.altKey && !e.metaKey) {
      if (e.shiftKey) {
        this.shiftTab();
      } else {
        this.tab();
      }
      return true;
    }
    if ((k === 'Tab' && m === 'C') || (e.code === 'Space' && (m === 'C' || (IS_MAC && m === 'A')))) {
      this.complete();
      return true;
    }
    if (k === 'Enter' && !e.ctrlKey && !e.altKey && !e.metaKey) {
      this.newline();
      return true;
    }
    if (k === 'Backspace' && m === '') {
      return this.backspace();
    }
    if (k === 'Escape') {
      return this.escape();
    }
    if (k === 'F9' && m === '') {
      this.toggleBreakpoint(this.position(this.ta.selectionEnd).line);
      return true;
    }
    const actions = {
      [`${MOD}/`]: () => this.toggleComment(),
      [`S${MOD}/`]: () => this.toggleComment(),          // German keyboards: / is Shift+7
      [`${MOD}#`]: () => this.toggleComment(),
      [`${MOD}d`]: () => this.duplicate(),
      [`S${MOD}k`]: () => this.deleteLines(),
      AArrowUp: () => this.moveLines(-1),
      AArrowDown: () => this.moveLines(1),
      [`${MOD}f`]: () => this.openFind(),
      [`${MOD}g`]: () => this.findNext(1),
      [`S${MOD}g`]: () => this.findNext(-1),
      [`${MOD}l`]: () => this.openGoto(),
    };
    if (IS_MAC) {
      Object.assign(actions, {
        MBackspace: () => this.deleteLineBefore(),
        ABackspace: () => this.deleteWordBefore(),
        ADelete: () => this.deleteWordAfter(),
      });
    } else {
      Object.assign(actions, {
        Cy: () => this.redo(),
        SCz: () => this.redo(),
        CBackspace: () => this.deleteWordBefore(),
        CDelete: () => this.deleteWordAfter(),
        Ck: () => this.killLine(),
      });
    }
    const action = actions[m + k];
    if (action) {
      action();
      return true;
    }
    return false;
  }

  escape() {
    if (this.popup.visible) {
      this.popup.close();
      return true;
    }
    if (this.findMode) {
      this.closeFind();
      return true;
    }
    this.onEscape();
    return false;
  }

  showHint(c) {
    if (c.detail || c.hint) {
      this.onMessage(`${c.label}${c.detail ? '  ' + c.detail : ''}${c.hint ? ':  ' + c.hint : ''}`);
    }
  }

  // Completes the word before the cursor as far as possible and shows a list if several completions fit.
  complete() {
    if (this.popup.visible) {
      this.popup.accept();
      return;
    }
    const ta = this.ta;
    const caret = ta.selectionEnd;
    ta.setSelectionRange(caret, caret);
    const { line, col } = this.position(caret);
    const text = this.lineText(line);
    const comp = JSON.parse(this.py.complete(ta.value, line - 1, unitsToPoints(text, col)));
    if (comp === null || comp.candidates.length === 0) {
      this.onMessage(comp === null ? 'Nothing can be completed here.'
        : 'No completion fits the text before the cursor.');
      return;
    }
    const candidates = comp.candidates.map(([insert, label, detail, hint, simulated]) =>
      ({ insert, label, detail, hint, simulated }));
    const start = pointsToUnits(text, comp.start);
    const typed = text.slice(start, col);
    if (comp.common.length > typed.length) {
      this.edit(caret, caret, comp.common.slice(typed.length));
      this.see(ta.selectionEnd);
    }
    if (candidates.length === 1) {
      this.showHint(candidates[0]);
    } else {
      this.popup.open(this.offset(line, start), candidates);
    }
  }

  tab() {
    if (this.popup.visible) {
      this.popup.accept();
      return;
    }
    const ta = this.ta;
    const s = ta.selectionStart;
    const e = ta.selectionEnd;
    if (s !== e && this.position(s).line !== this.position(e).line) {
      this.indent(1);
      return;
    }
    const { line, col } = this.position(s);
    const before = this.lineText(line).slice(0, col);
    this.edit(s, e, ' '.repeat(this.py.tab_spaces(before)));
    this.see(ta.selectionEnd);
  }

  shiftTab() {
    this.popup.close();
    this.indent(-1);
  }

  // The first and the last line of the selection, or the line of the cursor.
  selectedLines() {
    const ta = this.ta;
    if (ta.selectionStart !== ta.selectionEnd) {
      const first = this.position(ta.selectionStart);
      const end = this.position(ta.selectionEnd);
      let last = end.line;
      if (end.col === 0 && last > first.line) {
        last--;
      }
      return [first.line, last];
    }
    const line = this.position(ta.selectionEnd).line;
    return [line, line];
  }

  indent(direction) {
    const ta = this.ta;
    const selected = ta.selectionStart !== ta.selectionEnd;
    const [first, last] = this.selectedLines();
    const whole = selected && this.position(ta.selectionEnd).col === 0;
    const old = this.lines.slice(first - 1, last);
    const changed = JSON.parse(this.py.indent_lines(JSON.stringify(old), direction));
    this.applyLineEdits(first, old, changed);
    if (selected) {
      ta.setSelectionRange(this.offset(first), whole ? this.offset(last + 1) : this.lineEnd(last),
        ta.selectionDirection);
      this.scheduleRender();
    }
  }

  // Changes the lines first, first+1, ... from old to changed in one step of Undo.  As in editor.py, only the
  // part of each line that differs is replaced, and the cursor and the selection move with the text.
  applyLineEdits(first, old, changed) {
    const edits = [];                   // [start, end, length of the inserted text], in the old text
    old.forEach((a, i) => {
      const b = changed[i];
      if (a === b) {
        return;
      }
      let p = 0;
      while (p < Math.min(a.length, b.length) && a[p] === b[p]) {
        p++;
      }
      let s = 0;
      while (s < Math.min(a.length, b.length) - p && a[a.length - 1 - s] === b[b.length - 1 - s]) {
        s++;
      }
      const start = this.offset(first + i, p);
      edits.push([start, start + a.length - s - p, b.length - s - p]);
    });
    if (edits.length === 0) {
      return;
    }
    // where an offset of the old text is in the new text; right: a mark of gravity right
    const map = (offset, right) => {
      let shift = 0;
      for (const [start, end, length] of edits) {
        if (offset < start || (offset === start && start === end && !right)) {
          break;
        }
        if (offset <= end) {
          return start + shift + (right ? length : 0);
        }
        shift += length - (end - start);
      }
      return offset + shift;
    };
    const ta = this.ta;
    const { selectionStart: s, selectionEnd: e, selectionDirection: direction } = ta;
    let newStart;
    let newEnd;
    if (s === e) {
      newStart = newEnd = map(s, true);
    } else {
      newStart = map(s, true);
      newEnd = Math.max(newStart, map(e, false));
    }
    this.edit(this.offset(first), this.lineEnd(first + old.length - 1), changed.join('\n'),
      newStart, newEnd, direction);
  }

  newline() {
    if (this.popup.visible) {
      this.popup.accept();
      return;
    }
    const ta = this.ta;
    const s = ta.selectionStart;
    const e = ta.selectionEnd;
    const { line, col } = this.position(s);
    const before = this.lineText(line).slice(0, col);
    const indent = this.py.newline_indent(before);
    const trailing = before.length - before.replace(/[ \t]+$/, '').length;
    const end = this.position(e);
    const after = this.lineText(end.line).slice(end.col);
    const blanks = after.length - after.replace(/^[ \t]+/, '').length;
    this.edit(s - trailing, e + blanks, '\n' + indent);
    this.see(ta.selectionEnd);
  }

  // In the indentation, Backspace deletes back to the previous tab stop.
  backspace() {
    const ta = this.ta;
    if (ta.selectionStart !== ta.selectionEnd) {
      return false;
    }
    const caret = ta.selectionEnd;
    const { line, col } = this.position(caret);
    const before = this.lineText(line).slice(0, col);
    if (before && !before.replace(/ /g, '')) {
      const n = (before.length - 1) % this.indentWidth + 1;
      this.edit(caret - n, caret, '');
      this.see(ta.selectionEnd);
      return true;
    }
    return false;
  }

  toggleComment() {
    const [first, last] = this.selectedLines();
    const old = this.lines.slice(first - 1, last);
    this.applyLineEdits(first, old, JSON.parse(this.py.toggle_comment(JSON.stringify(old))));
  }

  // The offsets of the selection moved by delta lines (the columns stay).
  shiftedSelection(delta) {
    const ta = this.ta;
    const shift = (offset) => {
      const { line, col } = this.position(offset);
      return [line + delta, col];
    };
    return [shift(ta.selectionStart), shift(ta.selectionEnd), ta.selectionDirection];
  }

  selectShifted([[l1, c1], [l2, c2], direction]) {
    const s = this.offset(l1, Math.min(c1, this.lineText(l1).length));
    const e = this.offset(l2, Math.min(c2, this.lineText(l2).length));
    this.ta.setSelectionRange(s, e, direction);
    this.see(direction === 'backward' ? s : e);
    this.scheduleRender();
  }

  duplicate() {
    this.popup.close();
    const [first, last] = this.selectedLines();
    const selection = this.shiftedSelection(last - first + 1);
    const end = this.lineEnd(last);
    this.edit(end, end, '\n' + this.ta.value.slice(this.offset(first), end));
    this.selectShifted(selection);
  }

  deleteLines() {
    this.popup.close();
    const [first, last] = this.selectedLines();
    const size = last - first + 1;
    const bps = [...this.bpLines].filter((b) => b < first || b > last).map((b) => (b > last ? b - size : b));
    if (last < this.lineCount()) {
      this.edit(this.offset(first), this.offset(last + 1), '');
    } else if (first > 1) {
      this.edit(this.lineEnd(first - 1), this.lineEnd(last), '');
    } else {
      this.edit(0, this.ta.value.length, '');
    }
    this.setBreakpoints(bps);
    this.gotoLine(Math.min(first, this.lineCount()));
  }

  // Alt+↑ and Alt+↓: moves the line of the cursor or the selected lines up or down.
  moveLines(delta) {
    this.popup.close();
    const [first, last] = this.selectedLines();
    if ((delta < 0 && first === 1) || (delta > 0 && last >= this.lineCount())) {
      return;
    }
    const selection = this.shiftedSelection(delta);
    const size = last - first + 1;
    const block = this.lines.slice(first - 1, last).join('\n');
    const other = delta < 0 ? first - 1 : last + 1;
    const moved = this.lineText(other);
    const bps = [...this.bpLines].map((b) => (first <= b && b <= last ? b + delta : b === other ? b - delta * size : b));
    if (delta < 0) {
      this.edit(this.offset(other), this.lineEnd(last), block + '\n' + moved);
    } else {
      this.edit(this.offset(first), this.lineEnd(other), moved + '\n' + block);
    }
    this.selectShifted(selection);
    this.setBreakpoints(bps);
  }

  redo() {
    document.execCommand('redo');
  }

  deleteSelection() {
    const ta = this.ta;
    if (ta.selectionStart !== ta.selectionEnd) {
      this.edit(ta.selectionStart, ta.selectionEnd, '');
      return true;
    }
    return false;
  }

  deleteWordBefore() {
    if (this.deleteSelection()) {
      return;
    }
    const caret = this.ta.selectionEnd;
    const { line, col } = this.position(caret);
    const before = this.lineText(line).slice(0, col);
    if (!before) {
      if (caret > 0) {
        this.edit(caret - 1, caret, '');
      }
    } else {
      this.edit(this.offset(line, pointsToUnits(before, this.py.word_start(before))), caret, '');
    }
    this.see(this.ta.selectionEnd);
  }

  deleteWordAfter() {
    if (this.deleteSelection()) {
      return;
    }
    const caret = this.ta.selectionEnd;
    const { line, col } = this.position(caret);
    const after = this.lineText(line).slice(col);
    if (!after) {
      if (caret < this.ta.value.length) {
        this.edit(caret, caret + 1, '');
      }
    } else {
      this.edit(caret, caret + pointsToUnits(after, this.py.word_end(after)), '');
    }
    this.see(this.ta.selectionEnd);
  }

  deleteLineBefore() {
    if (this.deleteSelection()) {
      return;
    }
    const caret = this.ta.selectionEnd;
    const { line, col } = this.position(caret);
    if (col === 0) {
      if (caret > 0) {
        this.edit(caret - 1, caret, '');
      }
    } else {
      this.edit(this.offset(line), caret, '');
    }
    this.see(this.ta.selectionEnd);
  }

  // Ctrl+K (not on macOS, where the text field has it): deletes the rest of the line, or the end of the line.
  killLine() {
    const caret = this.ta.selectionEnd;
    const end = this.lineEnd(this.position(caret).line);
    if (caret === end) {
      if (caret < this.ta.value.length) {
        this.edit(caret, caret + 1, '');
      }
    } else {
      this.edit(caret, end, '');
    }
  }

  // -- finding ----------------------------------------------------------------------------------------------

  showFindbar(mode, label) {
    this.popup.close();
    this.findMode = mode;
    this.findLabel.textContent = label;
    this.bPrev.disabled = this.bNext.disabled = mode !== 'find';
    this.findbar.hidden = false;
    this.findEntry.style.font = this.codeFont();
    this.findEntry.focus();
    this.scheduleRender();
  }

  openFind() {
    const ta = this.ta;
    const s = ta.selectionStart;
    const e = ta.selectionEnd;
    this.findOrigin = s;
    const selected = ta.value.slice(s, e);
    this.showFindbar('find', 'Find');
    if (selected && !selected.includes('\n') && selected.length < 80) {
      this.findEntry.value = selected;
    }
    this.findChanged();
    this.findEntry.select();
  }

  openGoto() {
    this.found = [];
    this.showFindbar('line', 'Go to line');
    this.findEntry.value = '';
    this.findInfo.textContent = `1 … ${this.lineCount()}`;
  }

  closeFind() {
    if (this.findMode === null) {
      return;
    }
    this.findMode = null;
    this.found = [];
    this.findbar.hidden = true;
    this.focusText();
    this.scheduleRender();
  }

  findChanged() {
    if (this.findMode === 'find') {
      this.highlightFound();
      this.search(this.findOrigin, 1);
    }
  }

  findReturn(direction) {
    if (this.findMode === 'line') {
      const text = this.findEntry.value;
      if (!/^\s*[+-]?\d+\s*$/.test(text)) {
        return;
      }
      this.closeFind();
      this.gotoLine(parseInt(text, 10));
    } else {
      this.findNext(direction);
    }
  }

  // The text and the pattern for a search: case-sensitive only if the pattern contains capitals.
  searchTexts() {
    const pattern = this.findEntry.value;
    const nocase = pattern === pattern.toLowerCase();
    return nocase ? [this.ta.value.toLowerCase(), pattern] : [this.ta.value, pattern];
  }

  highlightFound() {
    this.found = [];
    const [text, pattern] = this.searchTexts();
    this.foundLength = pattern.length;
    if (pattern) {
      for (let i = text.indexOf(pattern); i >= 0 && this.found.length < 10000; i = text.indexOf(pattern, i + pattern.length)) {
        this.found.push(i);
      }
    }
    this.scheduleRender();
  }

  // Selects the next occurrence from start in the direction (1 or -1); the search wraps around at the end.
  search(start, direction) {
    const ta = this.ta;
    const [text, pattern] = this.searchTexts();
    ta.setSelectionRange(ta.selectionEnd, ta.selectionEnd);
    this.scheduleRender();
    if (!pattern) {
      this.findInfo.textContent = '';
      return;
    }
    let pos;
    if (direction > 0) {
      pos = text.indexOf(pattern, start);
      if (pos < 0) {
        pos = text.indexOf(pattern);
      }
    } else {
      pos = start > 0 ? text.lastIndexOf(pattern, start - 1) : -1;
      if (pos < 0) {
        pos = text.lastIndexOf(pattern);
      }
    }
    if (pos < 0) {
      this.findInfo.textContent = 'not found';
      return;
    }
    ta.setSelectionRange(pos, pos + pattern.length);
    this.see(pos);
    const k = this.found.indexOf(pos) + 1;
    this.findInfo.textContent = k ? `${k} of ${this.found.length}` : '';
  }

  // Ctrl+G and Ctrl+Shift+G: the next or the previous occurrence.
  findNext(direction) {
    if (!this.findEntry.value || this.findMode === 'line') {
      this.openFind();
      return;
    }
    const ta = this.ta;
    const selected = ta.selectionStart !== ta.selectionEnd;
    let start;
    if (direction > 0) {
      start = selected ? ta.selectionStart + 1 : ta.selectionEnd;
    } else {
      start = selected ? ta.selectionStart : ta.selectionEnd;
    }
    this.highlightFound();
    this.search(start, direction);
  }
}
