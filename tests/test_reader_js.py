"""Runs reader-page.js functions in Node against minimal browser stand-ins."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "static" / "reader-page.js"
FUNCTIONS = ["findTextEntry", "wrapIndexedText", "resolveHighlightOffsets", "findActiveSection",
             "progressPayload", "saveProgress"]

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

FAKE_DOM = """
class Text {
    constructor(data, parentNode) { this.data = data; this.parentNode = parentNode; }
    get length() { return this.data.length; }
    splitText(offset) {
        const tail = new Text(this.data.slice(offset), this.parentNode);
        this.data = this.data.slice(0, offset);
        const siblings = this.parentNode.children;
        siblings.splice(siblings.indexOf(this) + 1, 0, tail);
        return tail;
    }
}
class Element {
    constructor(name) { this.name = name; this.children = []; }
    insertBefore(child, before) {
        child.parentNode = this;
        this.children.splice(this.children.indexOf(before), 0, child);
    }
    appendChild(child) {
        const siblings = child.parentNode.children;
        siblings.splice(siblings.indexOf(child), 1);
        child.parentNode = this;
        this.children.push(child);
    }
    toString() { return `<${this.name}>${this.children.map(c => c.data ?? String(c)).join('')}</${this.name}>`; }
}
function chapter(paragraphs) {
    let start = 0;
    const index = [];
    const elements = paragraphs.map(text => {
        const p = new Element('p');
        const node = new Text(text, p);
        p.children.push(node);
        index.push({ node, start });
        start += text.length;
        return p;
    });
    return { index, html: () => elements.join('') };
}
function restore(paragraphs, highlights) {
    const { index, html } = chapter(paragraphs);
    for (const h of highlights) {
        const offsets = resolveHighlightOffsets(index, h);
        if (offsets) wrapIndexedText(index, offsets.start, offsets.end, () => new Element(h.id));
    }
    let expected = 0;
    for (const { node, start } of index) {
        if (start !== expected) throw new Error('index out of step with the text');
        expected += node.length;
    }
    return html();
}
"""

# Records each save as [transport, scroll_percent]; tests settle the fetches themselves.
FAKE_PROGRESS_PAGE = """
const READER = { root: '' }, bookId = 'b', chapterIndex = 0, totalChapters = 1;
let scrollRestored = true, pinnedPercent = null, lastSavedProgress = null, inFlightSave = null;
let position = 0.1, beaconAccepts = true;
const sent = [], requests = [];
console.error = () => {};
const getScrollPercent = () => position;
const percentOf = body => JSON.parse(body).scroll_percent;
globalThis.Blob = class { constructor([body]) { this.body = body; } };
Object.defineProperty(globalThis, 'navigator', { value: { sendBeacon(url, blob) {
    if (beaconAccepts) sent.push(['beacon', percentOf(blob.body)]);
    return beaconAccepts;
} } });
globalThis.fetch = (url, { body, keepalive }) => {
    sent.push([keepalive ? 'keepalive' : 'fetch', percentOf(body)]);
    return new Promise((resolve, reject) => requests.push({ resolve, reject }));
};
const settled = () => new Promise(resolve => setTimeout(resolve));
const respond = async (i, ok = true, redirected = false) => { requests[i].resolve({ ok, redirected }); await settled(); };
const disconnect = async i => { requests[i].reject(new Error('offline')); await settled(); };
"""


def run_js(expression: str):
    source = SCRIPT.read_text(encoding="utf-8")
    functions = [re.search(rf"^function {name}\(.*?^}}", source, re.M | re.S).group(0) for name in FUNCTIONS]
    program = "\n".join([FAKE_DOM, FAKE_PROGRESS_PAGE, *functions,
                         f"Promise.resolve({expression}).then(r => console.log(JSON.stringify(r)))"])
    result = subprocess.run(["node", "-e", program], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def restore(paragraphs, highlights):
    return run_js(f"restore({json.dumps(paragraphs)}, {json.dumps(highlights)})")


def mark(name, start, end, text=""):
    return {"id": name, "start_offset": start, "end_offset": end, "text": text}


@pytest.mark.parametrize("paragraphs, highlights, expected", [
    (["hello world"], [mark("a", 6, 11)], "<p>hello <a>world</a></p>"),
    (["one", "two", "three"], [mark("a", 1, 8)], "<p>o<a>ne</a></p><p><a>two</a></p><p><a>th</a>ree</p>"),
    # Offsets count UTF-16 code units, as the browser selection that created them does.
    (["\U0001F600 smile"], [mark("a", 3, 8)], "<p>\U0001F600 <a>smile</a></p>"),
    # Unsorted, and touching end to start.
    (["abcdef"], [mark("a", 3, 6), mark("b", 0, 3)], "<p><b>abc</b><a>def</a></p>"),
    # The later of two overlapping highlights is innermost, so it receives the click.
    (["abcdef"], [mark("a", 0, 4), mark("b", 2, 6)], "<p><a>ab<b>cd</b></a><b>ef</b></p>"),
    (["abcdef"], [mark("a", 2, 4), mark("b", 0, 6)], "<p><b>ab</b><a><b>cd</b></a><b>ef</b></p>"),
])
def test_restores_marks_from_offsets(paragraphs, highlights, expected):
    assert restore(paragraphs, highlights) == expected


@pytest.mark.parametrize("highlight", [
    {"id": "a", "text": "needle"},
    mark("a", 900, 906, "needle"),
    {"id": "a", "start_offset": None, "end_offset": None, "text": "needle"},
])
def test_falls_back_to_text_search_without_usable_offsets(highlight):
    assert restore(["hay", "a needle"], [highlight]) == "<p>hay</p><p>a <a>needle</a></p>"


def test_missing_end_offset_uses_text_length():
    assert restore(["abcdef"], [{"id": "a", "start_offset": 1, "text": "bcd"}]) == "<p>a<a>bcd</a>ef</p>"


def test_unmatched_highlight_and_empty_chapter_are_left_alone():
    assert restore(["text"], [mark("a", 50, 60, "gone")]) == "<p>text</p>"
    assert restore([], [mark("a", 0, 3, "abc")]) == ""


@pytest.mark.parametrize("position, expected", [(5, None), (10, "a"), (25, "b"), (30, "c"), (999, "c")])
def test_scroll_spy_finds_section_at_position(position, expected):
    sections = [{"link": link, "top": top} for link, top in [("a", 10), ("b", 20), ("c", 30), ("tied", 30)]]
    assert run_js(f"findActiveSection({json.dumps(sections)}, {position})?.link ?? null") == expected


@pytest.mark.parametrize("steps, expected", [
    # The same position is sent once, whether its request is pending or done.
    ("saveProgress(); saveProgress(); await respond(0); saveProgress(); saveProgress(true)", [["fetch", 0.1]]),
    # Failures of any kind leave the position unsaved, so it can be retried.
    ("saveProgress(); await disconnect(0); saveProgress()", [["fetch", 0.1], ["fetch", 0.1]]),
    ("saveProgress(); await respond(0, false); saveProgress(true)", [["fetch", 0.1], ["beacon", 0.1]]),
    ("saveProgress(); await respond(0, true, true); saveProgress()", [["fetch", 0.1], ["fetch", 0.1]]),
    # A successful retry is remembered.
    ("saveProgress(); await disconnect(0); saveProgress(); await respond(1); saveProgress(true)",
     [["fetch", 0.1], ["fetch", 0.1]]),
    # Hiding the page can cancel a pending request: beacon it, once.
    ("saveProgress(); saveProgress(true); saveProgress(true)", [["fetch", 0.1], ["beacon", 0.1]]),
    ("saveProgress(); saveProgress(true); await disconnect(0); saveProgress(true)", [["fetch", 0.1], ["beacon", 0.1]]),
    ("beaconAccepts = false; saveProgress(true)", [["keepalive", 0.1]]),
    # A late response to an older save doesn't hide the newer position.
    ("saveProgress(); position = 0.2; saveProgress(); await respond(1); await respond(0); position = 0.1; saveProgress()",
     [["fetch", 0.1], ["fetch", 0.2], ["fetch", 0.1]]),
    # Scrolling back while a newer position is being saved still needs a save.
    ("saveProgress(); await respond(0); position = 0.2; saveProgress(); position = 0.1; saveProgress()",
     [["fetch", 0.1], ["fetch", 0.2], ["fetch", 0.1]]),
    # Never before the saved position is known, and while it is held, save that.
    ("scrollRestored = false; saveProgress(true)", []),
    ("position = 0; pinnedPercent = 0.5; saveProgress(true)", [["beacon", 0.5]]),
])
def test_progress_saves(steps, expected):
    assert run_js(f"(async () => {{ {steps}; return sent; }})()") == expected
