"""
Builds the web version of pytunium, which runs in the browser without any
installation.

    python web/build.py [directory]

The script assembles a static web site in the directory (default: _site next
to this script), which the workflow .github/workflows/pages.yml publishes on
GitHub Pages.  The site consists of

  * the page: index.html, style.css, editor.js and app.js from this folder,
  * Pyodide, which is Python compiled to WebAssembly, in the folder pyodide,
  * python.zip: the packages pytunium, pytunia and larkita and the module
    bridge.py, which connects the page with pytunium.

pytunium is taken from this repository, pytunia and larkita from the Python
that runs this script (pip install . installs them).  Pyodide is downloaded
from the npm registry once and kept in the folder .cache; its SHA-256 hash is
checked.  The directory of the site is deleted and created again: the script
refuses to delete a directory that it has not created.
"""

import hashlib
import importlib
import os
import shutil
import sys
import tarfile
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE = os.path.join(HERE, ".cache")
MARKER = ".pytunium-site"       # shows that this script has created the site

PYODIDE = "https://registry.npmjs.org/pyodide/-/pyodide-314.0.8.tgz"
PYODIDE_SHA256 = "9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb"
PYODIDE_FILES = ("pyodide.js", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip",
                 "pyodide-lock.json", "README.md")
PYODIDE_NOTICE = ("Pyodide 314.0.8, https://pyodide.org, distributed under the Mozilla "
                  "Public License 2.0.\nThe source code is available at "
                  "https://github.com/pyodide/pyodide.\n")

PAGE = ("index.html", "style.css", "editor.js", "app.js")


def download():
    """The archive of Pyodide, downloaded into the cache if it is not there
    yet."""
    os.makedirs(CACHE, exist_ok=True)
    archive = os.path.join(CACHE, PYODIDE.rsplit("/", 1)[1])
    if not os.path.exists(archive):
        print("downloading %s" % PYODIDE)
        with urllib.request.urlopen(PYODIDE) as response:
            data = response.read()
        with open(archive, "wb") as f:
            f.write(data)
    with open(archive, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    if digest != PYODIDE_SHA256:
        os.remove(archive)
        sys.exit("%s has the SHA-256 hash %s instead of %s: it has been deleted"
                 % (PYODIDE, digest, PYODIDE_SHA256))
    return archive


def vendor_pyodide(site):
    target = os.path.join(site, "pyodide")
    os.makedirs(target)
    with tarfile.open(download()) as archive:
        for name in PYODIDE_FILES:
            member = archive.extractfile("package/" + name)
            if member is None:
                sys.exit("Pyodide: package/%s is not a file" % name)
            with open(os.path.join(target, name), "wb") as f:
                f.write(member.read())
    with open(os.path.join(target, "NOTICE.txt"), "w", encoding="utf-8") as f:
        f.write(PYODIDE_NOTICE)


def add_package(archive, directory):
    """Adds the files of the package in the directory to the archive (also
    data files such as the grammar of pytunia)."""
    parent = os.path.dirname(directory)
    for folder, subfolders, files in os.walk(directory):
        subfolders[:] = sorted(d for d in subfolders if d != "__pycache__")
        for name in sorted(files):
            if name.endswith((".pyc", ".pyo")) or name == ".DS_Store" or " 2." in name:
                continue
            path = os.path.join(folder, name)
            archive.write(path, os.path.relpath(path, parent).replace(os.sep, "/"))


def package_directory(name):
    module = importlib.import_module(name)
    return os.path.dirname(os.path.abspath(module.__file__))


def prepare(site):
    """Deletes the directory of the site, if this script has created it, and
    creates it again."""
    if os.path.exists(site):
        if not os.path.exists(os.path.join(site, MARKER)) and os.listdir(site):
            sys.exit("%s exists, but it has not been created by this script: "
                     "delete it yourself" % site)
        shutil.rmtree(site)
    os.makedirs(site)
    with open(os.path.join(site, MARKER), "w", encoding="utf-8") as f:
        f.write("created by web/build.py\n")


def build(site):
    sys.path.insert(0, ROOT)            # pytunium from this repository
    prepare(site)
    vendor_pyodide(site)
    for name in PAGE:
        shutil.copy(os.path.join(HERE, name), os.path.join(site, name))
    with zipfile.ZipFile(os.path.join(site, "python.zip"), "w", zipfile.ZIP_DEFLATED) as archive:
        add_package(archive, os.path.join(ROOT, "pytunium"))
        for name in ("pytunia", "larkita"):
            add_package(archive, package_directory(name))
        archive.write(os.path.join(HERE, "bridge.py"), "bridge.py")
    import pytunium
    import pytunia
    size = sum(os.path.getsize(os.path.join(folder, name))
               for folder, _, files in os.walk(site) for name in files)
    print("built the web version of pytunium %s with pytunia %s in %s (%.1f MiB)"
          % (pytunium.__version__, pytunia.__version__, site, size / 2**20))


if __name__ == "__main__":
    build(os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "_site"))
