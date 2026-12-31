"""Runs reader-page.js functions in Node against minimal browser stand-ins."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "static" / "reader-page.js"
FUNCTIONS = ["findTextEntry", "wrapIndexedText", "resolveHighlightOffsets", "findActiveSection",
             "progressPayload", "saveProgress", "delayedSave", "saveLeftPage", "saveHiddenPage", "saveOpenedChapter", "getRangeOffsets", "createRangeFromOffsets", "getTextNodesInRange", "saveReopenedPage", "scrollToPercent",
             "loadSavedProgress", "isSavedHere",
             "overallPercentFor", "linksToSpot", "chapterFitsWindow", "waitUntilScrollable", "restoreScrollPosition",
             "trackScrollRatio", "keepPositionOnResize", "forgetKeyScroll", "scrollByKey",
             "setupTocScrollSpy", "collectSearchRuns", "highlightInChapter",
             "clearInChapterHighlights", "markCurrentMatch", "refreshSearchMatches",
             "lowercaseWithOffsets",
             "scrollToCurrentMatch", "jumpToAnchor", "scrollToAnchor",
             "performSearch", "restoreSearch", "decodeEscapes", "findAnchorTarget", "findAndGo",
             "loadHighlights", "keepSelection", "showEditedNote", "fetchHighlights", "newestHighlightAt", "addHighlightMarkListeners", "createHighlightInstant", "upsertLoadedHighlight", "findHighlightById",
             "removeHighlightLocally", "saveInlineNoteToServer", "normalizeHighlightTags"]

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
const READER = { root: '', chapterIndex: 0 }, bookId = 'b', chapterIndex = 0;
let totalChapters = 1;
globalThis.Node = { TEXT_NODE: 3 };
let changedHighlightIds = new Set();
let placedAt = null, readerMoved = false;
let scrollRestored = true, lastSavedProgress = null, inFlightSave = null, timesHidden = 0;
let position = 0.1, beaconAccepts = true;
const UNCACHED = { cache: 'no-store' };
let LIVE_TOC_SECTIONS = 1, activeInlineEditor = null, notesPending = false, highlightsReady = Promise.resolve();
const sectionWeights = null;
globalThis.document = { visibilityState: 'visible', getElementById: () => null };
const hide = () => { document.visibilityState = 'hidden'; saveHiddenPage(); };
const show = () => { document.visibilityState = 'visible'; saveHiddenPage(); };
const sent = [], requests = [];
console.error = () => {};
const getScrollPercent = () => position ?? main.scrollTop / Math.max(1, main.scrollHeight - main.clientHeight);
const percentOf = body => JSON.parse(body).scroll_percent;
globalThis.Blob = class { constructor([body]) { this.body = body; } };
Object.defineProperty(globalThis, 'navigator', { value: { sendBeacon(url, blob) {
    if (beaconAccepts) sent.push(['beacon', percentOf(blob.body)]);
    return beaconAccepts;
} } });
globalThis.fetch = (url, { method = 'GET', body, keepalive, cache } = {}) => {
    // Going back, a request that may be cached gets an old answer.
    if (method === 'GET') sent.push([cache === 'no-store' || url.includes('/search') ? 'read' : 'read from cache']);
    else sent.push([keepalive ? 'keepalive' : 'fetch', percentOf(body)]);
    return new Promise((resolve, reject) => requests.push({ resolve, reject }));
};
const settled = () => new Promise(resolve => setTimeout(resolve));
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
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
    # Fractions are dropped, as Range does, without shifting later highlights.
    (["abcdef"], [mark("a", 1.5, 3.5), mark("b", 4, 6)], "<p>a<a>bc</a>d<b>ef</b></p>"),
    (["abcdef"], [{"id": "a", "start_offset": 0.5, "text": "ab"}, mark("b", 2, 4)], "<p><a>ab</a><b>cd</b>ef</p>"),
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
    # Without beacons a pending keepalive request outlives the page, so it is sent once too,
    ("beaconAccepts = false; saveProgress(true); saveProgress(true)", [["keepalive", 0.1]]),
    # but not instead of a newer position, a failed one, or an ordinary request.
    ("beaconAccepts = false; saveProgress(true); position = 0.2; saveProgress(true)", [["keepalive", 0.1], ["keepalive", 0.2]]),
    ("beaconAccepts = false; saveProgress(true); await respond(0, false); saveProgress(true)",
     [["keepalive", 0.1], ["keepalive", 0.1]]),
    ("beaconAccepts = false; saveProgress(); saveProgress(true); saveProgress(true)", [["fetch", 0.1], ["keepalive", 0.1]]),
    # A late response to an older save doesn't hide the newer position.
    ("saveProgress(); position = 0.2; saveProgress(); await respond(1); await respond(0); position = 0.1; saveProgress()",
     [["fetch", 0.1], ["fetch", 0.2], ["fetch", 0.1]]),
    # Scrolling back while a newer position is being saved still needs a save.
    ("saveProgress(); await respond(0); position = 0.2; saveProgress(); position = 0.1; saveProgress()",
     [["fetch", 0.1], ["fetch", 0.2], ["fetch", 0.1]]),
    # Hiding the page sends its position. After that another tab may have a newer one,
    ("hide(); saveProgress(); position = 0.2; saveProgress(); saveLeftPage()", [["beacon", 0.1]]),
    # until the reader is back.
    ("hide(); show(); saveProgress(); position = 0.2; saveProgress()", [["beacon", 0.1], ["fetch", 0.2]]),
    ("hide(); show(); position = 0.2; hide()", [["beacon", 0.1], ["beacon", 0.2]]),
    ("saveLeftPage(); hide()", [["beacon", 0.1]]),  # following a link
    ("document.visibilityState = 'hidden'; saveProgress(); saveLeftPage(); show(); hide()", [["beacon", 0.1]]),  # opened hidden
    # Never before the saved position is known.
    ("scrollRestored = false; saveProgress(true)", []),
])
def test_progress_saves(steps, expected):
    assert run_js(f"(async () => {{ {steps}; return sent; }})()") == expected


@pytest.mark.parametrize("answer, expected", [
    ("respond(0)", [["fetch", 0.1]]),
    ("settled()", [["fetch", 0.1]]),  # still pending
    ("disconnect(0)", [["fetch", 0.1], ["fetch", 0.1]]),
    ("respond(0, false)", [["fetch", 0.1], ["fetch", 0.1]]),
])
def test_the_first_save_of_a_chapter_is_tried_again_if_it_fails(answer, expected):
    steps = f"""const wait = setTimeout, timers = {{}};
        globalThis.setTimeout = (f, ms) => ms ? timers[ms] = f : wait(f);
        saveOpenedChapter(); timers[200](); await {answer}; timers[2000]()"""
    assert run_js(f"(async () => {{ {steps}; return sent; }})()") == expected


def test_hiding_the_page_calls_off_the_saves_after_opening():
    # Late notes can change the percentage though the reader hasn't moved.
    steps = """const wait = setTimeout, timers = {};
        globalThis.setTimeout = (f, ms) => ms ? timers[ms] = f : wait(f);
        saveOpenedChapter(); timers[200](); hide(); position = 0.05; show(); timers[2000]()"""
    assert run_js(f"(async () => {{ {steps}; return sent; }})()") == [["fetch", 0.1], ["beacon", 0.1]]


@pytest.mark.parametrize("persisted, expected", [
    # Another chapter was saved in the meantime, so the unchanged position is sent again.
    ("true", [["beacon", 0.1], ["fetch", 0.1]]),
    ("false", [["beacon", 0.1]]),
])
def test_page_restored_from_back_forward_cache_saves_its_position(persisted, expected):
    steps = f"saveProgress(true); saveReopenedPage({{ persisted: {persisted} }}); saveProgress()"
    assert run_js(f"(async () => {{ {steps}; return sent; }})()") == expected


# A chapter still loading.
OPENING_CHAPTER = """
position = null;
scrollRestored = false;
const listeners = {};
const main = {
    style: {},
    scrollTop: 0, scrollHeight: 1100, clientHeight: 100,
    // Smooth scrolls only move in animate(), and any other scroll replaces them.
    scrollTo({ top, behavior }) {
        const target = Math.max(0, Math.min(top, this.scrollHeight - this.clientHeight));
        this.animation = behavior === 'smooth' ? target : null;
        if (behavior !== 'smooth') this.scrollTop = target;
    },
    addEventListener(type, f) { (listeners[type] ??= []).push(f); },
    removeEventListener(type, f) { listeners[type] = (listeners[type] ?? []).filter(g => g !== f); },
};
const emit = type => (listeners[type] ?? []).slice().forEach(f => f());
const animate = () => {
    if (main.animation !== null) main.scrollTop = main.animation;
    main.animation = null;
    emit('scroll');
};
const scrollBy = delta => { main.scrollTop += delta; emit('scroll'); };
const growTo = height => { main.scrollHeight = height; };
const document = { getElementById: () => main, visibilityState: 'visible' };
const window = {
    location: { hash: '', search: '', href: 'https://host/x/read/b%20k/0?search=a#s' },
    getSelection: () => ({}), addEventListener: (type, f) => main.addEventListener(type, f), removeEventListener: (type, f) => main.removeEventListener(type, f),
};
const updateReadingProgress = () => {};
let scrollRatio = null, resizing = false, frames = [];
const requestAnimationFrame = f => frames.push(f);
const nextFrame = () => frames.splice(0).forEach(f => f());
let load, land;
const pageLoaded = new Promise(resolve => { load = async () => { resolve(); await settled(); }; });
"""


def open_chapter(steps: str, result: str, chapters: int = 1):
    return run_js(f"(async () => {{ totalChapters = {chapters}; {steps}; return {result}; }})()", OPENING_CHAPTER)


def test_a_damaged_saved_position_does_not_block_saving():
    steps = """restoreScrollPosition(); await load();
        await respond(0, true, false, null); scrollBy(300); saveProgress(true)"""
    assert open_chapter(steps, "sent") == [["read"], ["beacon", 0.3]]


def test_a_chapter_opens_where_the_server_says_the_book_was_left():
    # Another page or device may save after this one was rendered, maybe only while its script
    # or images are loading, so the position is requested after that. Nothing is saved before.
    steps = "restoreScrollPosition(); await settled(); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent, scrollRestored]") == [0, [], False]
    steps += "; await load(); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent, scrollRestored]") == [0, [["read"]], False]
    steps += "; await respond(0, true, false, { chapter_index: 0, scroll_percent: 0.7 }); await wait(120); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [700, [["read"], ["beacon", 0.7]]]


def test_the_position_is_restored_as_soon_as_highlights_are_shown():
    steps = """let show; highlightsReady = new Promise(resolve => { show = resolve; });
        restoreScrollPosition(); await load(); await respond(0, true, false, { chapter_index: 0, scroll_percent: 0.4 })"""
    assert open_chapter(steps, "main.scrollTop") == 0
    assert open_chapter(f"{steps}; growTo(2100); show(); await settled()", "main.scrollTop") == 800
    # They aren't waited for long.
    assert open_chapter(f"{steps}; await wait(120)", "main.scrollTop") == 400


@pytest.mark.parametrize("scroll", [5, 15, 600])
def test_scrolling_does_not_cancel_the_requested_position(scroll):
    # Focusing a note's editor scrolls the page a little, which looks just like the reader doing it.
    steps = f"""restoreScrollPosition(); await load(); scrollBy({scroll}); await settled();
        saveProgress(true); await respond(0, true, false, {{ chapter_index: 0, scroll_percent: 0.4 }});
        saveProgress(true); await wait(120); saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [400, [["read"], ["beacon", 0.4]]]


@pytest.mark.parametrize("answer", ["disconnect(0)", "respond(0, true, false, { chapter_index: 1, scroll_percent: 0.7 })"])
def test_without_a_position_in_this_chapter_the_page_stays_where_it_is(answer):
    steps = f"""restoreScrollPosition(); await load(); scrollBy(300);
        await {answer}; saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [300, [["read"], ["beacon", 0.3]]]


@pytest.mark.parametrize("link", ["hash = '#highlight-x'", "hash = '#section'", "search = '?search=word'"])
def test_links_to_a_spot_ignore_the_saved_position(link):
    steps = f"window.location.{link}; restoreScrollPosition(); await settled(); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [0, []]
    assert open_chapter(f"{steps}; await load(); scrollBy(600); saveProgress(true)", "sent") == [["beacon", 0.6]]


@pytest.mark.parametrize("steps", [
    "{pick}; await load()",  # while images are loading: the position isn't even requested
    "await load(); {pick}; await {position}; await wait(120)",
    "await load(); await {position}; {pick}; await wait(120)",
])
def test_a_section_picked_while_loading_is_kept(steps):
    steps = steps.format(pick="window.location.hash = '#section'; scrollBy(700)",
                         position="respond(0, true, false, { chapter_index: 0, scroll_percent: 0.18 })")
    steps = f"highlightsReady = new Promise(() => {{}}); restoreScrollPosition(); await settled(); {steps}; saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent.at(-1)]") == [700, ["beacon", 0.7]]


def test_a_chapter_that_needs_its_notes_to_scroll_keeps_its_saved_position():
    steps = """notesPending = true; let showNotes; growTo(100);
        highlightsReady = new Promise(resolve => { showNotes = async () => {
            growTo(1100); notesPending = false; resolve(); await settled();
        }; });
        restoreScrollPosition(); await load();
        await respond(0, true, false, { chapter_index: %d, scroll_percent: 0.4 }); await wait(120); saveProgress(true)"""
    assert open_chapter(steps % 0, "sent") == [["read"]]
    assert open_chapter(f"{steps % 0}; await showNotes(); saveProgress(true)", "[main.scrollTop, sent]") \
        == [400, [["read"], ["beacon", 0.4]]]
    # Rotating the phone can make it scroll as well,
    rotated = f"{steps % 0}; growTo(300); emit('resize'); await settled()"
    assert open_chapter(rotated, "[main.scrollTop, scrollRestored]") == [80, True]
    # and from then on the reader decides.
    assert open_chapter(f"{rotated}; scrollBy(-35); await showNotes(); saveProgress(true)", "[main.scrollTop, sent.length, listeners]") \
        == [45, 2, {"resize": [], "scroll": []}]
    assert open_chapter(f"{steps % 0}; growTo(300); scrollBy(45); await showNotes()", "[main.scrollTop, scrollRestored]") == [45, True]
    # Not if it still fits, which would be saved as 0%.
    assert open_chapter(f"{steps % 0}; emit('resize'); await settled(); saveProgress(true)", "sent") == [["read"]]
    # Opening another chapter than the saved one is recorded without waiting.
    assert open_chapter(steps % 1, "sent") == [["read"], ["beacon", 0]]


def test_the_end_of_a_book_without_notes_is_saved_at_once():
    # Not only once the highlights arrive.
    steps = "highlightsReady = new Promise(() => {}); scrollRestored = true; scrollBy(1000); saveProgress()"
    assert open_chapter(steps, "sent") == [["fetch", 1]]


# The end of the chapter is reached while its notes, which double its height, are still to come.
LATE_NOTES = """notesPending = true; let showNotes;
    highlightsReady = new Promise(resolve => { showNotes = async (height = 2100) => {
        growTo(height); notesPending = false; resolve(); await settled();
    }; });
    scrollRestored = true; scrollBy(1000); saveProgress()"""


def test_the_end_of_a_book_is_not_saved_before_its_notes_are_shown():
    # That would mark the book completed for good.
    assert open_chapter(LATE_NOTES, "[getScrollPercent(), sent]") == [1, []]
    assert open_chapter(f"{LATE_NOTES}; await showNotes()", "sent") == [["fetch", 0.5]]
    assert open_chapter(f"{LATE_NOTES}; await showNotes(1100)", "sent") == [["fetch", 1]]


def test_leaving_the_end_of_a_book_before_its_notes_are_shown_saves_it():
    # There is no later chance to.
    assert open_chapter(f"{LATE_NOTES}; saveProgress(true)", "sent") == [["beacon", 1]]


@pytest.mark.parametrize("steps", ["hide(); await showNotes()", "hide(); await showNotes(); show(); await settled()",
                                   "hide(); show(); await showNotes()"])
def test_hiding_the_page_cancels_the_save_waiting_for_notes(steps):
    # Another tab may have saved since.
    assert open_chapter(f"{LATE_NOTES}; {steps}", "sent") == [["beacon", 1]]


@pytest.mark.parametrize("steps", ["hide(); await showNotes()", "hide(); show(); await showNotes()"])
def test_a_position_restored_late_is_not_sent_back_once_the_page_was_hidden(steps):
    steps = f"""{LATE_NOTES.split('scrollRestored = true')[0]} growTo(100);
        restoreScrollPosition(); await load(); await respond(0, true, false, {{ chapter_index: 0, scroll_percent: 0.7 }});
        await wait(120); {steps}; saveProgress(); saveLeftPage(); show(); saveProgress(); hide(); show()"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [1400, [["read"]]]
    assert open_chapter(f"{steps}; scrollBy(100); saveProgress()", "sent") == [["read"], ["fetch", 0.75]]


def test_other_positions_are_saved_while_notes_are_pending():
    # Stalled highlights may not hold up saving where the reader is.
    assert open_chapter(f"{LATE_NOTES}; scrollBy(-300); saveProgress()", "sent") == [["fetch", 0.7]]
    # Nor does the end of an earlier chapter complete the book.
    assert open_chapter(LATE_NOTES, "sent", chapters=2) == [["fetch", 1]]


# A chapter with sections "a" at the top and "b" 500px down, too many to measure on every scroll.
SECTIONS = """
        const observed = new Map(), captured = [];
        globalThis.ResizeObserver = class { constructor(f) { this.f = f; } observe(el) { observed.set(el, this.f); } };
        globalThis.MutationObserver = class { constructor(f) { this.f = f; } observe(el, options) { observed.set(options, this.f); } };
        const mutated = () => observed.forEach((f, options) => { if (options.childList && options.subtree) f(); });
        const restyled = attribute => observed.forEach((f, options) => {
            if (options.attributes && options.subtree && options.attributeFilter.includes(attribute)) f();
        });
        READER.chapterHref = 'c';
        const container = {}, content = {
            parentElement: container, addEventListener: (type, f, capture) => { document[`on${type}`] = f; if (capture) captured.push(type); },
        }, tops = { a: 0, b: 500 };
        let active;
        const anchors = {};
        let measured = 0;
        for (const id in tops) anchors[id] = { getClientRects: () => [{}], getBoundingClientRect: () => { measured++; return { top: tops[id] - main.scrollTop }; } };
        globalThis.getComputedStyle = el => ({ position: el.position ?? 'static', overflowY: el.overflowY ?? 'visible' });
        document.getElementById = id => ({ main, chapterContent: content, ...anchors })[id];
        document.querySelectorAll = () => ['a', 'b'].map(id => ({ id, href: `c#${id}` }));
        globalThis.tocLinkHref = link => link.href;
        globalThis.activateTOCLink = link => { active = link.id; };
        main.contains = () => true;
        main.getBoundingClientRect = () => ({ top: 0 });
        setupTocScrollSpy();
        const scrollTo = top => { main.scrollTop = top; emit('scroll'); nextFrame(); return active; }"""


def test_scroll_spy_follows_anchors_moved_by_search_results():
    steps = f"""{SECTIONS};
        const seen = [scrollTo(400), scrollTo(480)];
        tops.b += 300; observed.get(container)(); // the search panel opens above the chapter
        seen.push(scrollTo(490), scrollTo(780))"""
    assert open_chapter(steps, "seen") == ["a", "b", "a", "b"]


@pytest.mark.parametrize("attribute", ["class", "style"])
def test_scroll_spy_follows_anchors_moved_by_classes_and_styles(attribute):
    # E.g. typography, another paragraph read aloud, or a note opened, or growing while typing in
    # a box of fixed height: nothing is resized.
    steps = f"""{SECTIONS}; const seen = [scrollTo(400), scrollTo(480)]; tops.b += 100; measured = 0;
        for (let i = 0; i < 50; i++) restyled('{attribute}');
        const scheduled = frames.length; seen.push(scrollTo(490), scrollTo(580), scrollTo(470))"""
    # Measured once, by the next scroll, however many there were.
    assert open_chapter(steps, "[seen, scheduled, measured, frames.length]") == [["a", "b", "a", "b", "a"], 0, 2, 0]


def test_scroll_spy_follows_anchors_moved_by_notes_in_a_box():
    # Late highlights bring a note above "b", in a box of fixed height: nothing is resized.
    steps = f"""{SECTIONS}; const seen = [scrollTo(400), scrollTo(480)]; tops.b += 100; mutated();
        const scheduled = frames.length; nextFrame(); seen.push(active, scrollTo(490), scrollTo(580))"""
    assert open_chapter(steps, "[seen, scheduled, frames.length]") == [["a", "b", "a", "a", "b"], 1, 0]


@pytest.mark.parametrize("event", ["load", "error", "loadedmetadata"])
def test_scroll_spy_follows_anchors_moved_by_images_in_a_box(event):
    # An image above "b" arrives in a box of fixed height: nothing is resized.
    steps = f"""{SECTIONS}; const seen = [scrollTo(400), scrollTo(480)]; tops.b += 689; document.on{event}();
        const scheduled = frames.length; nextFrame(); seen.push(active, scrollTo(500), scrollTo(1180))"""
    assert open_chapter(steps, "[seen, captured.includes('%s'), scheduled, frames.length]" % event) \
        == [["a", "b", "a", "a", "b"], True, 1, 0]


@pytest.mark.parametrize("overflow", ["auto", "scroll", "hidden"])
def test_scroll_spy_follows_anchors_in_a_box_that_scrolls(overflow):
    # Scrolling the box moves "b" up.
    steps = f"""{SECTIONS}; anchors.b.parentElement = {{ overflowY: '{overflow}', scrollHeight: 900, clientHeight: 300 }};
        const seen = [scrollTo(400)]; tops.b -= 180; seen.push(scrollTo(310), scrollTo(290))"""
    assert open_chapter(steps, "seen") == ["a", "b", "a"]


@pytest.mark.parametrize("position", ["sticky", "-webkit-sticky", "fixed"])
@pytest.mark.parametrize("pinned", ["anchors.b", "(anchors.b.parentElement = {})"])
def test_scroll_spy_follows_pinned_headings(pinned, position):
    # Going up from the end, "b" was last measured while pinned at 900px and moves along.
    steps = f"""{SECTIONS}; {pinned}.position = '{position}'; const seen = [];
        for (const top of [900, 600, 480]) {{ tops.b = Math.max(500, top); seen.push(scrollTo(top)); }}
        seen.push(scrollTo(400))"""
    assert open_chapter(steps, "seen") == ["b", "b", "b", "a"]


def test_scrolling_past_ordinary_headings_measures_them_once():
    # Nor does a wrapper that clips but has nothing to scroll matter.
    steps = f"{SECTIONS}; anchors.a.position = 'relative'; anchors.a.parentElement = {{ overflowY: 'hidden', scrollHeight: 9, clientHeight: 9 }}; const seen = [900, 600, 400, 480].map(scrollTo)"
    assert open_chapter(steps, "[seen, measured]") == [["b", "b", "a", "b"], 2]


def test_a_few_headings_are_measured_on_every_scroll():
    # So whatever moves them needs no event.
    steps = f"{SECTIONS}; LIVE_TOC_SECTIONS = 2; const seen = [scrollTo(400), scrollTo(480)]; tops.b += 689; seen.push(scrollTo(500), scrollTo(1180))"
    assert open_chapter(steps, "[seen, measured]") == [["a", "b", "a", "b"], 8]


@pytest.mark.parametrize("nested", ["", "anchors.a.parentElement = anchors.b;"])  # "b" was already looked at as "a"'s parent
def test_scroll_spy_never_keeps_the_offset_of_an_anchor_without_a_box(nested):
    # E.g. display: contents. It measures as the window's top wherever the page is scrolled to.
    steps = f"""{SECTIONS}; {nested} anchors.b.getClientRects = () => []; main.getBoundingClientRect = () => ({{ top: 50 }});
        anchors.a.getBoundingClientRect = () => ({{ top: 60 - main.scrollTop }}); tops.b = 0;
        const seen = []; for (const top of [500, 400, 20]) {{ tops.b = top; seen.push(scrollTo(top)); }}"""
    assert open_chapter(steps, "seen") == ["b", "b", "a"]


def test_headings_pinned_at_the_same_spot_pick_the_first_in_the_toc():
    # Listed as "a", "b" but the other way round in the chapter.
    steps = f"""{SECTIONS}; anchors.a.position = anchors.b.position = 'sticky';
        const seen = [0, 700].map(top => {{ tops.a = Math.max(500, top); tops.b = Math.max(0, top); return scrollTo(top); }})"""
    assert open_chapter(steps, "seen") == ["b", "a"]


@pytest.mark.parametrize("scrolled_first", [False, True])
def test_scroll_spy_follows_anchors_moved_by_opening_details(scrolled_first):
    # Opening one below "b" closes an equally tall one above it: nothing is resized. The
    # event comes after the change, maybe only after a scroll. It doesn't bubble.
    scroll, toggle = "seen.push(scrollTo(400))", "document.ontoggle(); nextFrame(); seen.push(active)"
    steps = f"""{SECTIONS}; const seen = [scrollTo(400), scrollTo(480), scrollTo(400)]; tops.b -= 100;
        {"; ".join([scroll, toggle] if scrolled_first else [toggle, scroll])}"""
    assert open_chapter(steps, "[seen, captured.includes('toggle'), frames.length]") \
        == [["a", "b", "a", "a" if scrolled_first else "b", "b"], True, 0]


def test_scroll_spy_checks_again_after_a_resize_that_also_scrolled():
    # A note above "b" is removed at the end of the chapter. The browser scrolls up and runs
    # that frame before it reports the resize.
    steps = f"""{SECTIONS}; const seen = [scrollTo(480)];
        tops.b -= 100; seen.push(scrollTo(380));
        observed.get(container)(); observed.get(content)(); const scheduled = frames.length;
        nextFrame(); seen.push(active)"""
    assert open_chapter(steps, "[seen, scheduled, frames.length]") == [["b", "a", "b"], 1, 0]


def test_resizes_before_any_scroll_do_not_measure_sections():
    steps = f"{SECTIONS}; observed.get(content)(); const scheduled = frames.length; nextFrame()"
    assert open_chapter(steps, "[scheduled, active ?? null]") == [0, None]


def test_resize_before_any_scroll_event_keeps_the_restored_position():
    steps = """restoreScrollPosition(); await load(); await respond(0, true, false, { chapter_index: 0, scroll_percent: 0.2 });
        keepPositionOnResize(); main.scrollTop = 0; nextFrame(); nextFrame()"""
    assert open_chapter(steps, "main.scrollTop") == 200


def test_resize_before_the_position_is_known_does_not_scroll_to_the_top():
    steps = "keepPositionOnResize(); main.scrollTop = 150; nextFrame(); nextFrame()"
    assert open_chapter(steps, "main.scrollTop") == 150


def test_resize_keeps_the_scrolled_ratio():
    steps = """main.scrollTop = 500; trackScrollRatio();
        keepPositionOnResize(); keepPositionOnResize(); // resize and orientation events both fire
        main.scrollHeight = 2100; main.scrollTop = 0; trackScrollRatio(); nextFrame(); nextFrame()"""
    assert open_chapter(steps, "[main.scrollTop, resizing]") == [1000, False]


def test_temporary_end_of_a_loading_chapter_is_not_saved():
    # Reaching 100% marks the book completed for good.
    steps = """main.scrollHeight = 300; restoreScrollPosition(); await settled();
        scrollBy(200); saveProgress(); saveProgress(true)"""
    assert open_chapter(steps, "[getScrollPercent(), sent]") == [1, []]
    steps += "; growTo(2100); await load(); await respond(0, true, false, { chapter_index: 0, scroll_percent: 0 }); saveProgress()"
    assert open_chapter(steps, "sent") == [["read"], ["fetch", 0.1]]


# `tree` nests [name, ...children]; strings are text nodes.
SEARCHED_CHAPTER = """
Text.prototype.nodeType = 3;
Element.prototype.nodeType = 1;
for (const type of [Text, Element]) {
    Object.defineProperty(type.prototype, 'parentElement', { get() { return this.parentNode; } });
}
Element.prototype.matches = function (selectors) { return selectors.split(', ').includes(this.name); };
const build = tree => {
    if (typeof tree === 'string') return new Text(tree, null);
    const element = new Element(tree[0]);
    element.children = tree.slice(1).map(build);
    element.children.forEach(child => { child.parentNode = element; });
    return element;
};
const Node = { TEXT_NODE: 3 };
const NodeFilter = { SHOW_TEXT: 4, SHOW_ELEMENT: 1, FILTER_ACCEPT: 1, FILTER_REJECT: 2, FILTER_SKIP: 3 };
let content, useHighlightAPI = true;
const everything = (element = content) => element.children.flatMap(c => [c, ...(c.children ? everything(c) : [])]);
const document = {
    getElementById: () => content,
    createTreeWalker(root, show, { acceptNode }) {
        const visit = element => element.children.flatMap(child => {
            const verdict = acceptNode(child);
            return [...(verdict === 1 ? [child] : []), ...(verdict !== 2 && child.children ? visit(child) : [])];
        });
        const nodes = visit(root);
        return { nextNode: () => nodes.shift() ?? null };
    },
    createRange: () => ({
        setStart(node, offset) { this.start = [node, offset]; },
        setEnd(node, offset) { this.end = [node, offset]; },
        toString() {
            const nodes = everything();
            return nodes.slice(nodes.indexOf(this.start[0]), nodes.indexOf(this.end[0]) + 1).filter(n => n.data).map(n =>
                n.data.slice(n === this.start[0] ? this.start[1] : 0, n === this.end[0] ? this.end[1] : undefined)).join('');
        },
    }),
    createElement: () => Object.assign(new Element('i'), { dataset: {}, classList: { add() {}, remove() {} } }),
    querySelectorAll(selector) {
        const match = selector.match(/data-match="(\\d+)"/);
        return match ? everything().filter(n => n.dataset && String(n.dataset.match) === match[1]) : [];
    },
};
const marked = new Map();
globalThis.CSS = { highlights: marked };
class Highlight { constructor(...ranges) { this.ranges = ranges; } }
let searchRanges = [], flatResults = [], searchCurrentIndex = 0, crossChapterResults = null;
const found = () => searchRanges.map(String);
"""


def search_chapter(tree, query, result="found()", setup=""):
    steps = f"content = build({json.dumps(tree)}); {setup}; highlightInChapter({json.dumps(query)})"
    return run_js(f"(() => {{ {steps}; return {result}; }})()", SEARCHED_CHAPTER)


MARK = "mark[data-highlight-id]"


@pytest.mark.parametrize("tree", [
    ["p", "a silver oak tree"],
    ["p", "a ", [MARK, "Silver"], " oak tree"],
    ["p", "a si", [MARK, "lver"], [MARK, " o"], "ak tree"],
    ["p", "a ", [MARK, "sil", [MARK, "ver"]], " oak tree"],
])
def test_search_matches_across_saved_highlights(tree):
    assert [m.lower() for m in search_chapter(tree, "silver oak")] == ["silver oak"]


def test_search_ignores_note_text_between_matched_words():
    tree = ["article", [MARK, "silver"], [".inline-note", ["div", "silver oak"]], " oak"]
    # One match, found around the note rather than in it.
    assert search_chapter(tree, "silver oak", "searchRanges.map(r => [r.start[0].data, r.end[0].data])") \
        == [["silver", " oak"]]


@pytest.mark.parametrize("tree", [
    ["article", ["p", "silver "], ["p", "oak"]],
    ["p", "silver ", ["br"], "oak"],
    ["p", ["b", "silver "], "oak"],
    ["p", "silver ", ["mark.highlight", "oak"]],  # the book's own, not a saved highlight
])
def test_search_does_not_join_separate_elements(tree):
    assert search_chapter(tree, "silver oak") == []


def test_search_keeps_every_match_in_order():
    tree = ["article", ["p", "oak ", [MARK, "oa"], "k oak"], ["p", "no"], ["p", "oakoak"]]
    assert search_chapter(tree, "oak", "searchRanges.length") == 5


def test_search_without_the_highlight_api_wraps_split_matches():
    tree = ["p", "oak ", [MARK, "silver"], " oak and silver oak"]
    setup = "useHighlightAPI = false; flatResults = [0, 1].map(localIndex => ({ chapterIndex, localIndex }))"
    assert search_chapter(tree, "silver oak", "content.toString()", setup) \
        == f"<p>oak <{MARK}><i>silver</i></{MARK}><i> oak</i> and <i>silver oak</i></p>"
    result = "[1, 0].map(i => { searchCurrentIndex = i; return markCurrentMatch().children[0].data; })"
    assert search_chapter(tree, "silver oak", result, setup) == ["silver oak", "silver"]


def test_matches_found_before_highlights_load_are_refreshed():
    result = """(crossChapterResults = { query: 'silver oak' }, flatResults = [{ chapterIndex, localIndex: 0 }],
        content = build(['p', 'a ', ['mark[data-highlight-id]', 'silver'], ' oak']), refreshSearchMatches(),
        [found(), marked.get('search-current').ranges.map(String)])"""
    assert search_chapter(["p", "a silver oak"], "silver oak", result) == [["silver oak"], ["silver oak"]]


@pytest.mark.parametrize("tree, query, expected", [
    # Lowercasing these changes their length, which must not shift or drop later matches.
    (["p", [MARK, "\u0130stanbul"], " \u0130\u0130\u0130 oak, OAK"], "oak", ["oak", "OAK"]),
    (["p", "\u0130\u0130", [MARK, "oak"]], "oak", ["oak"]),
    (["p", "in \u0130stanbul"], "\u0130stanbul", ["\u0130stanbul"]),
    (["p", "\U0001F600 Stra\u00dfe \U0001F600"], "stra\u00dfe \U0001F600", ["Stra\u00dfe \U0001F600"]),
    # Punctuation is literal.
    (["p", "a.b axb a", [MARK, ".B"]], "a.b", ["a.b", "a.B"]),
    (["p", r"x (1+1)*[2]{3}|^$?\/- y"], r"(1+1)*[2]{3}|^$?\/-", [r"(1+1)*[2]{3}|^$?\/-"]),
])
def test_search_is_literal_and_case_insensitive_on_the_original_text(tree, query, expected):
    assert search_chapter(tree, query) == expected


@pytest.mark.parametrize("tree, query, expected", [
    # Micro sign and Greek mu look alike but lowercase differently; long s is not s.
    (["p", "5 \u00b5m, 6 \u03bcm"], "\u03bcm", ["\u03bcm"]),
    (["p", "\u017fo so"], "so", ["so"]),
    # These do lowercase to the same letter.
    (["p", "5 \u212a, 6 K, 7 k"], " k", [" \u212a", " K", " k"]),
    # \u0130 lowercases to an i and a combining dot, so its first half can end a match.
    (["p", "a\u0130 ai"], "ai", ["a\u0130", "ai"]),
])
def test_search_finds_the_same_occurrences_as_the_server(library_search, tree, query, expected):
    matches = search_chapter(tree, query)
    assert matches == expected
    assert len(matches) == library_search("".join(tree[1:]), query)


@pytest.fixture
def library_search(monkeypatch, tmp_path):
    """Number of matches the server's search reports for a one-chapter book."""
    import asyncio

    import server
    from tests.test_server_perf import make_book

    def count(text, query):
        make_book(tmp_path / "lib_data", [text])
        return asyncio.run(server.search_book("lib_data", query))["total"]

    monkeypatch.setattr(server, "BOOKS_DIR", str(tmp_path))
    server.load_book_cached.cache_clear()
    yield count
    server.load_book_cached.cache_clear()


def test_search_without_the_highlight_api_scrolls_natively():
    # Native scrolling also reveals matches clipped by a code listing's own scroll area.
    steps = """globalThis.useHighlightAPI = false;
        const calls = [];
        globalThis.markCurrentMatch = () => ({
            getBoundingClientRect: () => ({ top: 500, height: 20 }),
            scrollIntoView: options => calls.push(options),
        });
        scrollToCurrentMatch()"""
    assert open_chapter(steps, "calls") == [{"behavior": "smooth", "block": "center"}]


@pytest.mark.parametrize("hash_", ["#caf%C3%A9", "#100%", "#a%20b", "#section"])
def test_picking_a_section_finds_encoded_and_oddly_named_anchors(hash_):
    # The section is 600px down, plus a margin.
    steps = f"""window.location.hash = '{hash_}'; globalThis.updateActiveTOCItem = () => {{}};
        main.getBoundingClientRect = () => ({{ top: 0 }});
        const section = {{ style: {{}}, getBoundingClientRect: () => ({{ top: 620 - main.scrollTop }}) }};
        document.getElementById = id => ({{ section, 'café': section, '100%': section, 'a%20b': section, main }})[id] ?? null;
        jumpToAnchor(); await wait(120); animate()"""
    assert open_chapter(steps, "main.scrollTop") == 600


@pytest.mark.parametrize("text, expected", [
    ("caf%C3%A9 %27", "café '"), ("100%", "100%"), ("100%25", "100%"),
    ("%E9 caf%C3%A9%", "%E9 café%"),  # malformed escapes don't spoil the others
])
def test_decoding_escapes(text, expected):
    assert run_js(f"decodeEscapes({json.dumps(text)})") == expected


@pytest.mark.parametrize("href, anchor", [
    ("ch%C3%A9.html#caf%C3%A9", "#caf%C3%A9"), ("ch%C3%A9.html#100%", "#100%"),
])
def test_picking_the_current_section_again_jumps_again(href, anchor):
    # Like a browser: the hash reads back encoded, and only a change fires hashchange.
    steps = f"""
        let hash = '', jumps = [];
        globalThis.spineMap = {{ 'ché.html': 0 }};
        globalThis.window = {{ innerWidth: 1000, location: {{
            get hash() {{ return hash; }},
            set hash(value) {{
                const next = '#' + value.replace(/[^ -~]/g, encodeURIComponent);
                if (next !== hash) jumps.push('changed');
                hash = next;
            }},
        }} }};
        jumpToAnchor = () => jumps.push('again');
        findAndGo('{href}'); findAndGo('{href}')"""
    assert run_js(f"(async () => {{ {steps}; return [hash, jumps]; }})()") == [anchor, ["changed", "again"]]


# `listed` answers the request for the chapter's highlights.
HIGHLIGHTS = """
    globalThis.loadedHighlights = []; globalThis.crossChapterResults = null;
    const marks = [], suggest = [], metadata = {};
    let shown = null, draft = null; // the text of the note on the page, and in its editor if that is open
    const textarea = { get value() { return draft; }, set value(text) { draft = text; } };
    document.querySelector = () => shown === null && draft === null ? null : {
        classList: { contains: () => draft !== null }, querySelector: part => part.endsWith('textarea') ? textarea : { textContent: shown ?? '' },
    };
    globalThis.autoGrowTextarea = () => {};
    globalThis.updateInlineNote = (id, note) => { shown = note.trim() ? note : null; };
    globalThis.applyHighlightsToDOM = highlights => marks.push(...highlights.map(h => [h.id, h.note, h.tags]));
    globalThis.updateHighlightMarkMetadata = ({ id, note }) => { metadata[id] = note; };
    globalThis.renderBulkTagSuggestions = () => suggest.push(loadedHighlights.length);
    const listed = (...highlights) => respond(0, true, false, { highlights })"""


def test_highlights_are_requested_after_load():
    # They may be edited, made or deleted elsewhere until then, and editing an old note undoes that.
    steps = f"{HIGHLIGHTS}; loadHighlights(); await settled(); const early = [...sent]; await load()"
    assert open_chapter(steps, "[early, sent, marks]") == [[], [["read"]], []]
    assert open_chapter(f"{steps}; await listed({{ id: 'a', note: 'new', tags: [' X '] }}, {{ id: 'b', note: null }})", "[marks, suggest]") \
        == [[["a", "new", ["x"]], ["b", "", []]], [2]]


def test_position_and_highlights_are_requested_together():
    steps = f"{HIGHLIGHTS}; highlightsReady = loadHighlights(); restoreScrollPosition(); await load()"
    assert open_chapter(steps, "sent") == [["read"], ["read"]]


@pytest.mark.parametrize("failure", ["disconnect(0)", "respond(0, false)", "timeOut()"])
def test_highlights_are_requested_once_more_if_that_fails_or_stalls(failure):
    steps = f"""{HIGHLIGHTS}; const wait = setTimeout, answer = globalThis.fetch;
        let timeOut; globalThis.setTimeout = (f, ms) => ms === 5000 ? (timeOut = async () => {{ f(); await settled(); }}) : wait(f, ms);
        globalThis.fetch = (url, options) => new Promise((resolve, reject) => {{
            options.signal.addEventListener('abort', () => reject(new Error('aborted')));
            answer(url, options).then(resolve, reject);
        }});
        loadHighlights(); await load(); await {failure}"""
    assert open_chapter(steps, "[sent, marks]") == [[["read"], ["read"]], []]
    # However long that takes, as it isn't given up on.
    assert open_chapter(f"{steps}; await timeOut(); await respond(1, true, false, {{ highlights: [{{ id: 'late' }}] }})", "marks") \
        == [["late", "", []]]
    assert open_chapter(f"{steps}; await disconnect(1)", "[sent.length, marks]") == [2, []]


# `create` makes a highlight, which `created` confirms as the nth request; `asked` answers the nth
# request for all of them.
MAKING_HIGHLIGHTS = f"""{HIGHLIGHTS};
    const old = {{ id: 'old' }}, made = {{ id: 'made', note: '' }};
    Object.assign(globalThis, {{
        currentSelection: {{ range: {{}}, text: 'made' }}, chapterHref: '', lastHighlightId: null,
        getRangeOffsets: () => null, showUndoToast() {{}}, hideUndoToast() {{}}, applyHighlightToRange: (range, id) => marks.push([id]),
    }});
    window.getSelection = () => ({{ removeAllRanges() {{}} }});
    const create = () => createHighlightInstant({{}});
    const created = n => respond(n, true, false, {{ success: true, highlight: made }});
    const noted = (n, note) => respond(n, true, false, {{ success: true, highlight: {{ ...made, note }} }});
    const asked = (n, ...highlights) => respond(n, true, false, {{ highlights }});
    const note = () => findHighlightById('made')?.note"""


@pytest.mark.parametrize("answers", [
    "await created(1); await asked(0, old, made)",
    "await created(1); await asked(0, old)",  # from before it was made
    "await asked(0, old, made); await created(1)",
])
def test_a_highlight_made_while_loading_is_shown_once(answers):
    steps = f"{MAKING_HIGHLIGHTS}; loadHighlights(); await load(); create(); {answers}"
    assert open_chapter(steps, "[marks.map(m => m[0]).sort(), loadedHighlights.map(h => h.id), sent.length]") \
        == [["made", "old"], ["old", "made"], 2]


# "made" is created (request 0) before load and its note is saved around the request for all.
@pytest.mark.parametrize("answers, seen", [
    # Its save is confirmed after the list that has it, or that is from before it.
    ("saveInlineNoteToServer('made', 'n'); await load(); await asked(2, { ...made, note: 'n' }); seen.push(note()); await noted(1, 'n')", ["n"]),
    ("saveInlineNoteToServer('made', 'n'); await load(); await asked(2, made); seen.push(note()); await noted(1, 'n')", [""]),
    # Confirmed first: the list may be from before that,
    ("await load(); saveInlineNoteToServer('made', 'n'); await noted(2, 'n'); await asked(1, made); seen.push(note())", ["n"]),
    ("await load(); saveInlineNoteToServer('made', 'n'); await noted(2, 'n'); await asked(1); seen.push(note())", ["n"]),
    # unless it was already asked for.
    ("saveInlineNoteToServer('made', 'old'); await noted(1, 'old'); await load(); await asked(2, { ...made, note: 'n' }); seen.push(note())", ["n"]),
])
def test_a_note_saved_while_highlights_load_is_kept(answers, seen):
    # Editing it again starts from this note, and closing the editor saves that.
    steps = f"{MAKING_HIGHLIGHTS}; const seen = []; loadHighlights(); create(); await created(0); {answers}"
    assert open_chapter(steps, "[seen, note(), metadata.made, marks]") == [seen, "n", "n", [["made"]]]


@pytest.mark.parametrize("saved, page, listed, expected", [
    # Added, changed, removed elsewhere. `page` and `expected` are the shown note and the open editor's text.
    ("", [None, None], "new", ["new", None]),
    ("old", ["old", None], "new", ["new", None]),
    ("old", ["old", None], "", [None, None]),
    ("old", ["old", None], "old", ["old", None]),
    # The same in an open editor that has nothing unsaved, as closing it saves its text.
    ("", [None, ""], "new", [None, "new"]),
    ("old", ["old", "old"], "new", ["old", "new"]),
    ("old", ["old", "old"], "", ["old", ""]),
    # Drafts stay, and closed notes whose save, or removal, is still to be confirmed.
    ("old", ["old", "old, draft"], "new", ["old", "old, draft"]),
    ("", [None, "draft"], "new", [None, "draft"]),
    ("old", ["mine", None], "new", ["mine", None]),
    ("old", ["mine", None], "old", ["mine", None]),
    ("", ["mine", None], "", ["mine", None]),
    ("old", [None, None], "new", [None, None]),
])
def test_notes_edited_elsewhere_while_highlights_load_are_shown(saved, page, listed, expected):
    steps = f"""{MAKING_HIGHLIGHTS}; loadHighlights(); create(); await created(0);
        saveInlineNoteToServer('made', {json.dumps(saved)}); await noted(1, {json.dumps(saved)}); [shown, draft] = {json.dumps(page)};
        await load(); await asked(2, {{ ...made, note: {json.dumps(listed)} }})"""
    assert open_chapter(steps, "[[shown, draft], note(), sent.length]") == [expected, listed, 3]


def test_loaded_highlights_keep_the_servers_order():
    # "later" was made elsewhere over "made": clicking both must pick it, e.g. to delete.
    steps = f"""{MAKING_HIGHLIGHTS}; loadHighlights(); create(); await created(0); await load();
        await asked(1, old, made, {{ id: 'later' }})"""
    assert open_chapter(steps, "loadedHighlights.map(h => h.id)") == ["old", "made", "later"]


def test_a_highlight_deleted_elsewhere_while_highlights_load_is_removed():
    # It could still be edited, but no longer saved.
    steps = f"""{MAKING_HIGHLIGHTS}; const removed = []; Object.assign(globalThis, {{
            removeInlineNote() {{}}, unwrapHighlightMarks: id => removed.push(id),
            selectedHighlightIds: new Set(), currentHighlightId: null, updateBulkHighlightToolbar() {{}} }});
        loadHighlights(); create(); await created(0); await load(); await asked(1, old)"""
    assert open_chapter(steps, "[loadedHighlights.map(h => h.id), removed]") == [["old"], ["made"]]


def test_fetched_highlights_are_shown_whatever_changed_meanwhile():
    # And without another request, which could fail.
    steps = f"{MAKING_HIGHLIGHTS}; loadHighlights(); await load(); create(); await created(1); await asked(0, {{ id: 'old', note: 'long' }})"
    assert open_chapter(steps, "[marks, sent.length]") == [[["made"], ["old", "long", []]], 2]


# "one two" and "three" are two text nodes; highlights are given as [start, end] in "one twothree".
# `joined` also merges and splits all text again, as refreshing search matches in spans does.
@pytest.mark.parametrize("joined", [False, True])
@pytest.mark.parametrize("ends, highlights, selected", [
    ([[0, 0], [0, 7]], [[0, 3]], [["one", 0], [" two", 4]]),  # from its start, past the highlight
    ([[0, 7], [0, 0]], [[0, 3]], [[" two", 4], ["one", 0]]),  # dragged backwards
    ([[0, 1], [1, 4]], [[2, 9]], [["on", 1], ["ree", 2]]),
    ([[0, 5], [1, 5]], [[0, 7], [4, 6], [7, 12]], [["tw", 1], ["three", 5]]),  # overlapping ones
    ([[1, 0], [1, 5]], [[0, 7], [7, 12]], [["three", 0], ["three", 5]]),  # not from the end of "one two"
])
def test_highlights_shown_while_selecting_do_not_change_the_selection(ends, highlights, selected, joined):
    steps = f"""let {{ index }} = chapter(['one two', 'three']); let set = null;
        index.forEach(({{ node }}) => {{ node.nodeType = 3; }});
        const [anchor, focus] = {json.dumps(ends)}.map(([i, offset]) => [index[i].node, offset]);
        const selection = {{ anchorNode: anchor[0], anchorOffset: anchor[1], focusNode: focus[0], focusOffset: focus[1],
            setBaseAndExtent: (a, i, f, j) => {{ set = [[a.data, i], [f.data, j]]; }} }};
        globalThis.window = {{ getSelection: () => selection }};
        globalThis.buildTextIndex = () => index;
        keepSelection(() => {{
            for (const [start, end] of {json.dumps(highlights)}) wrapIndexedText(index, start, end, () => new Element('i'));
            if ({json.dumps(joined)}) index = index.map(({{ node, start }}) => ({{ node: new Text(node.data, null), start }}));
            Object.assign(selection, {{ anchorNode: {{}}, anchorOffset: 0, focusNode: {{}}, focusOffset: 0 }}); // moved out of their nodes
        }})"""
    assert run_js(f"(() => {{ {steps}; return set; }})()") == selected


@pytest.mark.parametrize("node", ["null", "{ nodeType: 1 }", "{ nodeType: 3 }"])
def test_selections_outside_the_text_are_left_alone(node):
    # None, e.g. in an open note's editor, or in a shown note.
    steps = f"""let changed = 0; const node = {node}; globalThis.buildTextIndex = () => [];
        globalThis.window = {{ getSelection: () => ({{ anchorNode: node, anchorOffset: 1, focusNode: node, focusOffset: 1 }}) }};
        keepSelection(() => {{ changed++; }})"""
    assert run_js(f"(() => {{ {steps}; return changed; }})()") == 1


def test_a_late_confirmation_of_a_highlight_does_not_undo_its_note():
    steps = f"""{MAKING_HIGHLIGHTS}; loadHighlights(); await load(); create(); await asked(0, made);
        saveInlineNoteToServer('made', 'n'); await noted(2, 'n'); await created(1)"""
    assert open_chapter(steps, "[note(), marks.length]") == ["n", 1]


def test_a_highlight_removed_while_highlights_load_stays_away():
    steps = f"""{MAKING_HIGHLIGHTS}; Object.assign(globalThis, {{ removeInlineNote() {{}}, unwrapHighlightMarks() {{}},
            selectedHighlightIds: new Set(), currentHighlightId: null, updateBulkHighlightToolbar() {{}} }});
        loadHighlights(); create(); await created(0); await load(); removeHighlightLocally('made');
        await asked(1, old, made)"""
    assert open_chapter(steps, "[loadedHighlights.map(h => h.id), marks.map(m => m[0])]") == [["old"], ["made", "old"]]


@pytest.mark.parametrize("highlights, refreshes", [("", 0), ("{ id: 'a' }", 1)])
def test_search_matches_are_only_refreshed_for_highlights_that_moved_them(highlights, refreshes):
    steps = f"""{HIGHLIGHTS}; let refreshed = 0;
        globalThis.refreshSearchMatches = () => {{ refreshed++; }};
        loadHighlights(); await load(); await listed({highlights})"""
    assert open_chapter(steps, "refreshed") == refreshes


# Paragraphs of the words "one", " two" and " three" in separate text nodes. `select` takes the
# numbers of the first and last text node with their offsets; `visited` counts nodes walked.
LONG_CHAPTER = """
    const Node = { TEXT_NODE: 3 };
    const { index } = chapter(Array.from({ length: 3000 }, (_, i) => ['one', ' two', ' three'][i % 3]));
    index.forEach(({ node }) => { node.nodeType = 3; });
    let visited = 0;
    const createContentTextWalker = () => { let i = 0; return { nextNode() { visited++; return index[i++]?.node ?? null; } }; };
    const numberOf = node => index.findIndex(entry => entry.node === node);
    const element = { nodeType: 1 };
    const select = (first, startOffset, last, endOffset, startContainer = index[first].node, endContainer = index[last].node) => ({
        startContainer, startOffset, endContainer, endOffset,
        intersectsNode: node => numberOf(node) >= first && numberOf(node) <= last, toString: () => 'selected',
    });
    const document = { getElementById: () => null, createRange: () => ({
        setStart(...start) { this.start = start; }, setEnd(...end) { this.end = end; },
    }) };"""


@pytest.mark.parametrize("selection, expected", [
    ("select(0, 0, 0, 3)", [0, 3]),
    ("select(1, 1, 1, 4)", [4, 7]),
    ("select(1, 1, 5, 2)", [4, 22]),
    # Triple clicks end, and some selections start, at an element rather than in its text.
    ("select(1, 1, 2, 0, undefined, element)", [4, 13]),
    ("select(1, 0, 2, 3, element)", [3, 10]),
    # Inline note text isn't part of the chapter's text.
    ("select(1, 2, 2, 3, { nodeType: 3 })", [3, 10]),
])
def test_the_offsets_of_a_selection_are_found_in_one_walk_up_to_its_end(selection, expected):
    result = run_js(f"(() => {{ const o = getRangeOffsets({selection}); return [o.start, o.end, visited]; }})()", LONG_CHAPTER)
    assert result[:2] == expected
    assert result[2] <= 7


@pytest.mark.parametrize("start, end, expected", [(0, 3, [0, 0, 0, 3]), (4, 7, [1, 1, 1, 4]), (3, 10, [1, 0, 2, 3])])
def test_a_range_is_rebuilt_from_offsets_without_walking_past_its_end(start, end, expected):
    result = run_js(f"""(() => {{ const r = createRangeFromOffsets({{ start: {start}, end: {end} }});
        return [numberOf(r.start[0]), r.start[1], numberOf(r.end[0]), r.end[1], visited]; }})()""", LONG_CHAPTER)
    assert result == [*expected, expected[2] + 1]


def test_creating_a_highlight_does_not_scan_the_whole_chapter():
    steps = """Object.assign(globalThis, {
            loadedHighlights: [], currentSelection: { text: 'two', range: select(1, 1, 1, 4) }, chapterHref: '',
            renderBulkTagSuggestions() {}, showUndoToast() {},
            applyHighlightToRange: range => { nodes = getTextNodesInRange(null, range).length; },
        });
        let nodes, body; const post = globalThis.fetch;
        globalThis.fetch = (url, options) => { body = JSON.parse(options.body); return post('', { method: 'GET' }); };
        createHighlightInstant({}); const before = visited;
        await respond(0, true, false, { success: true, highlight: { id: 'made' } })"""
    result = run_js(f"(async () => {{ {steps}; return [body.start_offset, body.end_offset, nodes, before, visited]; }})()", LONG_CHAPTER)
    assert result[:3] == [4, 7, 1]
    assert result[3] <= 3 and result[4] <= 6


# From "world" to "tw" is selected; `change` happens in the page before the highlight is created.
@pytest.mark.parametrize("change, expected", [
    ("", "live"),
    # Other marks split the text and collapse the range.
    ("wrapIndexedText(index, 1, 12, () => new Element('i')); live.text = ''", [4, 11]),
])
def test_a_pending_highlight_is_marked_where_it_was_selected(change, expected):
    steps = f"""const {{ index }} = chapter(['one world', 'two']);
        index.forEach(({{ node }}) => {{ node.nodeType = 3; }});
        const live = {{
            text: 'worldtw', startContainer: index[0].node, startOffset: 4, endContainer: index[1].node, endOffset: 2,
            intersectsNode: () => true, toString() {{ return this.text; }},
        }};
        const applied = [], at = ([node, offset]) => index.find(entry => entry.node === node).start + offset;
        Object.assign(globalThis, {{
            Node: {{ TEXT_NODE: 3 }},
            document: {{ getElementById: () => null, createRange: () => ({{
                setStart(...start) {{ this.start = at(start); }}, setEnd(...end) {{ this.end = at(end); }},
            }}) }},
            createContentTextWalker: () => {{ let i = 0; return {{ nextNode: () => index[i++]?.node ?? null }}; }},
            loadedHighlights: [], currentSelection: {{ text: 'world tw', range: live }},
            chapterHref: '', renderBulkTagSuggestions() {{}}, showUndoToast() {{}},
            applyHighlightToRange: range => applied.push(range === live ? 'live' : [range.start, range.end]),
        }});
        createHighlightInstant({{}}); {change};
        await respond(0, true, false, {{ success: true, highlight: {{ id: 'made' }} }})"""
    assert run_js(f"(async () => {{ {steps}; return applied; }})()") == [expected]


# Marks as nested in the page, outermost first; the innermost is clicked.
@pytest.mark.parametrize("nested, expected", [
    (["old", "made"], "made"),
    (["made", "old"], "made"),  # "old" was loaded after "made" was created inside it
    (["old"], "old"),
    (["older", "made", "old"], "made"),
])
def test_clicking_overlapping_highlights_picks_the_newest(nested, expected):
    steps = f"""globalThis.loadedHighlights = ['older', 'old', 'other', 'made'].map(id => ({{ id }})); let clicked;
        globalThis.handleHighlightClick = (e, id) => {{ clicked = id; }};
        globalThis.showNoteTooltip = globalThis.hideNoteTooltip = () => {{}};
        class Mark {{
            constructor(parentElement, id) {{ this.parentElement = parentElement; this.dataset = {{ highlightId: id }}; }}
            closest() {{ return this; }}
            addEventListener(type, f) {{ this[type] = f; }}
        }}
        const paragraph = {{ closest: () => null }};
        const mark = {json.dumps(nested)}.reduce((parent, id) => new Mark(parent, id), paragraph);
        addHighlightMarkListeners(mark, mark.dataset.highlightId); mark.click({{ target: mark }})"""
    assert run_js(f"(async () => {{ {steps}; return clicked; }})()") == expected


@pytest.mark.parametrize("si, selected", [("", 0), ("&si=3", 3), ("&si=9", 0)])
def test_a_search_link_scrolls_to_its_match(si, selected):
    steps = f"""const element = {{ classList: {{ add() {{}}, remove() {{}} }} }}, scrolls = [];
        Object.assign(globalThis, {{
            document: {{ getElementById: () => element }}, window: {{ location: {{ search: '?search=word{si}' }} }},
            searchAbortController: null, searchCurrentIndex: -1, searchRanges: [], flatResults: [], crossChapterResults: null,
            clearInChapterHighlights() {{}}, highlightInChapter() {{}}, renderResultsPanel() {{}},
            updateSearchUI() {{}}, highlightActiveResult() {{}}, scrollToCurrentMatch() {{ scrolls.push(searchCurrentIndex); }},
        }});
        const opened = restoreSearch(); await wait(250);
        await respond(0, true, false, {{ results: [{{ chapter_index: 0, matches: [{{}}, {{}}, {{}}, {{}}] }}] }}); await opened"""
    assert run_js(f"(async () => {{ {steps}; return [scrolls.at(-1), searchCurrentIndex]; }})()") == [selected, selected]


# The server's progress arrives after the page already opened at `placed`.
@pytest.mark.parametrize("exact, latest, moved, result, saved", [
    ("true", '{ chapter_index: 0, scroll_percent: 0.4 }', "false", 0.4, 0),
    ("true", '{ chapter_index: 0, scroll_percent: 0.4 }', "true", 0.6, 1),  # already reading on: stays, and is saved
    ("false", '{ chapter_index: 0, scroll_percent: 0.4 }', "true", 0.4, 0),  # e.g. a late image: it wasn't the right place
    ("true", '{ chapter_index: 0, scroll_percent: 0.7 }', "true", 0.7, 0),  # read further on another device
    ("true", '{ chapter_index: 3, scroll_percent: 0.7 }', "false", 0, 0),
    ("true", '{ chapter_index: 3, scroll_percent: 0.7 }', "true", 0.6, 0),
    ("true", "null", "false", 0.6, 0),  # no answer: stays
])
def test_opening_place_is_checked_against_the_latest_progress(exact, latest, moved, result, saved):
    setup = f"""
        placedAt = {{ percent: 0.4, isExact: {exact} }}; readerMoved = {moved}; scrollRestored = false; position = 0.6;
        globalThis.pageLoaded = Promise.resolve(); globalThis.window = {{ location: {{ hash: '', search: '' }} }};
        let saves = 0;"""
    steps = f"""(async () => {{
        loadSavedProgress = async () => ({latest}); chapterFitsWindow = () => false;
        scrollToPercent = percent => {{ position = percent; }}; saveProgress = () => {{ saves++; }};
        await restoreScrollPosition(); return [position, saves, scrollRestored]; }})()"""
    assert run_js(steps, setup) == [result, saved, True]


@pytest.mark.parametrize("steps, top", [
    ("scrollByKey(100); scrollByKey(100); scrollByKey(100)", 1300),  # before the page has moved at all
    ("scrollByKey(100); scrollByKey(-100)", 1000),
    ("for (let i = 0; i < 20; i++) scrollByKey(100)", 1300),
    ("scrollByKey(100); for (let i = 0; i < 20; i++) scrollByKey(100, 'smooth', true)", 1100),  # held down
    ("scrollByKey(100); forgetKeyScroll(); scrollByKey(100)", 1100),
    ("main.scrollTop = 1950; scrollByKey(100)", 2000),
    ("main.scrollTop = 50; scrollByKey(-100)", 0),
])
def test_key_presses_add_up_while_scrolling(steps, top):
    setup = """const KEY_SCROLL_DURATION = 700, KEY_SCROLL_STEPS_AHEAD = 3; let keyScrollTarget = null, keyScrollTimer = null, goal = null;
        const main = { scrollTop: 1000, scrollHeight: 2500, clientHeight: 500, scrollTo: ({ top }) => { goal = top; } };
        document.getElementById = () => main;"""
    assert run_js(f"(() => {{ {steps}; return goal; }})()", setup) == top
