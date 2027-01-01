"""Small EPUBs for tests."""

import zipfile

CONTAINER = """<?xml version="1.0"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>"""


def page(body):
    return (
        '<?xml version="1.0" encoding="utf-8"?><html xmlns:epub="http://www.idpf.org/2007/ops">'
        f"<head><title>Head</title><style>p {{}}</style></head><body>{body}</body></html>"
    )


def nav(entries):
    return page(f'<nav epub:type="toc"><h1>Contents</h1><ol>{entries}</ol></nav>')


def entry(href, title, inner=""):
    return f'<li><a href="{href}">{title}</a>{f"<ol>{inner}</ol>" if inner else ""}</li>'


def write(path, pages, contents=None, ncx=None, extra=None, metadata=None, items=""):
    """An EPUB with these pages in this order; `contents` is nav entries."""
    metadata = metadata or "<dc:title>The Book</dc:title><dc:creator>A. Writer</dc:creator>"
    manifest = "".join(f'<item id="p{n}" href="{name}"/>' for n, name in enumerate(pages))
    spine = "".join(f'<itemref idref="p{n}"/>' for n in range(len(pages)))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("META-INF/container.xml", CONTAINER)
        if contents is not None:
            manifest += '<item id="nav" href="nav.xhtml" properties="nav"/>'
            spine = f'<itemref idref="nav"/>{spine}'
            book.writestr("OEBPS/nav.xhtml", nav(contents))
        if ncx is not None:
            manifest += '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
            book.writestr("OEBPS/toc.ncx", f"<ncx><navMap>{ncx}</navMap></ncx>")
        for name, body in pages.items():
            book.writestr(f"OEBPS/{name}".replace("%20", " "), page(body))
        for name, data in (extra or {}).items():
            book.writestr(name, data)
        book.writestr(
            "OEBPS/book.opf",
            f'<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata>{metadata}</metadata>'
            f"<manifest>{manifest}{items}</manifest><spine>{spine}</spine></package>",
        )
    return path
