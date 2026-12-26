"""Runs reader-page.js functions in Node against minimal browser stand-ins."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "static" / "reader-page.js"
FUNCTIONS = ["findTextEntry", "wrapIndexedText", "resolveHighlightOffsets", "findActiveSection",
             "progressPayload", "saveProgress", "saveReopenedPage", "applyPinnedScroll",
             "pinScrollUntilSettled", "loadSavedProgress", "scrollSettled", "restoreScrollPosition",
             "trackScrollRatio", "keepPositionOnResize"]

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
const READER = { root: '', savedProgress: { chapter_index: 0, scroll_percent: 0.2 } }, bookId = 'b', chapterIndex = 0, totalChapters = 1;
let scrollRestored = true, pinnedPercent = null, lastSavedProgress = null, inFlightSave = null;
let position = 0.1, beaconAccepts = true, pinnedLayout = null;
const sent = [], requests = [];
console.error = () => {};
const getScrollPercent = () => position ?? main.scrollTop / (main.scrollHeight - main.clientHeight);
const percentOf = body => JSON.parse(body).scroll_percent;
globalThis.Blob = class { constructor([body]) { this.body = body; } };
Object.defineProperty(globalThis, 'navigator', { value: { sendBeacon(url, blob) {
    if (beaconAccepts) sent.push(['beacon', percentOf(blob.body)]);
    return beaconAccepts;
} } });
globalThis.fetch = (url, { method = 'GET', body, keepalive } = {}) => {
    if (method === 'GET') sent.push(['read']);
    else sent.push([keepalive ? 'keepalive' : 'fetch', percentOf(body)]);
    return new Promise((resolve, reject) => requests.push({ resolve, reject }));
};
const settled = () => new Promise(resolve => setTimeout(resolve));
const respond = async (i, ok = true, redirected = false, data = {}) => {
    requests[i].resolve({ ok, redirected, json: async () => data });
    await settled();
};
const disconnect = async i => { requests[i].reject(new Error('offline')); await settled(); };
"""


def run_js(expression: str, setup: str = ""):
    source = SCRIPT.read_text(encoding="utf-8")
    functions = [re.search(rf"^(?:async )?function {name}\(.*?^}}", source, re.M | re.S).group(0) for name in FUNCTIONS]
    program = "\n".join([FAKE_DOM, FAKE_PROGRESS_PAGE, setup, *functions,
                         f"Promise.resolve({expression}).then(r => {{ console.log(JSON.stringify(r)); process.exit(); }})"])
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


@pytest.mark.parametrize("persisted, expected", [
    # Another chapter was saved in the meantime, so the unchanged position is sent again.
    ("true", [["beacon", 0.1], ["fetch", 0.1]]),
    ("false", [["beacon", 0.1]]),
])
def test_page_restored_from_back_forward_cache_saves_its_position(persisted, expected):
    steps = f"saveProgress(true); saveReopenedPage({{ persisted: {persisted} }}); saveProgress()"
    assert run_js(f"(async () => {{ {steps}; return sent; }})()") == expected


# A chapter whose images are still loading, last saved at 20%.
OPENING_CHAPTER = """
position = null;
scrollRestored = false;
const listeners = {};
const main = {
    scrollTop: 0, scrollHeight: 1100, clientHeight: 100,
    scrollTo({ top }) { this.scrollTop = Math.min(top, this.scrollHeight - this.clientHeight); },
    addEventListener(type, f) { (listeners[type] ??= []).push(f); },
    removeEventListener(type, f) { listeners[type] = listeners[type].filter(g => g !== f); },
};
const emit = type => (listeners[type] ?? []).slice().forEach(f => f());
const scrollBy = delta => { main.scrollTop += delta; emit('scroll'); };
const resizers = new Set();
class ResizeObserver {
    constructor(f) { this.f = f; }
    observe() { resizers.add(this.f); }
    disconnect() { resizers.delete(this.f); }
}
const growTo = height => { main.scrollHeight = height; resizers.forEach(f => f()); emit('scroll'); };
const document = { getElementById: () => main, wasDiscarded: false };
let navigationType = 'navigate';
Object.defineProperty(globalThis, 'performance', { value: { getEntriesByType: () => [{ type: navigationType }] } });
const window = { location: { hash: '', search: '' } };
const updateReadingProgress = () => {};
let scrollRatio = null, resizing = false, frames = [];
const requestAnimationFrame = f => frames.push(f);
const nextFrame = () => frames.splice(0).forEach(f => f());
let load, land;
const pageLoaded = new Promise(resolve => { load = async () => { resolve(); await settled(); }; });
const linkJump = new Promise(resolve => { land = async () => { resolve(); await settled(); }; });
const highlightsReady = Promise.resolve();
"""


def open_chapter(steps: str, result: str):
    return run_js(f"(async () => {{ {steps}; return {result}; }})()", OPENING_CHAPTER)


def test_ordinary_navigation_restores_without_a_request():
    assert open_chapter("await restoreScrollPosition(linkJump)", "[main.scrollTop, sent, scrollRestored]") \
        == [200, [], True]


@pytest.mark.parametrize("setup", [
    "navigationType = 'reload'", "navigationType = 'back_forward'", "document.wasDiscarded = true",
])
def test_reload_and_reused_pages_restore_the_servers_position(setup):
    # The outgoing page's last save (70%) reached the server after this page was rendered.
    steps = f"{setup}; restoreScrollPosition(linkJump); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent, scrollRestored]") == [0, [["read"]], False]
    steps += "; await respond(0, true, false, { chapter_index: 0, scroll_percent: 0.7 }); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [700, [["read"], ["beacon", 0.7]]]


@pytest.mark.parametrize("failure", ["respond(0, false)", "disconnect(0)"])
def test_failed_position_request_falls_back_to_the_rendered_one(failure):
    steps = f"navigationType = 'reload'; restoreScrollPosition(linkJump); await {failure}"
    assert open_chapter(steps, "main.scrollTop") == 200


def test_position_is_held_through_taps_and_layout_changes():
    steps = """await restoreScrollPosition(linkJump);
        ['pointerdown', 'keydown', 'click'].forEach(emit); growTo(5100); growTo(10100)"""
    assert open_chapter(steps, "[main.scrollTop, resizers.size]") == [2000, 1]
    # Content outside the chapter (e.g. the search bar) can change the range too.
    steps += "; main.scrollHeight = 20100; emit('scroll')"
    assert open_chapter(steps, "[main.scrollTop, resizers.size]") == [4000, 1]
    assert open_chapter(steps + "; await load()", "[main.scrollTop, resizers.size, listeners.scroll.length]") \
        == [4000, 0, 0]


def test_scrolling_takes_over_the_held_position():
    steps = "await restoreScrollPosition(linkJump); growTo(2100); scrollBy(-100); growTo(4100); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [300, [["beacon", 0.075]]]


@pytest.mark.parametrize("link", ["hash = '#highlight-x'", "hash = '#section'", "search = '?search=word&si=2'"])
def test_links_to_a_spot_save_nothing_until_they_land(link):
    steps = f"window.location.{link}; restoreScrollPosition(linkJump)"
    for progress_step in ["saveProgress(true)", "await load(); saveProgress(true)",
                          "await land(); main.scrollTop = 150; saveProgress(true)"]:
        steps += "; " + progress_step
        assert open_chapter(steps, "sent") == []
    steps += "; main.scrollTop = 600; emit('scrollend'); await settled(); saveProgress(true)"
    assert open_chapter(steps, "sent") == [["beacon", 0.6]]


def test_resize_before_any_scroll_event_keeps_the_restored_position():
    steps = "await restoreScrollPosition(linkJump); keepPositionOnResize(); await load(); nextFrame(); nextFrame()"
    assert open_chapter(steps, "main.scrollTop") == 200


def test_resize_before_the_position_is_known_does_not_scroll_to_the_top():
    steps = "keepPositionOnResize(); main.scrollTop = 150; nextFrame(); nextFrame()"
    assert open_chapter(steps, "main.scrollTop") == 150


def test_resize_keeps_the_scrolled_ratio():
    steps = """main.scrollTop = 500; trackScrollRatio();
        keepPositionOnResize(); keepPositionOnResize(); // resize and orientation events both fire
        main.scrollHeight = 2100; main.scrollTop = 0; trackScrollRatio(); nextFrame(); nextFrame()"""
    assert open_chapter(steps, "[main.scrollTop, resizing]") == [1000, False]
