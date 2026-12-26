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
             "trackScrollRatio", "keepPositionOnResize", "cameFromOutsideBook", "findLinkJump",
             "setupTocScrollSpy", "releasePinnedScroll", "collectSearchRuns", "highlightInChapter",
             "clearInChapterHighlights", "markCurrentMatch", "refreshSearchMatches",
             "scrollReaderTo", "pausePinnedScroll", "openInlineEditor", "handleReadingKeys",
             "lowercaseWithOffsets", "releasePinToReach", "scrollToCurrentMatch",
             "startReaderJump", "jumpToAnchor", "scrollToAnchor", "performSearch",
             "loadHighlights", "createHighlightInstant", "upsertLoadedHighlight", "findHighlightById",
             "removeHighlightLocally", "normalizeHighlightTags"]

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
let position = 0.1, beaconAccepts = true, pinnedLayout = null, releasePin = null, pinPaused = false;
let activeInlineEditor = null, latestJump = null, supersedeOpening;
const openingSuperseded = new Promise(resolve => { supersedeOpening = resolve; });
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
const resizers = new Set();
globalThis.ResizeObserver = class {
    constructor(f) { this.f = f; }
    observe() { resizers.add(this.f); }
    disconnect() { resizers.delete(this.f); }
};
const growTo = height => { main.scrollHeight = height; resizers.forEach(f => f()); emit('scroll'); };
const document = { getElementById: () => main, wasDiscarded: false, referrer: 'https://host/x/' };
let navigationType = 'navigate';
Object.defineProperty(globalThis, 'performance', { value: { getEntriesByType: () => [{ type: navigationType }] } });
const window = { location: { hash: '', search: '', href: 'https://host/x/read/b%20k/0?search=a#s' } };
const updateReadingProgress = () => {};
let scrollRatio = null, resizing = false, frames = [];
const requestAnimationFrame = f => frames.push(f);
const nextFrame = () => frames.splice(0).forEach(f => f());
let load, land;
const pageLoaded = new Promise(resolve => { load = async () => { resolve(); await settled(); }; });
const linkJump = new Promise(resolve => { land = async () => { resolve(); await settled(); }; });
const highlightsReady = Promise.resolve();
const anchorJump = pageLoaded;
"""


def open_chapter(steps: str, result: str):
    return run_js(f"(async () => {{ {steps}; return {result}; }})()", OPENING_CHAPTER)


def test_ordinary_navigation_restores_without_a_request():
    assert open_chapter("restoreScrollPosition(null); await settled()", "[main.scrollTop, sent, scrollRestored]") \
        == [200, [], False]


@pytest.mark.parametrize("referrer", [
    "https://host/x/", "https://host/x/highlights", "https://host/x/read/other/0", "https://host/x/read/b/0",
])
def test_arriving_from_outside_the_book_needs_no_request(referrer):
    steps = f"document.referrer = '{referrer}'; restoreScrollPosition(null); await settled()"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [200, []]


@pytest.mark.parametrize("setup", [
    "document.referrer = 'https://host/x/read/b%20k/0?search=a&si=2'",
    "document.referrer = 'https://host/x/read/b%20k/7'",
    "document.referrer = ''",  # a bookmark opened over a page of this book looks like this
    "navigationType = 'reload'", "navigationType = 'back_forward'", "document.wasDiscarded = true",
])
def test_reload_and_reused_pages_restore_the_servers_position(setup):
    # The outgoing page's last save (70%) reaches the server after this page was rendered,
    # maybe only while its images are loading, so ask after that.
    steps = f"{setup}; restoreScrollPosition(null); await settled(); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent, scrollRestored]") == [0, [], False]
    steps += "; await load(); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent, scrollRestored]") == [0, [["read"]], False]
    steps += "; await respond(0, true, false, { chapter_index: 0, scroll_percent: 0.7 }); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [700, [["read"], ["beacon", 0.7]]]


@pytest.mark.parametrize("failure", ["respond(0, false)", "disconnect(0)"])
def test_failed_position_request_falls_back_to_the_rendered_one(failure):
    steps = f"navigationType = 'reload'; restoreScrollPosition(null); await load(); await {failure}"
    assert open_chapter(steps, "main.scrollTop") == 200


def test_position_is_held_through_taps_and_layout_changes():
    steps = """restoreScrollPosition(null); await settled();
        ['pointerdown', 'keydown', 'click'].forEach(emit); growTo(5100); growTo(10100)"""
    assert open_chapter(steps, "[main.scrollTop, resizers.size]") == [2000, 1]
    # Content outside the chapter (e.g. the search bar) can change the range too.
    steps += "; main.scrollHeight = 20100; emit('scroll')"
    assert open_chapter(steps, "[main.scrollTop, resizers.size]") == [4000, 1]
    assert open_chapter(steps + "; await load()", "[main.scrollTop, resizers.size, listeners.scroll.length]") \
        == [4000, 0, 0]


def test_scrolling_takes_over_the_held_position():
    steps = "restoreScrollPosition(null); await settled(); growTo(2100); scrollBy(-100); growTo(4100); await load(); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [300, [["beacon", 0.075]]]


# Each kind of link, and the jump it depends on.
LINKS = [("hash = '#highlight-x'", "highlight"), ("hash = '#section'", "anchor"), ("search = '?search=word'", "search")]


@pytest.mark.parametrize("link, target", LINKS)
def test_links_to_a_spot_save_nothing_until_they_land(link, target):
    steps = f"window.location.{link}; restoreScrollPosition(findLinkJump({{ {target}: linkJump }}))"
    for progress_step in ["saveProgress(true)", "await load(); saveProgress(true)",
                          "await land(); scrollBy(150); saveProgress(true)"]:
        steps += "; " + progress_step
        assert open_chapter(steps, "sent") == []
    steps += "; scrollBy(450); emit('scrollend'); await settled(); saveProgress(true)"
    assert open_chapter(steps, "sent") == [["beacon", 0.6]]


@pytest.mark.parametrize("link, target", LINKS)
def test_links_ignore_stalled_requests_they_do_not_need(link, target):
    steps = f"""window.location.{link};
        const stalled = new Promise(() => {{}});
        const jumps = {{ highlight: stalled, anchor: stalled, search: stalled, {target}: linkJump }};
        restoreScrollPosition(findLinkJump(jumps));
        await load(); await land(); scrollBy(600); emit('scrollend'); await settled(); saveProgress(true)"""
    assert open_chapter(steps, "sent") == [["beacon", 0.6]]


def test_failed_jump_does_not_block_saving():
    steps = """window.location.hash = '#highlight-"]'; restoreScrollPosition(Promise.reject(new Error('bad id')));
        await load(); emit('scrollend'); await settled()"""
    assert open_chapter(steps, "scrollRestored") is True


@pytest.mark.parametrize("referrer, expected", [("https://host/x/read/100%/1", False), ("https://host/x/", True)])
def test_book_names_that_are_not_valid_url_escapes(referrer, expected):
    steps = f"window.location.href = 'https://host/x/read/100%/0'; document.referrer = '{referrer}'"
    assert open_chapter(steps, "cameFromOutsideBook()") is expected


def test_jump_settles_without_scrollend_once_the_position_is_still():
    steps = """let done = false; scrollSettled().then(() => { done = true; });
        const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
        const moving = setInterval(() => { main.scrollTop += 5; }, 20);
        await wait(400); const whileMoving = done; clearInterval(moving); await wait(400)"""
    assert open_chapter(steps, "[whileMoving, done]") == [False, True]


def test_scroll_spy_follows_anchors_moved_by_search_results():
    steps = """
        const observed = new Map();
        globalThis.ResizeObserver = class { constructor(f) { this.f = f; } observe(el) { observed.set(el, this.f); } };
        READER.chapterHref = 'c';
        const container = {}, content = { parentElement: container }, tops = { a: 0, b: 500 };
        let active;
        const anchors = {};
        for (const id in tops) anchors[id] = { getBoundingClientRect: () => ({ top: tops[id] - main.scrollTop }) };
        document.getElementById = id => ({ main, chapterContent: content, ...anchors })[id];
        document.querySelectorAll = () => ['a', 'b'].map(id => ({ id, href: `c#${id}` }));
        globalThis.tocLinkHref = link => link.href;
        globalThis.activateTOCLink = link => { active = link.id; };
        main.contains = () => true;
        main.getBoundingClientRect = () => ({ top: 0 });
        setupTocScrollSpy();
        const scrollTo = top => { main.scrollTop = top; emit('scroll'); nextFrame(); return active; };
        const seen = [scrollTo(400), scrollTo(480)];
        tops.b += 300; observed.get(container)(); // the search panel opens above the chapter
        seen.push(scrollTo(490), scrollTo(780))"""
    assert open_chapter(steps, "seen") == ["a", "b", "a", "b"]


def test_resize_before_any_scroll_event_keeps_the_restored_position():
    steps = "restoreScrollPosition(null); await settled(); keepPositionOnResize(); await load(); nextFrame(); nextFrame()"
    assert open_chapter(steps, "main.scrollTop") == 200


def test_resize_before_the_position_is_known_does_not_scroll_to_the_top():
    steps = "keepPositionOnResize(); main.scrollTop = 150; nextFrame(); nextFrame()"
    assert open_chapter(steps, "main.scrollTop") == 150


def test_resize_keeps_the_scrolled_ratio():
    steps = """main.scrollTop = 500; trackScrollRatio();
        keepPositionOnResize(); keepPositionOnResize(); // resize and orientation events both fire
        main.scrollHeight = 2100; main.scrollTop = 0; trackScrollRatio(); nextFrame(); nextFrame()"""
    assert open_chapter(steps, "[main.scrollTop, resizing]") == [1000, False]


def test_requested_scroll_survives_a_layout_change_from_the_same_click():
    # Jumping to a search result also opens the results panel, which changes the scroll range.
    steps = "restoreScrollPosition(null); await settled(); main.scrollHeight = 1400; scrollReaderTo(900); growTo(1500); animate()"
    assert open_chapter(steps, "[main.scrollTop, pinnedPercent, resizers.size]") == [900, None, 0]


# The chapter is shorter than the window until its images arrive.
UNSCROLLABLE = "main.scrollHeight = 100; restoreScrollPosition(null); await settled()"
IMAGES_ARRIVE = "saveProgress(true); growTo(1100); await load(); saveProgress(true)"


@pytest.mark.parametrize("action", [
    *(f"press('{key}')" for key in ["ArrowDown", "ArrowUp", " ", "PageDown", "PageUp", "Home", "End"]),
    "scrollReaderTo(300)",
])
def test_requests_that_cannot_scroll_yet_keep_the_saved_position(action):
    assert open_chapter(f"{KEYS}; {UNSCROLLABLE}; {action}; {IMAGES_ARRIVE}", "[main.scrollTop, sent]") \
        == [200, [["beacon", 0.2]]]


@pytest.mark.parametrize("key, expected", [("PageDown", 280), ("ArrowUp", 120), ("Home", 0), ("End", 1000)])
def test_keys_that_scroll_take_over_the_held_position(key, expected):
    # Even if the chapter settles, or grows, before the smooth scroll has begun to move.
    for settle in ["await load()", "growTo(1100); await load()", "growTo(1200); await load()"]:
        steps = f"{KEYS}; restoreScrollPosition(null); await settled(); press('{key}'); {settle}; animate()"
        assert open_chapter(steps, "[main.scrollTop, pinnedPercent]") == [expected, None]


def test_settling_does_not_cancel_a_scroll_that_is_starting():
    # e.g. a wheel tick, which smooth-scrolls without telling us
    steps = "restoreScrollPosition(null); await settled(); main.animation = 450; await load(); animate()"
    assert open_chapter(steps, "main.scrollTop") == 450


def test_temporary_end_of_a_loading_chapter_is_not_saved():
    # Reaching 100% marks the book completed for good.
    steps = """READER.savedProgress = { chapter_index: 0, scroll_percent: 0 };
        main.scrollHeight = 300; restoreScrollPosition(null); await settled();
        scrollBy(200); saveProgress(); saveProgress(true)"""
    assert open_chapter(steps, "[getScrollPercent(), sent]") == [1, []]
    steps += "; growTo(2100); await load(); saveProgress()"
    assert open_chapter(steps, "sent") == [["fetch", 0.1]]


KEYS = """
    globalThis.Element = class {};
    window.innerHeight = 100;
    window.matchMedia = () => ({ matches: false });
    const press = key => handleReadingKeys({ key, preventDefault() {} })"""

NOTE = """
    globalThis.findHighlightById = () => ({ note: 'text' });
    globalThis.autoGrowTextarea = () => {};
    const parts = { addEventListener() {}, focus() {} };
    const note = {
        classList: { add() {}, remove() {} }, querySelector: () => parts,
        scrollIntoView() { main.scrollTo({ top: 640 }); }, // the scroll event comes later
    }"""


def test_editing_a_note_stops_the_held_position_from_moving_the_page():
    steps = f"{NOTE}; restoreScrollPosition(null); await settled(); openInlineEditor(note, 'h'); growTo(5100)"
    assert open_chapter(steps, "main.scrollTop") == 200
    # An on-screen keyboard resizes the window.
    assert open_chapter(steps + "; keepPositionOnResize(); nextFrame(); nextFrame()", "main.scrollTop") == 200
    # Once loaded, the note is brought back into view. The reader hasn't scrolled yet.
    steps += "; await load(); emit('scroll'); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [640, [["beacon", 0.2]]]
    assert open_chapter(steps + "; scrollBy(860); saveProgress(true)", "sent") == [["beacon", 0.2], ["beacon", 0.3]]


def test_closing_a_note_without_scrolling_returns_to_the_saved_position():
    steps = f"{NOTE}; {UNSCROLLABLE}; openInlineEditor(note, 'h'); activeInlineEditor = null; {IMAGES_ARRIVE}"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [200, [["beacon", 0.2]]]


def test_scrolling_while_editing_a_note_is_not_undone():
    steps = f"{NOTE}; restoreScrollPosition(null); await settled(); openInlineEditor(note, 'h'); scrollBy(300); await load()"
    assert open_chapter(steps, "[main.scrollTop, pinnedPercent, pinPaused]") == [500, None, False]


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


MARK = "mark.highlight"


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
        content = build(['p', 'a ', ['mark.highlight', 'silver'], ' oak']), refreshSearchMatches(),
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
    steps = """restoreScrollPosition(null); await settled();
        globalThis.useHighlightAPI = false;
        const calls = [];
        globalThis.markCurrentMatch = () => ({
            getBoundingClientRect: () => ({ top: 500, height: 20 }),
            scrollIntoView: options => calls.push(options),
        });
        scrollToCurrentMatch()"""
    assert open_chapter(steps, "[calls, pinnedPercent]") == [[{"behavior": "smooth", "block": "center"}], None]


# The reader picks the TOC entry of a section 600px down, at the URL's hash.
PICK_SECTION = """window.location.hash = '#section';
    globalThis.updateActiveTOCItem = () => {};
    main.getBoundingClientRect = () => ({ top: 0 });
    const section = { style: {}, getBoundingClientRect: () => ({ top: 620 - main.scrollTop }) };
    document.getElementById = id => id === 'missing' ? null : id === 'section' ? section : main;
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    jumpToAnchor()"""
LAND = "await wait(120); animate(); emit('scrollend'); await settled()"


def test_picking_a_section_beats_a_late_position_response():
    steps = f"""navigationType = 'reload'; restoreScrollPosition(null); await settled(); {PICK_SECTION};
        await load(); {LAND}; await respond(0, true, false, {{ chapter_index: 0, scroll_percent: 0.2 }})"""
    assert open_chapter(steps, "[main.scrollTop, pinnedPercent]") == [600, None]


def test_picking_a_section_allows_saving_without_the_position_response():
    steps = f"""navigationType = 'reload'; restoreScrollPosition(null); await load(); {PICK_SECTION};
        saveProgress(true); {LAND}; saveProgress(true)"""
    assert open_chapter(steps, "sent") == [["read"], ["beacon", 0.6]]


@pytest.mark.parametrize("hash_", ["#highlight-x", "#section"])
def test_picking_a_section_supersedes_a_stalled_link(hash_):
    steps = f"""window.location.hash = '{hash_}'; restoreScrollPosition(new Promise(() => {{}})); await load();
        {PICK_SECTION}; saveProgress(true); {LAND}; saveProgress(true)"""
    assert open_chapter(steps, "sent") == [["beacon", 0.6]]


def test_picking_a_section_that_does_not_exist_keeps_the_restore():
    steps = f"""navigationType = 'reload'; restoreScrollPosition(null); await load();
        {PICK_SECTION.replace("'#section'", "'#missing'")};
        await respond(0, true, false, {{ chapter_index: 0, scroll_percent: 0.2 }})"""
    assert open_chapter(steps, "main.scrollTop") == 200


def test_a_note_being_edited_is_not_moved_by_a_late_position():
    steps = f"""{NOTE}; note.scrollIntoView = () => {{}}; navigationType = 'reload'; restoreScrollPosition(null);
        await load(); openInlineEditor(note, 'h'); saveProgress(true);
        await respond(0, true, false, {{ chapter_index: 0, scroll_percent: 0.7 }}); saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [0, [["read"], ["beacon", 0.7]]]
    # Typing makes the note taller, and closing it doesn't scroll either.
    steps += "; growTo(1200); activeInlineEditor = null; growTo(1100); lastSavedProgress = null; saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent.at(-1)]") == [0, ["beacon", 0.7]]
    assert open_chapter(steps + "; scrollBy(100); saveProgress(true)", "sent.at(-1)") == ["beacon", 0.1]


@pytest.mark.parametrize("link", ["hash = '#highlight-x'", "search = '?search=word'"])
@pytest.mark.parametrize("early", [True, False])
def test_scrolling_away_from_a_stalled_link_allows_saving(link, early):
    scroll, load = "scrollBy(300)", "await load()"
    steps = "; ".join([scroll, load] if early else [load, scroll])
    steps = f"""window.location.{link}; restoreScrollPosition(linkJump); saveProgress(true); {steps};
        await settled(); emit('scrollend'); await settled(); saveProgress(true)"""
    # The late jump checks latestJump before it scrolls.
    assert open_chapter(steps, "[sent, latestJump?.kind]") == [[["beacon", 0.3]], "scroll"]


def test_a_link_with_an_anchor_ignores_the_browsers_own_scrolling():
    steps = """window.location.search = '?search=word'; window.location.hash = '#section';
        restoreScrollPosition(linkJump); scrollBy(300); await load(); saveProgress(true)"""
    assert open_chapter(steps, "[sent, latestJump]") == [[], None]


# The first highlights request is still pending when the reader creates highlight "new".
HIGHLIGHTING = """
let loadedHighlights = [], currentHighlightId = null, lastHighlightId = null;
let currentSelection = { text: 'word', range: {} };
const createdHighlightIds = new Set(), selectedHighlightIds = new Set(), chapterHref = '', marks = [];
const highlight = (id, note = '') => ({ id, note, chapter_index: 0, tags: [] });
const applyHighlightsToDOM = highlights => marks.push(...highlights.map(h => h.id));
const applyHighlightToRange = (range, id) => marks.push(id);
const unwrapHighlightMarks = id => marks.splice(marks.indexOf(id), 1);
const calculateOffset = () => 0;
const removeInlineNote = () => {}, updateBulkHighlightToolbar = () => {}, renderBulkTagSuggestions = () => {};
const crossChapterResults = null, showUndoToast = () => {};
const window = { getSelection: () => ({ removeAllRanges() {} }) };
const document = { getElementById: () => ({ classList: { add() {}, remove() {} }, style: {} }) };
const listed = (...highlights) => respond(0, true, false, { highlights });
const created = () => respond(1, true, false, { success: true, highlight: highlight('new') });
"""


@pytest.mark.parametrize("steps, expected", [
    ("await created(); await listed(highlight('old'))", [["old", ""], ["new", ""]]),
    ("await created(); await listed(highlight('old'), highlight('new'))", [["old", ""], ["new", ""]]),
    ("await listed(highlight('old'), highlight('new')); await created()", [["old", ""], ["new", ""]]),
    ("await created(); upsertLoadedHighlight(highlight('new', 'mine')); await listed(highlight('new'))", [["new", "mine"]]),
    ("await created(); removeHighlightLocally('new'); await listed(highlight('old'), highlight('new'))", [["old", ""]]),
])
def test_late_highlights_response_keeps_what_the_reader_did(steps, expected):
    steps = f"loadHighlights(); createHighlightInstant({{}}); {steps}"
    result = run_js(f"(async () => {{ {steps}; return [loadedHighlights.map(h => [h.id, h.note]), marks.sort()]; }})()",
                    HIGHLIGHTING)
    assert result == [expected, sorted(name for name, _ in expected)]


@pytest.mark.parametrize("jump, expected", [("", ["scrolled"]), ("startReaderJump('anchor')", [])])
def test_late_search_results_do_not_undo_a_newer_jump(jump, expected):
    steps = f"""
        const element = {{ classList: {{ add() {{}}, remove() {{}} }} }};
        Object.assign(globalThis, {{
            document: {{ getElementById: () => element }}, searchAbortController: null, searchCurrentIndex: -1,
            searchRanges: [], flatResults: [], crossChapterResults: null, scrolls: [],
            clearInChapterHighlights() {{}}, highlightInChapter() {{}}, renderResultsPanel() {{}},
            updateSearchUI() {{}}, highlightActiveResult() {{}}, scrollToCurrentMatch() {{ scrolls.push('scrolled'); }},
        }});
        performSearch('word'); {jump};
        await respond(0, true, false, {{ results: [{{ chapter_index: 0, matches: [{{}}] }}] }})"""
    assert run_js(f"(async () => {{ {steps}; return scrolls; }})()") == expected
