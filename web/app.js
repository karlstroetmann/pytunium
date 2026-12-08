'use strict';

// The web version of pytunium: the counterpart of gui.py.  The page shows the program (editor.js), the stack
// and the working area (a canvas), and the output area.  Pyodide runs the package pytunium in the browser;
// the functions of bridge.py assemble the program and execute its instructions, and this script draws and
// animates what they return, as gui.App does.

const LECTURE = 'https://karlstroetmann.github.io/Formal-Languages/';
const REPOSITORY = 'https://github.com/karlstroetmann/pytunium';
const LOADING = 'Loading Python: the first time, this takes a few seconds …';
const UI_FAMILY = 'system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';
const CODE_FAMILY = 'Menlo, "SF Mono", Consolas, "DejaVu Sans Mono", "Liberation Mono", monospace';

function ease(t) {
  return t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2;
}

// The text that represents a value, cut to limit characters (values.show).
function show(text, limit) {
  const chars = Array.from(text);
  return limit !== null && chars.length > limit ? chars.slice(0, Math.max(1, limit - 1)).join('') + '…' : text;
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

// A font of the canvas with its metrics; measure gives the width of a text.
class Font {
  constructor(ctx, size, family, bold = false) {
    this.ctx = ctx;
    this.css = `${bold ? 'bold ' : ''}${size}px ${family}`;
    ctx.font = this.css;
    const m = ctx.measureText('Hg');
    this.ascent = Math.ceil(m.fontBoundingBoxAscent ?? size * 0.8);
    this.descent = Math.ceil(m.fontBoundingBoxDescent ?? size * 0.25);
    this.linespace = this.ascent + this.descent;
    this.widths = new Map();
  }

  measure(text) {
    let w = this.widths.get(text);
    if (w === undefined) {
      this.ctx.font = this.css;
      w = this.ctx.measureText(text).width;
      if (this.widths.size > 5000) {
        this.widths.clear();
      }
      this.widths.set(text, w);
    }
    return w;
  }

  // The lines of the text, wrapped at blanks as Tk wraps the text of a canvas item that has a width.
  wrap(text, width) {
    const lines = [];
    for (const paragraph of text.split('\n')) {
      if (!width) {
        lines.push(paragraph);
        continue;
      }
      let line = null;                  // null: no word of the paragraph yet
      let blanks = '';
      for (const piece of paragraph.split(/( +)/)) {
        if (piece === '') {
          continue;
        }
        if (piece.startsWith(' ')) {
          blanks += piece;
          continue;
        }
        if (line === null) {
          line = blanks + piece;
        } else if (this.measure(line + blanks + piece) <= width) {
          line += blanks + piece;
        } else {
          lines.push(line);             // the blanks at the break are dropped
          line = piece;
        }
        blanks = '';
        // a word that is longer than the width is broken
        while (this.measure(line) > width && line.length > 1) {
          let k = line.length - 1;
          while (k > 1 && this.measure(line.slice(0, k)) > width) {
            k--;
          }
          lines.push(line.slice(0, k));
          line = line.slice(k);
        }
      }
      lines.push(line ?? blanks);
    }
    return lines;
  }
}

// Draws on a canvas as the items of a Tk canvas are drawn.
class Painter {
  constructor(ctx) {
    this.ctx = ctx;
  }

  rect(x0, y0, x1, y1, { fill = null, outline = null, width = 1, dash = null } = {}) {
    const c = this.ctx;
    if (fill) {
      c.fillStyle = fill;
      c.fillRect(x0, y0, x1 - x0, y1 - y0);
    }
    if (outline) {
      c.strokeStyle = outline;
      c.lineWidth = width;
      c.setLineDash(dash ?? []);
      if (width % 2) {                  // on the pixels, so that the line is sharp
        const [l, t, r, b] = [x0, y0, x1, y1].map(Math.round);
        c.strokeRect(l + 0.5, t + 0.5, r - l - 1, b - t - 1);
      } else {
        c.strokeRect(x0, y0, x1 - x0, y1 - y0);
      }
      c.setLineDash([]);
    }
  }

  line(x0, y0, x1, y1, { fill, width = 1, dash = null }) {
    const c = this.ctx;
    c.strokeStyle = fill;
    c.lineWidth = width;
    c.setLineDash(dash ?? []);
    c.beginPath();
    c.moveTo(x0, y0);
    c.lineTo(x1, y1);
    c.stroke();
    c.setLineDash([]);
  }

  // Draws a text as create_text does; returns its box [x0, y0, x1, y1].
  text(x, y, text, { anchor = 'center', font, fill, width = 0 }) {
    const c = this.ctx;
    const lines = font.wrap(text, width);
    const w = Math.max(...lines.map((l) => font.measure(l)));
    const h = lines.length * font.linespace;
    const side = anchor === 'center' ? '' : anchor;     // "n", "ne", "e", ..., "nw"
    const left = side.includes('w') ? x : side.includes('e') ? x - w : x - w / 2;
    const top = side.startsWith('n') ? y : side.startsWith('s') ? y - h : y - h / 2;
    c.font = font.css;
    c.fillStyle = fill;
    c.textBaseline = 'alphabetic';
    c.textAlign = 'left';
    lines.forEach((l, i) => c.fillText(l, left, top + i * font.linespace + font.ascent));
    return [left, top, left + w, top + h];
  }
}

// Animates one event in the phases take, compute and give.
class Animation {
  constructor(app, ev, duration, onDone) {
    this.app = app;
    this.ev = ev;
    this.onDone = onDone;
    const weights = [];
    if (ev.takes.length) {
      weights.push(['take', 0.40]);
    }
    weights.push(['compute', ev.takes.length || ev.gives.length ? 0.25 : 0.45]);
    if (ev.gives.length) {
      weights.push(['give', 0.40]);
    }
    this.phases = weights.map(([name, w]) => [name, duration * w]);
    this.index = -1;
    this.flights = [];
    this.job = null;
    this.done = false;
  }

  start() {
    this.enter(0);
  }

  enter(i) {
    if (i >= this.phases.length) {
      this.finish();
      return;
    }
    this.index = i;
    const [name, ms] = this.phases[i];
    this.ms = ms;
    this.app.render(this.ev, name);
    this.flights = this.app.makeFlights(this.ev, name);
    this.t0 = performance.now();
    this.tick();
  }

  tick() {
    this.job = null;
    const t = this.ms > 0 ? (performance.now() - this.t0) / this.ms : 1;
    if (t >= 1) {
      this.move(1);
      this.enter(this.index + 1);
      return;
    }
    this.move(ease(t));
    this.job = requestAnimationFrame(() => this.tick());
  }

  move(e) {
    for (const f of this.flights) {
      f.x = f.x0 + (f.x1 - f.x0) * e;
      f.y = f.y0 + (f.y1 - f.y0) * e;
    }
    this.app.drawFlights(this.flights);
  }

  cancel() {
    if (this.job !== null) {
      cancelAnimationFrame(this.job);
      this.job = null;
    }
    this.done = true;
  }

  // Ends the animation (also used to skip the rest of it).
  finish() {
    if (this.done) {
      return;
    }
    this.cancel();
    this.app.render(this.ev, 'done');
    this.onDone(this.ev);
  }
}

class App {
  constructor(py, info) {
    this.py = py;
    this.info = info;
    const gui = info.gui;
    this.C = gui.C;
    this.SPEED_MS = gui.SPEED_MS;
    this.STALE_SHOWN = gui.STALE_SHOWN;
    this.RETURNS = gui.RETURNS;
    this.TEMPLATE = gui.TEMPLATE;
    this.ROLE_FILL = { arg: this.C.arg, local: this.C.local, return: this.C.link, savedlv: this.C.link,
      operand: this.C.operand };
    this.baseFontSize = 14;
    this.fontSize = 14;
    this.file = null;               // {name, handle, example}: handle is a FileSystemFileHandle or null
    this.program = null;
    this.st = null;                 // the state of the machine (null: no program can be executed)
    this.event = null;              // the last event
    this.anim = null;               // the running Animation
    this.playing = false;
    // mode is "play", or "call" while Step Over or Step Out runs until the frame above callDepth frames
    // returns
    this.mode = null;
    this.callDepth = null;
    this.callStart = null;
    this.callButton = null;
    this.callStatus = null;
    this.playJob = null;
    this.viewBase = 0;              // the lowest address that is visible
    this.loadErrors = [];
    this.geom = null;
    this.slots = {};
    this.savedText = null;          // the text of the file when it was read or saved
    this.assembledText = null;      // the text that the program was assembled from
    this.stale = false;             // the text has been edited since it was assembled
    this.modal = null;              // the dialog or the list of keys that is shown
    this.messageJob = null;
    this.atLineStart = true;
    this.outStep = -1;              // the step whose output is written (-1: none); Back removes it
    this.wheel = 0;
    this.build();
    this.bindKeys();
  }

  // -- construction -----------------------------------------------------------------------------------------

  build() {
    const $ = (id) => document.getElementById(id);
    const root = document.documentElement.style;
    for (const [name, color] of Object.entries(this.C)) {
      root.setProperty(`--${name.replace(/_/g, '-')}`, color);
    }
    root.setProperty('--code-family', CODE_FAMILY);
    root.setProperty('--ui-family', UI_FAMILY);
    this.bPlay = $('b-play');
    this.bBackOut = $('b-back-out');
    this.bBackOver = $('b-back-over');
    this.bBack = $('b-back');
    this.bStep = $('b-step');
    this.bOver = $('b-over');
    this.bOut = $('b-out');
    this.bStop = $('b-stop');
    this.bReset = $('b-reset');
    const buttons = [[this.bPlay, () => this.play()], [this.bBackOut, () => this.backOut()],
      [this.bBackOver, () => this.backOver()], [this.bBack, () => this.back()], [this.bStep, () => this.step()],
      [this.bOver, () => this.stepOver()], [this.bOut, () => this.stepOut()], [this.bStop, () => this.stop()],
      [this.bReset, () => this.reset()], [$('b-keys'), () => this.showKeys()], [$('b-new'), () => this.newFile()],
      [$('b-open'), () => this.openDialog()], [$('b-save'), () => this.save()],
      [$('b-examples'), () => this.toggleExamples()]];
    for (const [button, action] of buttons) {
      button.addEventListener('mousedown', (e) => e.preventDefault());     // the focus stays where it is
      button.addEventListener('click', action);
    }
    this.sSpeed = $('speed');
    this.lSpeed = $('l-speed');
    this.sSpeed.addEventListener('input', () => this.speedMoved());
    this.sSpeed.addEventListener('change', () => this.sSpeed.blur());
    this.lStatus = $('status');
    this.lProgram = $('l-program');
    this.lEdit = $('l-edit');
    this.out = $('out');
    this.canvas = $('canvas');
    this.ctx = this.canvas.getContext('2d');
    this.scene = document.createElement('canvas');
    this.sctx = this.scene.getContext('2d');
    this.painter = new Painter(this.sctx);
    this.canvas.addEventListener('mousedown', () => this.canvas.focus({ preventScroll: true }));
    this.canvas.addEventListener('wheel', (e) => this.onWheel(e), { passive: false });
    new ResizeObserver(() => this.onResize()).observe($('stack-pane'));
    this.examples = $('examples');
    this.examples.innerHTML = this.info.examples.map((name) =>
      `<div class="item" data-name="${name}">${name}</div>`).join('');
    this.examples.addEventListener('mousedown', (e) => {
      e.preventDefault();
      const item = e.target.closest('.item');
      if (item) {
        this.examples.hidden = true;
        this.openExample(item.dataset.name);
      }
    });
    document.addEventListener('mousedown', (e) => {
      if (!e.target.closest('#examples, #b-examples')) {
        this.examples.hidden = true;
      }
    });
    this.fileInput = $('file-input');
    $('version').textContent = `pytunium ${this.info.version}`;
    $('lecture').href = LECTURE;
    $('repository').href = REPOSITORY;
    this.editor = new Editor($('editor'), {
      py: this.py,
      indentWidth: this.info.indent_width,
      onChange: () => this.onEdit(),
      onEscape: () => this.canvas.focus({ preventScroll: true }),
      onFocus: (focused) => this.editorFocus(focused),
      onMessage: (text) => this.editorMessage(text),
    });
    this.makeSashes();
    this.sizeFonts();
    this.sSpeed.value = 5;
    this.speedMoved();
    this.updateControls();
    document.getElementById('loading')?.remove();
    this.onResize();
    window.addEventListener('beforeunload', (e) => {
      if (this.editor.getText() !== this.savedText) {
        e.preventDefault();
      }
    });
  }

  makeSashes() {
    const src = document.getElementById('src');
    const outPane = document.getElementById('out-pane');
    const drag = (sash, move) => {
      sash.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        sash.setPointerCapture(e.pointerId);
        const onMove = (ev) => move(ev);
        const onUp = () => {
          sash.removeEventListener('pointermove', onMove);
          sash.removeEventListener('pointerup', onUp);
        };
        sash.addEventListener('pointermove', onMove);
        sash.addEventListener('pointerup', onUp);
      });
    };
    drag(document.getElementById('hsash'), (e) => {
      const total = document.getElementById('top').clientWidth;
      src.style.width = `${Math.max(200, Math.min(e.clientX, total - 300))}px`;
    });
    drag(document.getElementById('vsash'), (e) => {
      const height = window.innerHeight - e.clientY;
      outPane.style.height = `${Math.max(60, Math.min(height, window.innerHeight - 250))}px`;
    });
  }

  sizeFonts() {
    const s = this.fontSize;
    const ctx = this.sctx;
    this.fCode = new Font(ctx, s, CODE_FAMILY);
    this.fCodeB = new Font(ctx, s, CODE_FAMILY, true);
    this.fSmall = new Font(ctx, Math.max(8, s - 3), CODE_FAMILY);
    this.fTitle = new Font(ctx, s + 5, CODE_FAMILY, true);
    this.fUi = new Font(ctx, s, UI_FAMILY);
    this.fUiB = new Font(ctx, s + 1, UI_FAMILY, true);
    this.fUiSmall = new Font(ctx, Math.max(8, s - 2), UI_FAMILY);
    const root = document.documentElement.style;
    root.setProperty('--code-size', `${s}px`);
    root.setProperty('--ui-size', `${s}px`);
    root.setProperty('--head-size', `${s + 1}px`);
    root.setProperty('--ui-small-size', `${Math.max(8, s - 2)}px`);
    this.editor.setFont(s, this.fCode.linespace + 2);
  }

  // -- Python ---------------------------------------------------------------------------------------------

  // Calls a function of bridge.py, whose result is a JSON text.
  call(name, ...args) {
    return JSON.parse(this.py[name](...args));
  }

  // An error of the simulator itself: it is shown, and the simulation stops.
  internalError(e) {
    this.halt();
    this.st = null;
    this.message(`Internal error of the simulator: ${e.message}`, 'error');
    this.render(null, 'done');
    this.updateControls();
  }

  // -- keys -----------------------------------------------------------------------------------------------

  bindKeys() {
    document.addEventListener('keydown', (e) => this.onKey(e));
  }

  // True if the keys go to the editor or to a text field.
  typing() {
    const w = document.activeElement;
    return w === this.editor.ta || (w instanceof HTMLInputElement && w.type === 'text');
  }

  onKey(e) {
    if (this.modal) {
      this.modal.key(e);
      return;
    }
    const m = modifiers(e);
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    let action = null;
    if (/^F[1-9]$/.test(k)) {
      action = { F1: () => this.showKeys(), F5: () => this.playOrStop(), F6: () => this.step(),
        F7: () => this.stepOver(), F8: () => this.stepOut() }[k] ?? null;
    } else if (m === MOD || m === 'S' + MOD) {
      const keys = {
        [`${MOD}r`]: () => this.reset(), [`${MOD}o`]: () => this.openDialog(), [`${MOD}s`]: () => this.save(),
        [`S${MOD}s`]: () => this.saveAs(), [`${MOD}n`]: () => this.newFile(),
        [`${MOD}+`]: () => this.zoom(1), [`S${MOD}+`]: () => this.zoom(1), [`${MOD}=`]: () => this.zoom(1),
        [`${MOD}-`]: () => this.zoom(-1), [`${MOD}0`]: () => this.zoom(0),
      };
      action = keys[m + k] ?? null;
    } else if (k === 'Escape') {
      action = () => this.stop();
    } else if (!this.typing()) {
      const keys = { ' ': () => this.step(), 'S ': () => this.stepOver(), ArrowRight: () => this.step(),
        SArrowRight: () => this.stepOver(), ArrowLeft: () => this.back(), SArrowLeft: () => this.backOver(),
        ArrowUp: () => this.stepOut(), ArrowDown: () => this.backOut(), Enter: () => this.playOrStop(),
        SEnter: () => this.playOrStop() };
      action = keys[m + k] ?? null;
    }
    if (action !== null) {
      e.preventDefault();
      action();
    }
  }

  playOrStop() {
    if (this.playing) {
      this.stop();
    } else {
      this.play();
    }
  }

  // -- dialogs and the list of keys --------------------------------------------------------------------------

  // Shows a dialog with a message, an optional text field and buttons; the result is the label of the button
  // (with the text of the field), or null for Esc.
  dialog(message, buttons, field = null) {
    return new Promise((resolve) => {
      const overlay = document.getElementById('overlay');
      overlay.innerHTML = `<div class="dialog" role="dialog">
          <p>${escapeHtml(message).replace(/\n/g, '<br>')}</p>
          ${field === null ? '' : `<input type="text" class="field" spellcheck="false" value="${escapeHtml(field)}">`}
          <div class="buttons">${buttons.map((b, i) =>
            `<button data-index="${i}"${i === 0 ? ' class="default"' : ''}>${escapeHtml(b)}</button>`).join('')}</div>
        </div>`;
      overlay.hidden = false;
      const before = document.activeElement;
      const input = overlay.querySelector('.field');
      const close = (index) => {
        overlay.hidden = true;
        overlay.innerHTML = '';
        this.modal = null;
        before?.focus?.({ preventScroll: true });
        resolve(index === null ? null : { button: buttons[index], text: input?.value ?? null });
      };
      overlay.querySelectorAll('button').forEach((b) =>
        b.addEventListener('click', () => close(Number(b.dataset.index))));
      this.modal = {
        key: (e) => {
          if (e.key === 'Escape') {
            e.preventDefault();
            close(null);
          } else if (e.key === 'Enter') {
            e.preventDefault();
            const focused = document.activeElement;
            close(focused?.parentElement?.classList.contains('buttons') ? Number(focused.dataset.index) : 0);
          }
        },
      };
      if (input) {
        input.focus();
        const dot = input.value.lastIndexOf('.');
        input.setSelectionRange(0, dot > 0 ? dot : input.value.length);
      } else {
        overlay.querySelector('button').focus();
      }
    });
  }

  // F1: shows the list of all keys; F1, Esc or Return closes it again.
  showKeys() {
    const overlay = document.getElementById('overlay');
    const table = this.info.keys[IS_MAC ? 'aqua' : 'other'];
    const rows = table.map(([section, keys]) => `<h3>${escapeHtml(section)}</h3>`
      + keys.map(([k, effect]) => `<div class="key-row"><span class="key">${escapeHtml(k)}</span>`
        + `<span>${escapeHtml(effect)}</span></div>`).join('')).join('');
    overlay.innerHTML = `<div class="keys" tabindex="-1" role="dialog" aria-label="Keys">
        <button class="close" title="close">✕</button>
        <p class="intro">The program in the left column can be edited: click into it.  While it is being edited
        (blue frame), the keys edit the program; Esc or a click on the stack gives the keys back to the
        simulation.  After a change, Reset assembles the program and starts the simulation again.  The buttons
        above the program begin a new program, show an example, open a file, and save the program.</p>
        ${rows}</div>`;
    overlay.hidden = false;
    const before = document.activeElement;
    const close = () => {
      overlay.hidden = true;
      overlay.innerHTML = '';
      this.modal = null;
      (before && before !== document.body ? before : this.canvas).focus({ preventScroll: true });
    };
    overlay.querySelector('.close').addEventListener('click', close);
    overlay.onmousedown = (e) => {
      if (e.target === overlay) {
        close();
      }
    };
    this.modal = {
      key: (e) => {
        if (['Escape', 'F1', 'Enter'].includes(e.key)) {
          e.preventDefault();
          close();
        }
      },
    };
    const keys = overlay.querySelector('.keys');
    keys.style.font = `${this.fontSize}px ${UI_FAMILY}`;
    keys.focus();
  }

  // -- the editor -------------------------------------------------------------------------------------------

  // Called by the editor after every change of the text.
  onEdit() {
    const stale = this.editor.getText() !== this.assembledText;
    if (stale !== this.stale) {
      if (stale) {
        // the simulation pauses until Reset assembles the new text
        if (this.anim !== null && !this.anim.done) {
          this.anim.finish();
        }
        this.stop();
      }
      this.stale = stale;
      this.highlightLines();
      this.render(this.event, 'done');
    }
    this.updateTitle();
    this.updateControls();
  }

  editorFocus(focused) {
    if (this.messageJob === null) {
      this.lEdit.textContent = focused ? 'editing  ·  Esc: keys for the simulation' : '';
    }
  }

  // Shows a message of the editor above the program for a few seconds.
  editorMessage(text) {
    clearTimeout(this.messageJob);
    this.lEdit.textContent = text;
    this.messageJob = setTimeout(() => {
      this.messageJob = null;
      this.editorFocus(this.editor.hasFocus());
    }, 6000);
  }

  name() {
    return this.file === null ? 'untitled' : this.file.name;
  }

  updateTitle() {
    const modified = this.editor.getText() !== this.savedText;
    document.title = `pytunium — ${this.name()}${modified ? ' (modified)' : ''}`;
    this.lProgram.textContent = `Program   ${this.name()}${modified ? '  •' : ''}`;
  }

  // -- files ------------------------------------------------------------------------------------------------

  // Asks whether the changes should be saved.  False if the user cancels.
  async mayDiscard() {
    if (this.editor.getText() === this.savedText) {
      return true;
    }
    const answer = await this.dialog(`Do you want to save the changes to ${this.name()}?`, ['Yes', 'No', 'Cancel']);
    if (answer === null || answer.button === 'Cancel') {
      return false;
    }
    return answer.button === 'Yes' ? this.save() : true;
  }

  async openDialog() {
    if (!await this.mayDiscard()) {
      return;
    }
    if (window.showOpenFilePicker) {
      let handle;
      try {
        [handle] = await window.showOpenFilePicker({
          id: 'pytunium',
          types: [{ description: 'Assembler programs', accept: { 'text/plain': ['.jas', '.j'] } }],
        });
      } catch (e) {
        if (e.name !== 'AbortError') {
          await this.dialog(`Cannot open the file:\n${e.message}`, ['OK']);
        }
        return;
      }
      try {
        const file = await handle.getFile();
        this.load(await file.text(), { name: handle.name, handle, example: false });
      } catch (e) {
        await this.dialog(`Cannot read ${handle.name}:\n${e.message}`, ['OK']);
      }
      return;
    }
    // without the File System Access API: a file is read, and saving downloads it
    this.fileInput.value = '';
    this.fileInput.onchange = async () => {
      const file = this.fileInput.files[0];
      if (file) {
        this.load(await file.text(), { name: file.name, handle: null, example: false });
      }
    };
    this.fileInput.click();
  }

  toggleExamples() {
    const menu = this.examples;
    if (!menu.hidden) {
      menu.hidden = true;
      return;
    }
    const b = document.getElementById('b-examples').getBoundingClientRect();
    menu.style.left = `${b.left}px`;
    menu.style.top = `${b.bottom + 2}px`;
    menu.hidden = false;
  }

  async openExample(name) {
    if (await this.mayDiscard()) {
      this.load(this.py.example(name), { name, handle: null, example: true });
    }
  }

  async newFile() {
    if (!await this.mayDiscard()) {
      return;
    }
    this.halt();
    this.file = null;
    this.savedText = this.TEMPLATE;
    this.editor.setText(this.TEMPLATE);
    this.assemble();
    this.editor.gotoLineEnd(7);
    this.editor.focusText();
  }

  // Saves the program.  An example is not overwritten: it is saved under a new name.  Without the File
  // System Access API (Safari, Firefox), the program is downloaded.
  async save() {
    if (this.file === null || this.file.example) {
      return this.saveAs();
    }
    if (this.file.handle === null) {
      return this.download(this.file.name);
    }
    return this.write(this.file.handle);
  }

  async saveAs() {
    const suggested = this.file === null ? 'Program.jas' : this.file.name;
    if (!window.showSaveFilePicker) {
      const answer = await this.dialog('Save the program as', ['Save', 'Cancel'], suggested);
      if (answer === null || answer.button !== 'Save' || !answer.text.trim()) {
        return false;
      }
      let name = answer.text.trim();
      if (!/\.[^.]+$/.test(name)) {
        name += '.jas';
      }
      return this.download(name);
    }
    let handle;
    try {
      handle = await window.showSaveFilePicker({
        id: 'pytunium',
        suggestedName: suggested,
        types: [{ description: 'Assembler programs', accept: { 'text/plain': ['.jas', '.j'] } }],
      });
    } catch (e) {
      if (e.name !== 'AbortError') {
        await this.dialog(`Cannot save the program:\n${e.message}`, ['OK']);
      }
      return false;
    }
    return this.write(handle);
  }

  async write(handle) {
    const text = this.editor.getText();
    try {
      const stream = await handle.createWritable();
      await stream.write(text);
      await stream.close();
    } catch (e) {
      await this.dialog(`Cannot save ${handle.name}:\n${e.message}`, ['OK']);
      return false;
    }
    this.file = { name: handle.name, handle, example: false };
    this.savedText = text;
    this.updateTitle();
    this.editorMessage(`saved as ${handle.name}`);
    return true;
  }

  download(name) {
    const text = this.editor.getText();
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    this.file = { name, handle: null, example: false };
    this.savedText = text;
    this.updateTitle();
    this.editorMessage(`saved as ${name} (downloaded)`);
    return true;
  }

  // -- loading ----------------------------------------------------------------------------------------------

  load(text, file) {
    this.halt();
    text = text.replace(/\r\n?/g, '\n');
    this.file = file;
    this.savedText = text;
    this.editor.setText(text);
    this.assemble();
    this.canvas.focus({ preventScroll: true });
  }

  // Assembles the program in the editor and starts the simulation again.  Returns false if the program
  // contains errors.
  assemble() {
    this.halt();
    const text = this.editor.getText();
    let result;
    try {
      result = this.call('assemble', text, this.file === null ? 'untitled.jas' : this.file.name);
    } catch (e) {
      this.internalError(e);
      return false;
    }
    this.program = result.program;
    this.loadErrors = result.errors;
    this.assembledText = text;
    this.stale = false;
    if (this.program !== null) {
      this.editor.retainBreakpoints(this.program.instruction_lines);
    }
    this.editor.markErrorLines(result.errors.filter(([line]) => line).map(([line]) => line));
    this.clearOutput();
    this.event = null;
    this.st = result.state;
    if (result.errors.length) {
      this.message(`The program contains errors${result.checked ? ' (found by pytunia)' : ''}:`, 'error');
      for (const [line, msg] of result.errors) {
        this.message(line ? `line ${line}: ${msg}` : msg, 'error');
      }
    } else {
      for (const [line, msg] of result.warnings) {
        this.message(line ? `line ${line}: ${msg}` : msg, 'warn');
      }
      this.message('Space = Step, ← = Back, Shift+Space = Step Over, Shift+← = Back Over, ↑ = Step Out, '
        + '↓ = Back Out, Return = Play/Stop.  Click a line number to set a breakpoint.', 'info');
      this.message('Click into the program to edit it; Esc gives the keys back to the simulation, and Reset '
        + 'assembles the edited program.  F1 lists all keys.', 'info');
    }
    this.viewBase = 0;
    this.autoView(null);
    this.highlightLines();
    this.render(null, 'done');
    this.updateTitle();
    this.updateControls();
    return result.errors.length === 0;
  }

  // Assembles the program as shown and starts the simulation again.  If the program has not been edited, the
  // file is read again first, so that the changes made with another editor are simulated.
  async reset() {
    const text = this.editor.getText();
    if (this.file?.handle && text === this.savedText) {
      try {
        const disk = (await (await this.file.handle.getFile()).text()).replace(/\r\n?/g, '\n');
        if (disk !== text) {
          this.editor.replaceText(disk);
          this.savedText = disk;
        }
      } catch {
        // the file cannot be read: the text as shown is assembled
      }
    }
    if (this.assemble()) {
      this.canvas.focus({ preventScroll: true });       // Space steps again
    } else {
      const errors = this.loadErrors.filter(([line]) => line).map(([line]) => line).sort((a, b) => a - b);
      if (errors.length) {
        this.editor.gotoLine(errors[0]);
      }
    }
  }

  // Marks the next instruction (or the one being executed) and the one executed before.
  highlightLines(executing = null) {
    if (this.st === null || this.stale) {
      this.editor.setLineMarks(null, null);
      return;
    }
    let current;
    let previous;
    if (executing !== null) {
      current = executing;
      previous = null;
    } else {
      current = this.st.line;
      previous = this.event?.insn?.line ?? null;
    }
    this.editor.setLineMarks(current || null, previous && previous !== current ? previous : null);
    if (current) {
      this.editor.showLine(current);
    }
  }

  // -- output -----------------------------------------------------------------------------------------------

  clearOutput() {
    this.out.textContent = '';
    this.atLineStart = true;
    this.outStep = -1;
  }

  writeOutput(text, cls = null) {
    const span = document.createElement('span');
    span.textContent = text;
    span.dataset.step = this.outStep;
    if (cls) {
      span.className = cls;
    }
    this.out.append(span);
    this.out.scrollTop = this.out.scrollHeight;
    if (text) {
      this.atLineStart = text.endsWith('\n');
    }
  }

  // Writes a message of the simulator (not of the program).
  message(text, kind = 'info') {
    if (!this.atLineStart) {
      this.writeOutput('\n');
    }
    this.writeOutput(text + '\n', kind);
  }

  // Removes what the steps from the given number on have written, i.e. everything since the machine had
  // executed that number of steps.
  undoOutput(steps) {
    let last = this.out.lastElementChild;
    while (last !== null && Number(last.dataset.step) >= steps) {
      last.remove();
      last = this.out.lastElementChild;
    }
    while (last !== null && last.textContent === '') {
      last = last.previousElementSibling;
    }
    this.atLineStart = last === null || last.textContent.endsWith('\n');
    this.outStep = steps - 1;
  }

  writeReport([kind, text, index]) {
    this.outStep = index;
    if (kind === 'out') {
      this.writeOutput(text);
    } else if (kind === 'err') {
      this.writeOutput(text, 'err');
    } else {
      this.message(text, kind);
    }
  }

  // -- controls ---------------------------------------------------------------------------------------------

  speedMoved() {
    const v = Number(this.sSpeed.value);
    this.lSpeed.textContent = v === 10 ? `${v}  (no animation)`
      : `${v}  (${v <= 3 ? 'slow' : v >= 8 ? 'fast' : 'medium'})`;
  }

  duration() {
    return this.SPEED_MS[this.sSpeed.value];
  }

  updateControls() {
    const st = this.st;
    const running = st !== null && st.state === 'running' && !this.stale;
    this.bPlay.disabled = !(running && !this.playing);
    this.bBack.disabled = !(st !== null && st.can_back && !this.stale);
    this.bBackOver.disabled = this.bBack.disabled;
    this.bBackOut.disabled = this.bBack.disabled || st.depth < 2;    // main has no caller
    this.bStep.disabled = !running;
    this.bOver.disabled = !running;
    this.bOut.disabled = !(running && st.depth > 1);        // main has no caller to return to
    this.bStop.disabled = !this.playing;
    this.bReset.disabled = false;
    let status;
    if (this.stale) {
      status = `edited  ·  Reset (${IS_MAC ? '⌘R' : 'Ctrl+R'}) assembles it`;
    } else if (st === null) {
      status = this.loadErrors.length ? 'the program contains errors' : '';
    } else {
      const where = st.line ? `${st.method} · line ${st.line}` : '';
      const playing = this.mode === 'call' ? this.callStatus : 'playing';
      const state = { running: this.playing ? playing : 'ready', finished: 'finished',
        error: 'stopped by an error' }[st.state];
      status = [where, `step ${st.steps}`, state].filter((s) => s).join('   ');
    }
    this.lStatus.textContent = status;
  }

  // Stops playing and throws away a running animation.
  halt() {
    this.playing = false;
    this.mode = null;
    clearTimeout(this.playJob);
    this.playJob = null;
    if (this.anim !== null) {
      this.anim.cancel();
      this.anim = null;
    }
  }

  stop() {
    this.playing = false;
    this.mode = null;
    clearTimeout(this.playJob);
    this.playJob = null;
    this.updateControls();
  }

  step() {
    if (this.playing) {
      this.stop();
    }
    this.doStep(null);
  }

  // Undoes the last instruction: the stack, the working area and the output are shown as they were one step
  // before.  Stops playing.
  back() {
    this.goBack('back');
  }

  // Like Back, but if the last instruction has returned from a method, the whole call is undone: the simulation
  // goes back to the call.
  backOver() {
    this.goBack('back_over');
  }

  // Undoes the call of the current method and everything executed in it: the simulation goes back to the call
  // (Step Out backwards).
  backOut() {
    if (this.st !== null && this.st.depth > 1) {
      this.goBack('back_out');
    }
  }

  // Calls the function back, back_over or back_out of the bridge and shows the state of the step before.
  goBack(name) {
    const st = this.st;
    if (st === null || !st.can_back || this.stale) {
      return;
    }
    this.halt();
    // the method whose call Back Over or Back Out may undo
    const method = name === 'back_out' ? st.method
      : this.event !== null ? this.program.methods[this.event.method].name : null;
    let answer;
    try {
      answer = this.call(name);
    } catch (e) {
      this.internalError(e);
      return;
    }
    this.st = answer.state;
    const ev = answer.event;
    const undone = st.steps - this.st.steps;
    if (ev !== null && undone > 1) {
      ev.notes.push([`${name === 'back_out' ? 'Back Out' : 'Back Over'} has undone the call of ${method}: `
        + `${undone} instructions.`, 'note']);
    }
    this.undoOutput(this.st.steps);
    this.event = ev;
    this.autoView(ev);
    this.render(ev, 'done');
    this.highlightLines();
    this.updateControls();
  }

  // Executes the next instruction.  If it calls a method, the whole call is executed: the call and the
  // return are animated, the body of the method runs without animation, and the simulation stops after the
  // call (or earlier at a breakpoint, a warning or an error).
  stepOver() {
    if (this.playing) {
      this.stop();
    }
    if (this.anim !== null && !this.anim.done) {
      this.anim.finish();
    }
    const st = this.st;
    if (st === null || st.state !== 'running' || this.stale) {
      return;
    }
    const insn = st.next;
    if (insn === null || insn.op !== 'invokestatic' || !insn.supported) {
      this.doStep(null);
      return;
    }
    this.startCall('Step Over', st.depth, `executing the call of ${insn.callee}`);
    this.doStep((ev) => this.afterPlayStep(ev));        // the call, animated
  }

  // Executes the rest of the current method: the simulation stops in the calling method, after the call (or
  // earlier at a breakpoint, a warning or an error).  The return is animated.
  stepOut() {
    if (this.playing) {
      this.stop();
    }
    if (this.anim !== null && !this.anim.done) {
      this.anim.finish();
    }
    const st = this.st;
    if (st === null || st.state !== 'running' || st.depth < 2 || this.stale) {
      return;                                           // main has no caller
    }
    this.startCall('Step Out', st.depth - 1, `finishing ${st.method}`);
    this.playTick();
  }

  startCall(button, depth, status) {
    this.mode = 'call';
    this.callButton = button;
    this.callDepth = depth;
    this.callStart = this.st.steps;
    this.callStatus = status;
    this.playing = true;
    this.updateControls();
  }

  // True if the next instruction returns from the call that Step Over or Step Out executes.
  atEndOfCall() {
    const st = this.st;
    return st.depth === this.callDepth + 1 && st.next !== null && this.RETURNS.includes(st.next.op);
  }

  play() {
    const st = this.st;
    if (st === null || st.state !== 'running' || this.playing || this.stale) {
      return;
    }
    this.mode = 'play';
    this.playing = true;
    this.updateControls();
    this.playTick();
  }

  zoom(delta) {
    this.fontSize = delta === 0 ? this.baseFontSize : Math.max(9, Math.min(32, this.fontSize + delta));
    this.sizeFonts();
    if (this.anim !== null) {
      this.anim.finish();
    }
    this.render(this.event, 'done');
  }

  // -- executing --------------------------------------------------------------------------------------------

  doStep(onDone) {
    if (this.anim !== null && !this.anim.done) {
      this.anim.finish();
    }
    if (this.st === null || this.st.state !== 'running' || this.stale) {
      return;
    }
    let answer;
    try {
      answer = this.call('step');
    } catch (e) {
      this.internalError(e);
      return;
    }
    const ev = answer.event;
    this.st = answer.state;
    if (this.mode === 'call' && ev.insn !== null && this.RETURNS.includes(ev.insn.op) && !ev.error
        && this.st.depth === this.callDepth) {
      const what = this.callButton === 'Step Over' ? 'the call completely'
        : `the rest of ${this.program.methods[ev.method].name}`;
      ev.notes.push([`${this.callButton} has executed ${what}: ${this.st.steps - this.callStart} instructions.`,
        'note']);
    }
    this.event = ev;
    this.autoView(ev);
    const duration = this.duration();
    if (duration === 0 || ev.error) {
      this.render(ev, 'done');
      this.stepDone(ev, onDone);
      return;
    }
    if (ev.insn !== null) {
      this.highlightLines(ev.insn.line);
    }
    this.anim = new Animation(this, ev, duration, (e) => this.stepDone(e, onDone));
    this.anim.start();
  }

  stepDone(ev, onDone) {
    this.outStep = ev.index;
    ev.report.forEach((r) => this.writeReport(r));
    this.highlightLines();
    this.updateControls();
    if (onDone !== null) {
      onDone(ev);
    }
  }

  playTick() {
    this.playJob = null;
    if (!this.playing) {
      return;
    }
    if (this.st === null || this.st.state !== 'running') {
      this.stop();
      return;
    }
    if (this.mode === 'call') {
      if (this.atEndOfCall()) {
        this.doStep(() => this.stop());                 // the return, animated
      } else {
        this.turbo();                                   // the body of the method
      }
    } else if (this.duration() === 0) {
      this.turbo();
    } else {
      this.doStep((ev) => this.afterPlayStep(ev));
    }
  }

  stopsPlay(ev) {
    if (ev.error || ev.warning || ev.finished || this.st.state !== 'running') {
      return true;
    }
    if (ev.next !== null && this.editor.bpLines.has(ev.next.line)) {
      this.message(`Stopped at the breakpoint in line ${ev.next.line}.`, 'info');
      return true;
    }
    return false;
  }

  afterPlayStep(ev) {
    if (!this.playing) {
      return;
    }
    if (this.stopsPlay(ev)) {
      this.stop();
      return;
    }
    this.playJob = setTimeout(() => this.playTick(), Math.trunc(this.duration() * 0.3) + 30);
  }

  // Plays without animation: executes steps for about 30 ms, then shows the state.
  turbo() {
    let answer;
    try {
      answer = this.call('turbo', this.mode === 'call' ? this.callDepth : -1,
        JSON.stringify([...this.editor.bpLines]), 30);
    } catch (e) {
      this.internalError(e);
      return;
    }
    this.st = answer.state;
    answer.reports.forEach((r) => this.writeReport(r));
    if (answer.event !== null) {
      this.event = answer.event;
      this.autoView(answer.event);
      this.render(answer.event, 'done');
    }
    this.highlightLines();
    if (answer.stop || this.st.state !== 'running') {
      this.stop();
    } else {
      this.updateControls();
      this.playJob = setTimeout(() => this.playTick(), 1);
    }
  }

  // -- geometry ---------------------------------------------------------------------------------------------

  geometry() {
    const W = Math.max(this.width, 600);
    const H = Math.max(this.height, 400);
    const cw = Math.round(this.fCode.measure('0'));
    const lh = this.fCode.linespace;
    const g = { W, H, cw, lh };
    g.row = Math.trunc(lh * 1.6);
    g.pad = Math.trunc(cw * 1.5);
    g.head = Math.trunc(lh * 3.6);                      // height of the column headers
    g.bottom = H - Math.trunc(lh * 2.4);                // bottom of the lowest cell
    g.x_ptr = g.pad;
    g.x_addr = g.x_ptr + 8 * cw;                        // right edge of the addresses
    g.x_cell = g.x_addr + cw;
    g.cell_w = 15 * cw;
    g.x_role = g.x_cell + g.cell_w + cw;
    g.x_bracket = g.x_role + this.roleWidth() * cw;
    g.stack_right = g.x_bracket + 11 * cw;
    g.work_x = g.stack_right + 3 * cw;
    g.work_w = Math.max(W - g.work_x - g.pad, 24 * cw);
    g.rows = Math.max(3, Math.floor((g.bottom - g.head) / g.row));
    return g;
  }

  method(index) {
    return this.program.methods[index];
  }

  // The label of the cell of local variable k: "LV+1", or "LV+1 s" if the method names it s (.locals).
  localLabel(method, k) {
    const name = method.local_names[k];
    return name === undefined ? `LV+${k}` : `LV+${k} ${name}`;
  }

  // The sentence about the local variables of main besides args.
  otherLocalsText(frame) {
    const n = frame[3];
    if (n === 1) {
      return '';
    }
    const names = this.method(frame[0]).local_names.slice(1, n);
    return `  ${n === 2 ? 'The cell LV+1 is' : `The cells LV+1 … LV+${n - 1} are`} reserved for its other local `
      + `variable${n === 2 ? '' : 's'}${names.length ? ` (${names.join(', ')})` : ''}.`;
  }

  // The width of the labels next to the cells in characters, so that the names of the local variables fit.
  roleWidth() {
    let width = 11;
    if (this.program !== null) {
      for (const m of this.program.methods) {
        for (let k = 0; k < m.local_names.length; k++) {
          width = Math.max(width, this.localLabel(m, k).length + 1);
        }
      }
    }
    return width;
  }

  // Chooses the visible part of the stack, so that SP and the cells that the event uses are visible.
  autoView(ev) {
    if (this.st === null) {
      this.viewBase = 0;
      return;
    }
    const g = this.geom ?? this.geometry();
    let snaps;
    let addrs;
    if (ev === null) {
      snaps = [this.st.snap];
      addrs = [];
    } else {
      snaps = [ev.before, ev.mid, ev.after].map((i) => ev.snaps[i]);
      addrs = [...ev.takes.map((t) => t.addr), ...ev.gives.map((x) => x.addr)];
    }
    const top = Math.max(...snaps.map((s) => s.sp), ...addrs) + this.STALE_SHOWN;
    const low = Math.min(...snaps.map((s) => s.lv), ...addrs);
    let base = Math.max(0, top - g.rows + 1);
    if (low < base) {                                   // show LV if there is room
      base = Math.max(0, Math.min(base, low));
      if (top > base + g.rows - 1) {
        base = Math.max(0, top - g.rows + 1);
      }
    }
    this.viewBase = base;
  }

  rowBox(addr) {
    const g = this.geom;
    const r = addr - this.viewBase;
    const y1 = g.bottom - r * g.row;
    return [g.x_cell, y1 - g.row, g.x_cell + g.cell_w, y1];
  }

  visible(addr) {
    return addr - this.viewBase >= 0 && addr - this.viewBase < this.geom.rows;
  }

  cellCenter(addr) {
    const g = this.geom;
    const r = Math.min(Math.max(addr - this.viewBase, -0.6), g.rows - 0.4);
    return [g.x_cell + g.cell_w / 2, g.bottom - r * g.row - g.row / 2];
  }

  // -- the snapshots of the machine -------------------------------------------------------------------------

  // The index of the frame that contains the cell at addr (-1: none).
  frameOf(snap, addr) {
    for (let i = snap.frames.length - 1; i >= 0; i--) {
      if (addr >= snap.frames[i][1]) {
        return i;
      }
    }
    return -1;
  }

  role(snap, addr) {
    if (addr > snap.sp) {
      return 'free';
    }
    const i = this.frameOf(snap, addr);
    if (i < 0) {
      return 'free';
    }
    const [, lv, nArgs, nLocals] = snap.frames[i];
    const k = addr - lv;
    if (k < nArgs) {
      return 'arg';
    }
    if (k < nLocals) {
      return 'local';
    }
    if (k === nLocals) {
      return 'return';
    }
    if (k === nLocals + 1) {
      return 'savedlv';
    }
    return 'operand';
  }

  value(snap, addr) {
    return addr >= 0 && addr < snap.memory.length ? snap.memory[addr] : null;
  }

  slotValue(ev, slot) {
    if (slot.startsWith('$')) {
      return ev.takes[Number(slot.slice(1))].value;
    }
    const give = ev.gives.find((g) => g.slot === slot);
    return give === undefined ? null : give.value;
  }

  // -- drawing ----------------------------------------------------------------------------------------------

  onResize() {
    if (this.anim !== null && !this.anim.done) {
      this.anim.finish();
    }
    const pane = document.getElementById('stack-pane');
    this.width = pane.clientWidth;
    this.height = pane.clientHeight;
    const dpr = window.devicePixelRatio || 1;
    for (const c of [this.canvas, this.scene]) {
      c.width = Math.round(this.width * dpr);
      c.height = Math.round(this.height * dpr);
    }
    this.canvas.style.width = `${this.width}px`;
    this.canvas.style.height = `${this.height}px`;
    this.sctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.geom = this.geometry();
    this.autoView(this.event);
    this.render(this.event, 'done');
  }

  onWheel(e) {
    e.preventDefault();
    this.wheel += e.deltaMode === 1 ? e.deltaY * 30 : e.deltaY;
    while (Math.abs(this.wheel) >= 30) {
      this.scroll(this.wheel < 0 ? 1 : -1);
      this.wheel -= Math.sign(this.wheel) * 30;
    }
  }

  scroll(n) {
    if (this.st === null || (this.anim !== null && !this.anim.done)) {
      return;
    }
    const top = Math.max(this.st.memlen, this.st.snap.sp + 1 + this.STALE_SHOWN);
    this.viewBase = Math.max(0, Math.min(this.viewBase + n, top - 1));
    this.render(this.event, 'done');
  }

  // The text and the color of a value.
  fmt(v, limit) {
    const C = this.C;
    if (v === null) {
      return ['', C.text];
    }
    const [kind, text] = v;
    if (kind === 'uninit') {
      return ['?', C.uninit];
    }
    return [show(text, limit), { link: C.link_text, ref: C.ref }[kind] ?? C.text];
  }

  // Copies the scene to the canvas.
  blit() {
    if (!this.width) {
      return;
    }
    this.ctx.setTransform(1, 0, 0, 1, 0, 0);
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    this.ctx.drawImage(this.scene, 0, 0);
  }

  // Draws the stack and the working area.  phase is "take", "compute", "give" or "done".
  render(ev, phase) {
    if (!this.width) {
      return;
    }
    const C = this.C;
    const p = this.painter;
    this.sctx.fillStyle = C.bg;
    this.sctx.fillRect(0, 0, this.width, this.height);
    this.geom = this.geometry();
    const g = this.geom;
    this.slots = {};
    this.drawHeaders();
    if (this.st === null) {
      let msg;
      let color;
      if (this.stale) {
        [msg, color] = ['The program has been edited.  Press Reset to assemble it.', C.warn];
      } else if (this.loadErrors.length) {
        [msg, color] = ['The program contains errors.  They are listed in the output area below and marked red '
          + 'in the program.', C.error];
      } else {
        [msg, color] = ['Open an assembler program.', C.dim];
      }
      p.text(g.work_x, g.head, msg, { anchor: 'nw', width: g.work_w, font: this.fUi, fill: color });
      this.blit();
      return;
    }
    let snap;
    let hide;
    if (ev === null) {
      snap = this.st.snap;
      hide = new Set();
    } else if (phase === 'take') {
      snap = ev.snaps[ev.before];
      hide = new Set(ev.takes.filter((t) => t.pop).map((t) => t.addr));
    } else if (phase === 'compute' || phase === 'give') {
      snap = ev.snaps[ev.mid];
      hide = new Set(ev.gives.map((x) => x.addr));
    } else {
      snap = ev.snaps[ev.after];
      hide = new Set();
    }
    this.drawStack(snap, hide);
    this.drawWork(ev, phase);
    this.blit();
  }

  drawHeaders() {
    const p = this.painter;
    const g = this.geom;
    const C = this.C;
    const y = g.lh * 1.0;
    p.text(g.pad, y, 'Stack', { anchor: 'w', font: this.fUiB, fill: C.text });
    p.text(g.work_x, y, 'Working area', { anchor: 'w', font: this.fUiB, fill: C.text });
    const x = g.stack_right + 1.5 * g.cw;
    p.line(x, g.lh * 0.4, x, g.H - g.lh * 0.4, { fill: C.sep, width: 2 });
  }

  drawStack(snap, hide) {
    const p = this.painter;
    const g = this.geom;
    const C = this.C;
    const { cw, lh } = g;
    const y = g.lh * 2.4;
    p.text(g.pad, y, `SP = ${snap.sp}`, { anchor: 'w', font: this.fCodeB, fill: C.sp });
    p.text(g.pad + 11 * cw, y, `LV = ${snap.lv}`, { anchor: 'w', font: this.fCodeB, fill: C.lv });
    const current = snap.frames.length - 1;              // the index of the current frame
    const limit = Math.trunc(g.cell_w / cw) - 1;
    const topAddr = snap.sp + this.STALE_SHOWN;
    for (let r = 0; r < g.rows; r++) {
      const addr = this.viewBase + r;
      if (addr > topAddr) {
        break;
      }
      const [x0, y0, x1, y1] = this.rowBox(addr);
      const ym = (y0 + y1) / 2;
      if (addr > snap.sp) {                             // free cell (maybe with an old value)
        p.rect(x0, y0, x1, y1, { outline: C.faint, dash: [3, 3] });
        if (!hide.has(addr)) {
          const [text] = this.fmt(this.value(snap, addr), limit);
          p.text((x0 + x1) / 2, ym, text, { font: this.fCode, fill: C.faint });
        }
        p.text(g.x_addr, ym, String(addr), { anchor: 'e', font: this.fSmall, fill: C.faint });
        continue;
      }
      const role = this.role(snap, addr);
      const fi = this.frameOf(snap, addr);
      const f = snap.frames[fi];
      let fill = this.ROLE_FILL[role] ?? C.bg;
      const over = role === 'operand' && addr - (f[1] + f[3] + 2) >= this.method(f[0]).max_stack;
      if (over) {                                       // beyond .limit stack
        fill = C.errline;
      }
      if (addr === snap.sp) {
        fill = C.sp_fill;
      } else if (current >= 0 && addr === snap.lv) {
        fill = C.lv_fill;
      }
      p.rect(x0, y0, x1, y1, { fill, outline: C.grid });
      if (over) {
        p.rect(x0 + 3, y0 + 3, x1 - 3, y1 - 3, { outline: C.error, dash: [4, 2] });
        p.text(g.x_role, ym, '> .limit stack', { anchor: 'w', font: this.fSmall, fill: C.error });
      }
      if (!hide.has(addr)) {
        const [text, color] = this.fmt(this.value(snap, addr), limit);
        p.text((x0 + x1) / 2, ym, text, { font: this.fCode, fill: color });
      }
      p.text(g.x_addr, ym, String(addr), { anchor: 'e', font: this.fSmall, fill: C.dim });
      let label;
      if (role === 'arg' || role === 'local') {
        label = this.localLabel(this.method(f[0]), addr - f[1]);
      } else {
        label = { return: 'return addr', savedlv: 'saved LV' }[role] ?? '';
      }
      if (label) {
        const own = fi === current;
        p.text(g.x_role, ym, label, {
          anchor: 'w',
          font: !own || role === 'return' || role === 'savedlv' ? this.fSmall : this.fCode,
          fill: own && (role === 'arg' || role === 'local') ? C.text : C.dim,
        });
      }
    }
    // the frames
    snap.frames.forEach((f, i) => {
      const lo = f[1];
      const hi = i + 1 < snap.frames.length ? snap.frames[i + 1][1] - 1 : snap.sp;
      const loV = Math.max(lo, this.viewBase);
      const hiV = Math.min(hi, this.viewBase + g.rows - 1);
      if (loV > hiV) {
        return;
      }
      const yt = this.rowBox(hiV)[1];
      const yb = this.rowBox(loV)[3];
      const own = i === current;
      const color = own ? C.lv : C.dim;
      const xb = g.x_bracket;
      p.line(xb + cw * 0.7, yt + 3, xb + cw * 0.7, yb - 3, { fill: color, width: 2 });
      if (hiV === hi) {
        p.line(xb, yt + 3, xb + cw * 0.7, yt + 3, { fill: color, width: 2 });
      }
      if (loV === lo) {
        p.line(xb, yb - 3, xb + cw * 0.7, yb - 3, { fill: color, width: 2 });
      }
      p.text(xb + cw * 1.6, (yt + yb) / 2, this.method(f[0]).name,
        { anchor: 'w', font: own ? this.fCodeB : this.fCode, fill: color });
      if (i > 0 && loV === lo) {
        p.line(g.x_addr - 3 * cw, yb, g.x_cell + g.cell_w + cw, yb, { fill: C.grid, width: 2, dash: [6, 3] });
      }
    });
    // SP and LV
    for (const [addr, color, name] of [[snap.lv, C.lv, 'LV'], [snap.sp, C.sp, 'SP']]) {
      if (addr < 0 || !this.visible(addr) || (name === 'LV' && current < 0)) {
        continue;
      }
      const [x0, y0, x1, y1] = this.rowBox(addr);
      p.rect(x0, y0, x1, y1, { outline: color, width: 3 });
      p.text(g.x_ptr, (y0 + y1) / 2, `${name} ➜`, { anchor: 'w', font: this.fCodeB, fill: color });
    }
    // hints for cells that are not visible
    if (this.viewBase > 0) {
      p.text(g.x_cell + g.cell_w / 2, g.bottom + lh * 0.55,
        `⋮  ${this.viewBase} more cell${this.viewBase === 1 ? '' : 's'} below`, { font: this.fSmall, fill: C.dim });
    }
    if (topAddr > this.viewBase + g.rows - 1) {
      p.text(g.x_cell + g.cell_w / 2, g.head - lh * 0.45, '⋮  more cells above', { font: this.fSmall, fill: C.dim });
    }
    // legend
    let x = g.pad;
    const yl = g.H - lh * 0.9;
    const sw = this.fSmall.linespace * 0.8;
    for (const [fill, text] of [[C.arg, 'argument'], [C.local, 'local'], [C.link, 'bookkeeping'],
      [C.operand, 'operand']]) {
      p.rect(x, yl - sw / 2, x + sw, yl + sw / 2, { fill, outline: C.grid });
      x += sw + cw * 0.5;
      p.text(x, yl, text, { anchor: 'w', font: this.fSmall, fill: C.dim });
      x += this.fSmall.measure(text) + cw * 1.5;
    }
  }

  // Draws a value in a box on the context ctx; returns the width of the box.
  token(painter, cx, cy, value, kind) {
    const g = this.geom;
    const C = this.C;
    const [text, color] = this.fmt(value, 26);
    const w = Math.max(this.fCode.measure(text) + 1.4 * g.cw, 3 * g.cw);
    const h = g.row - 4;
    const [fill, line] = kind === 'new' ? [C.result, C.result_line] : [C.token, C.token_line];
    painter.rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, { fill, outline: line, width: 2 });
    painter.text(cx, cy, text, { font: this.fCodeB, fill: color });
    return w;
  }

  tokenWidth(value) {
    const [text] = this.fmt(value, 26);
    return Math.max(this.fCode.measure(text) + 1.4 * this.geom.cw, 3 * this.geom.cw);
  }

  drawWork(ev, phase) {
    const p = this.painter;
    const g = this.geom;
    const C = this.C;
    const { cw, lh } = g;
    const x0 = g.work_x;
    let y = g.head;
    const width = g.work_w;
    const st = this.st;
    if (ev === null) {
      p.text(x0, y, 'Ready', { anchor: 'nw', font: this.fTitle, fill: C.insn });
      y += this.fTitle.linespace + lh * 0.5;
      const main = st.snap.frames[0];
      const text = 'The stack contains the frame of main.  Its argument, a reference to the String array args, '
        + `is in LV+0.${this.otherLocalsText(main)}  The two grey cells are the bookkeeping cells of the frame: `
        + 'the return address and the saved value of LV.  The operand stack of main starts above them.\n\n'
        + 'Press Step to execute the first instruction, or Play to run the program.';
      p.text(x0, y, text, { anchor: 'nw', width, font: this.fUi, fill: C.text });
      this.drawNext(st.next);
      return;
    }
    const insn = ev.insn;
    const title = insn !== null ? insn.text : '(end of method)';
    const bx = p.text(x0, y, title, { anchor: 'nw', width, font: this.fTitle, fill: C.insn });
    y = bx[3] + lh * 0.4;
    if (insn !== null) {
      const caption = `line ${insn.line} · in ${this.method(ev.method).name}`;
      if (bx[2] + cw * 1.5 + this.fUiSmall.measure(caption) <= x0 + width) {
        p.text(bx[2] + cw * 1.5, (bx[1] + bx[3]) / 2, caption, { anchor: 'w', font: this.fUiSmall, fill: C.dim });
      } else {                                          // no room beside a long instruction
        const t = p.text(x0, bx[3], caption, { anchor: 'nw', font: this.fUiSmall, fill: C.dim });
        y = t[3] + lh * 0.4;
      }
    }
    if (ev.description) {
      const t = p.text(x0, y, ev.description, { anchor: 'nw', width, font: this.fUi, fill: C.text });
      y = t[3] + lh * 1.0;
    }
    const visible = ['compute', 'give', 'done'].includes(phase);
    const styles = { op: [this.fCodeB, C.text], label: [this.fCodeB, C.label], true: [this.fCodeB, C.true],
      false: [this.fCodeB, C.false], dim: [this.fCode, C.dim] };
    const plain = [this.fCode, C.text];
    const h = g.row - 4;
    for (const line of ev.formula) {
      let x = x0 + cw * 2;
      const cy = y + g.row / 2;
      for (const [kind, text, style] of line) {
        if (kind === 'text') {
          const [font, color] = styles[style] ?? plain;
          p.text(x, cy, text, { anchor: 'w', font, fill: color });
          x += font.measure(text);
        } else {
          const value = this.slotValue(ev, text);
          const w = this.tokenWidth(value);
          this.slots[text] = [x + w / 2, cy];
          p.rect(x, cy - h / 2, x + w, cy + h / 2, { outline: C.faint, dash: [3, 3] });
          if (visible) {
            this.token(p, x + w / 2, cy, value, text.startsWith('#') ? 'new' : 'take');
          }
          x += w;
        }
      }
      y += g.row + lh * 0.45;
    }
    y += lh * 0.5;
    if (visible) {
      const noteColors = { note: C.dim, warn: C.warn, output: C.output };
      for (const [text, style] of ev.notes) {
        const t = p.text(x0 + cw * 2, y, text,
          { anchor: 'nw', width: width - 2 * cw, font: this.fUiSmall, fill: noteColors[style] ?? C.dim });
        y = t[3] + lh * 0.3;
      }
    }
    if (phase === 'done' || ev.error) {
      y += lh * 0.5;
      for (const [text, color, head] of [[ev.error, C.error, 'Error'], [ev.warning, C.warn, 'Warning']]) {
        if (text) {
          const t = p.text(x0, y, `${head}: ${text}`, { anchor: 'nw', width, font: this.fUi, fill: color });
          y = t[3] + lh * 0.5;
        }
      }
    }
    if (phase === 'done') {
      this.drawNext(st.state !== 'running' ? null : st.next);
    }
  }

  drawNext(insn) {
    const p = this.painter;
    const g = this.geom;
    const C = this.C;
    const y = g.bottom + g.lh * 0.9;
    let text;
    let color;
    if (this.stale) {
      [text, color] = ['The program has been edited.  Reset assembles it and starts the simulation again.', C.warn];
    } else if (this.st.state === 'finished') {
      [text, color] = ['The program has finished.  Back undoes the last instruction, Reset runs the program '
        + 'again.', C.true];
    } else if (this.st.state === 'error') {
      [text, color] = ['The simulation has stopped.  Back undoes the instruction, Reset starts again.', C.error];
    } else if (insn === null) {
      [text, color] = ['Next: the end of the method is reached', C.warn];
    } else {
      [text, color] = [`Next (line ${insn.line}):  ${insn.text}`, C.dim];
    }
    p.text(g.work_x, y, text, { anchor: 'sw', width: g.work_w, font: this.fUi, fill: color });
  }

  // Creates the boxes that move in the given phase.
  makeFlights(ev, phase) {
    let moves;
    if (phase === 'take') {
      moves = ev.takes.map((t, i) => [t.value, this.cellCenter(t.addr), this.slots[`$${i}`], 'take']);
    } else if (phase === 'give') {
      moves = ev.gives.map((x) => [x.value, this.slots[x.slot], this.cellCenter(x.addr),
        x.slot.startsWith('#') ? 'new' : 'take']);
    } else {
      return [];
    }
    return moves.filter(([, start, end]) => start !== undefined && end !== undefined)
      .map(([value, start, end, kind]) => ({ value, kind, x0: start[0], y0: start[1], x1: end[0], y1: end[1],
        x: start[0], y: start[1] }));
  }

  drawFlights(flights) {
    this.blit();
    if (flights.length === 0) {
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const painter = new Painter(this.ctx);
    for (const f of flights) {
      this.token(painter, f.x, f.y, f.value, f.kind);
    }
  }
}

// Loads Pyodide and the packages, then starts the simulator with the example Sum.jas (or the example named by
// the parameter example of the URL).
async function main() {
  const loading = document.getElementById('status');
  loading.textContent = LOADING;
  let py;
  let info;
  try {
    const [pyodide, archive] = await Promise.all([
      loadPyodide({ indexURL: new URL('pyodide/', document.baseURI).href }),
      fetch('python.zip').then((response) => {
        if (!response.ok) {
          throw new Error(`python.zip could not be loaded (${response.status})`);
        }
        return response.arrayBuffer();
      }),
    ]);
    pyodide.unpackArchive(archive, 'zip', { extractDir: '/lib/pytunium' });
    pyodide.runPython("import sys; sys.path.insert(0, '/lib/pytunium')");
    py = pyodide.pyimport('bridge');
    info = JSON.parse(py.info());
    py.assemble('', 'untitled.jas');                     // imports pytunia, which builds its parser
  } catch (e) {
    loading.textContent = `pytunium could not be started in this browser: ${e.message}`;
    loading.classList.add('error');
    return;
  }
  const app = new App(py, info);
  window.app = app;
  const wanted = new URLSearchParams(window.location.search).get('example');
  const name = info.examples.includes(wanted) ? wanted : 'Sum.jas';
  app.load(py.example(name), { name, handle: null, example: true });
  app.message(`The example ${name} is shown.  Use Open… to load another program, or Examples to show another `
    + 'example.', 'info');
}

main();
