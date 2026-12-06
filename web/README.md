# The web version of pytunium

The web version runs pytunium in the browser, without any installation:

    https://karlstroetmann.github.io/pytunium/

[Pyodide](https://pyodide.org), which is Python compiled to WebAssembly,
executes the packages pytunium, pytunia and larkita in the browser.  The page
replaces the Tkinter window of `gui.py` and `editor.py`:

| file         | contents                                                          |
|--------------|-------------------------------------------------------------------|
| `index.html` | the page: the toolbar, the program, the stack and the output area |
| `style.css`  | its style; the colors are those of `gui.py`                       |
| `editor.js`  | the editor of the program (the counterpart of `editor.py`)        |
| `app.js`     | the simulation, drawing and animation (the counterpart of `gui.py`) |
| `bridge.py`  | the functions that the page calls: it assembles the program with `loader.py`, executes it with `machine.py`, and uses `editing.py` for the editor |
| `build.py`   | builds the site                                                   |

The machine, the loader and the editing functions are the same as in the
installed program, so the simulation is the same.  `bridge.py` reads the
colors, the speeds and the template of a new program from `gui.py`, and the
list of keys from `keys.py`.  Since a browser keeps some keys for itself, the
web version differs in these points:

* Completion is Ctrl+Space (on macOS also ⌥Space) instead of Ctrl+Tab.
* The button New begins a new program (Ctrl+N or ⌘N opens a new window of the
  browser), and the button Examples shows the examples of the package.
* Open and Save use the files of the computer if the browser can (Chrome,
  Edge); then Reset reads the file again, as the installed program does.
  Other browsers (Safari, Firefox) download the program when it is saved.

## Building the site

    pip install .                   # pytunia and larkita for python.zip
    python web/build.py             # builds web/_site
    python -m http.server --directory web/_site

and open http://localhost:8000.  The first build downloads Pyodide from the
npm registry into `web/.cache`.

The workflow `.github/workflows/pages.yml` builds the site and publishes it
on GitHub Pages after every push to `main` that changes `pytunium/` or
`web/`.  It takes pytunia and larkita from PyPI: after a new release of
pytunia, start the workflow by hand (Actions → pages → Run workflow).
