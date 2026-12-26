"""Runs reader-page.js functions in Node against minimal browser stand-ins."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "static" / "reader-page.js"
FUNCTIONS = ["findTextEntry", "wrapIndexedText", "resolveHighlightOffsets", "findActiveSection",
             "progressPayload", "saveProgress", "saveReopenedPage", "scrollToPercent",
             "isFreshPage", "canRestoreBeforeLoad", "loadSavedProgress", "scrollSettled", "getScrollLayout", "expectOwnMovement", "trackEditorMovement", "yieldToScrollingWhileEditing", "yieldToScrolling", "openLink", "isSavedHere",
             "editorClosed", "restoreSavedPosition", "restoreScrollPosition",
             "trackScrollRatio", "keepPositionOnResize", "cameFromOutsideBook", "findLinkJump",
             "setupTocScrollSpy", "collectSearchRuns", "highlightInChapter",
             "clearInChapterHighlights", "markCurrentMatch", "refreshSearchMatches",
             "openInlineEditor", "closeInlineEditor", "saveNoteDraft", "saveInlineNoteToServer", "showNoteStatus",
             "saveDraftsOnLeaving", "refreshNotes", "showRefreshedNote", "applyBulkTags", "lowercaseWithOffsets", "canScrollTo",
             "scrollToCurrentMatch", "startReaderJump", "jumpToAnchor", "scrollToAnchor",
             "performSearch", "restoreSearch", "decodeEscapes", "findAnchorTarget", "findAndGo",
             "loadHighlights", "jumpToLinkedHighlight", "jumpToLinkedAnchor", "createHighlightInstant", "upsertLoadedHighlight", "findHighlightById",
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
const READER = { root: '', savedProgress: { chapter_index: 0, scroll_percent: 0.2 }, chapterIndex: 0 }, bookId = 'b', chapterIndex = 0, totalChapters = 1;
let scrollRestored = true, lastSavedProgress = null, inFlightSave = null;
let position = 0.1, beaconAccepts = true;
const noteDrafts = new Map(), savingNotes = new Set(), editedNotes = new Set();
let editorLayout = null, sectionOffsetsStale = true, activeInlineEditor = null, editorWaiters = [], latestJump = null, supersedeOpening;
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
    # A late response to an older save doesn't hide the newer position.
    ("saveProgress(); position = 0.2; saveProgress(); await respond(1); await respond(0); position = 0.1; saveProgress()",
     [["fetch", 0.1], ["fetch", 0.2], ["fetch", 0.1]]),
    # Scrolling back while a newer position is being saved still needs a save.
    ("saveProgress(); await respond(0); position = 0.2; saveProgress(); position = 0.1; saveProgress()",
     [["fetch", 0.1], ["fetch", 0.2], ["fetch", 0.1]]),
    # Never before the saved position is known.
    ("scrollRestored = false; saveProgress(true)", []),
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


# A chapter still loading, last saved at 20%. `media` is an image in it, if any.
OPENING_CHAPTER = """
position = null;
scrollRestored = false;
const listeners = {};
let media = null;
const main = {
    querySelector: () => media,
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
const resizeListeners = [];
globalThis.ResizeObserver = class { constructor(f) { resizeListeners.push(f); } observe() {} };
const growTo = height => { main.scrollHeight = height; resizeListeners.forEach(f => f()); }; // without scrolling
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
let anchorJump = pageLoaded;
"""


def open_chapter(steps: str, result: str):
    return run_js(f"(async () => {{ {steps}; return {result}; }})()", OPENING_CHAPTER)


def test_a_damaged_saved_position_does_not_block_saving():
    steps = """navigationType = 'reload'; restoreScrollPosition(null); await load();
        await respond(0, true, false, null); scrollBy(300); saveProgress(true)"""
    assert open_chapter(steps, "sent") == [["read"], ["beacon", 0.3]]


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
    "media = {}",  # images still to load would move the position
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


@pytest.mark.parametrize("answer", ["respond(0, false)", "disconnect(0)", "respond(0, true, false, READER.savedProgress)"])
def test_scrolling_while_the_position_is_requested_wins(answer):
    steps = f"""navigationType = 'reload'; restoreScrollPosition(null); await load(); scrollBy(600); await settled();
        saveProgress(true); await {answer}; saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [600, [["read"], ["beacon", 0.6]]]


@pytest.mark.parametrize("failure", ["respond(0, false)", "disconnect(0)"])
def test_failed_position_request_keeps_where_the_reader_scrolled_before_load(failure):
    steps = f"""navigationType = 'reload'; restoreScrollPosition(null); scrollBy(600); await load();
        await {failure}; saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [600, [["read"], ["beacon", 0.6]]]


@pytest.mark.parametrize("failure", ["respond(0, false)", "disconnect(0)"])
def test_failed_position_request_falls_back_to_the_rendered_one(failure):
    steps = f"navigationType = 'reload'; restoreScrollPosition(null); await load(); await {failure}"
    assert open_chapter(steps, "main.scrollTop") == 200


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


# A chapter with sections "a" at the top and "b" 500px down.
SECTIONS = """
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
        const scrollTo = top => { main.scrollTop = top; emit('scroll'); nextFrame(); return active; }"""


def test_scroll_spy_follows_anchors_moved_by_search_results():
    steps = f"""{SECTIONS};
        const seen = [scrollTo(400), scrollTo(480)];
        tops.b += 300; observed.get(container)(); // the search panel opens above the chapter
        seen.push(scrollTo(490), scrollTo(780))"""
    assert open_chapter(steps, "seen") == ["a", "b", "a", "b"]


def test_scroll_spy_follows_anchors_moved_by_switching_notes():
    # From a note above "b" to an equally tall one below it: nothing is resized.
    steps = f"""{NOTE}; {SECTIONS}; openInlineEditor(note, 'h');
        const seen = [scrollTo(400), scrollTo(480)];
        openInlineEditor(makeNote(), 'i'); tops.b -= 100;
        seen.push(scrollTo(400), scrollTo(300))"""
    assert open_chapter(steps, "seen") == ["a", "b", "b", "a"]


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


def test_temporary_end_of_a_loading_chapter_is_not_saved():
    # Reaching 100% marks the book completed for good.
    steps = """READER.savedProgress = { chapter_index: 0, scroll_percent: 0 };
        main.scrollHeight = 300; restoreScrollPosition(null); await settled();
        scrollBy(200); saveProgress(); saveProgress(true)"""
    assert open_chapter(steps, "[getScrollPercent(), sent]") == [1, []]
    steps += "; growTo(2100); await load(); saveProgress()"
    assert open_chapter(steps, "sent") == [["fetch", 0.1]]


NOTE = """
    globalThis.findHighlightById = () => ({ note: 'text' });
    globalThis.autoGrowTextarea = globalThis.saveInlineNoteToServer = () => {};
    globalThis.inlineNoteSaveTimers = {};
    const makeNote = (id = 'h') => {
        const classes = new Set(), handlers = {}, label = { dataset: {} };
        const parts = {
            value: '', focus() {}, removeEventListener() {},
            addEventListener(type, f) { handlers[type] = f; },
        };
        return {
            classList: { add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c) },
            label,
            dataset: { forHighlight: id }, querySelector: selector => selector === '.inline-note-label' ? label : parts,
            press: () => handlers.keydown({ key: 'ArrowDown' }), type: () => handlers.input(),
            scrollIntoView() { main.scrollTop += revealBy; }, // the scroll event comes later
        };
    };
    let revealBy = 0;
    globalThis.debouncedSaveInlineNote = () => {};
    document.querySelector = () => note;
    trackEditorMovement();
    const note = makeNote()"""
POSITION = "respond(0, true, false, { chapter_index: 0, scroll_percent: 0.7 })"


@pytest.mark.parametrize("before_load", [True, False])
def test_editing_a_note_postpones_the_saved_position(before_load):
    edit = "revealBy = 40; openInlineEditor(note, 'h'); revealBy = 0; emit('scroll')"
    opening = f"{edit}; growTo(5100); await load()" if before_load else f"await load(); {edit}"
    steps = f"{NOTE}; media = {{}}; restoreScrollPosition(null); {opening}; await {POSITION}; saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [40, [["read"]]]
    # Going straight to another note is still editing.
    steps += "; const other = makeNote(); openInlineEditor(other, 'i'); await settled(); saveProgress(true)"
    assert open_chapter(steps, "[main.scrollTop, sent]") == [40, [["read"]]]
    steps += "; closeInlineEditor(other, true); await settled(); saveProgress(true)"
    assert open_chapter(steps, "[getScrollPercent(), sent]") == [0.7, [["read"], ["beacon", 0.7]]]


@pytest.mark.parametrize("before_load", [True, False])
@pytest.mark.parametrize("before_scrolling", ["", "note.press(); nextFrame()", "note.press(); scrollBy(40); nextFrame()",
                                              "growTo(5100); nextFrame()"])  # an image below it loaded
def test_scrolling_while_editing_a_note_wins(before_scrolling, before_load):
    # By any means: dragging the scrollbar gives no other events.
    edit = f"openInlineEditor(note, 'h'); {before_scrolling}; scrollBy(300); await settled()"
    opening = f"{edit}; await load()" if before_load else f"await load(); {edit}"
    steps = f"{NOTE}; media = {{}}; restoreScrollPosition(null); {opening}; await {POSITION}; saveProgress(true)"
    position = 340 if "scrollBy" in before_scrolling else 300
    chapter_range = 5000 if "growTo" in before_scrolling else 1000
    assert open_chapter(steps, "sent") == [["read"], ["beacon", position / chapter_range]]  # with the note still open
    assert open_chapter(f"{steps}; closeInlineEditor(note, true); await settled()", "main.scrollTop") == position


def test_scrolling_while_editing_after_the_position_arrived_wins():
    steps = f"""{NOTE}; navigationType = 'reload'; restoreScrollPosition(null); await load();
        openInlineEditor(note, 'h'); await {POSITION}; scrollBy(300); await settled(); saveProgress(true)"""
    assert open_chapter(steps, "sent") == [["read"], ["beacon", 0.3]]


@pytest.mark.parametrize("movement", [
    "note.press(); scrollBy(40)",  # follows the caret
    "note.type(); scrollBy(40)",
    "note.type(); main.scrollHeight = 1120; scrollBy(40)",
    "main.scrollHeight = 1500; scrollBy(40)",  # an image above it loaded
    "growTo(1500); scrollBy(40)",
    # Turning the phone puts the position back two frames later.
    "scrollRatio = 0.04; keepPositionOnResize(); main.clientHeight = 50; emit('scroll'); nextFrame(); nextFrame(); emit('scroll')",
])
def test_editor_movement_is_not_mistaken_for_scrolling(movement):
    steps = f"""{NOTE}; media = {{}}; restoreScrollPosition(null); openInlineEditor(note, 'h'); {movement};
        const movedTo = main.scrollTop; await load(); await {POSITION}; saveProgress(true);
        closeInlineEditor(note, true); await settled(); saveProgress(true)"""
    assert open_chapter(steps, "[movedTo > 2, getScrollPercent(), sent]") == [True, 0.7, [["read"], ["beacon", 0.7]]]


def test_scrolling_while_editing_a_note_supersedes_a_pending_link():
    steps = f"""{NOTE}; window.location.hash = '#highlight-x'; restoreScrollPosition(linkJump); await load();
        openInlineEditor(note, 'h'); saveProgress(true); scrollBy(300); await settled(); saveProgress(true)"""
    assert open_chapter(steps, "sent") == [["beacon", 0.3]]


@pytest.mark.parametrize("saved", ["chapter_index: 1, scroll_percent: 0.7", "chapter_index: 0, scroll_percent: 0"])
def test_editing_a_note_does_not_block_saving_with_nothing_to_restore(saved):
    steps = f"""{NOTE}; navigationType = 'reload'; restoreScrollPosition(null);
        await load(); revealBy = 100; openInlineEditor(note, 'h'); emit('scroll');
        await respond(0, true, false, {{ {saved} }}); saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [100, [["read"], ["beacon", 0.1]]]


def test_picking_a_section_while_editing_a_note_wins():
    steps = f"""{NOTE}; navigationType = 'reload'; restoreScrollPosition(null); await load();
        openInlineEditor(note, 'h'); await {POSITION}; {PICK_SECTION}; {LAND}; closeInlineEditor(note, true);
        await settled(); saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [600, [["read"], ["beacon", 0.6]]]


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
    assert open_chapter(steps, "calls") == [{"behavior": "smooth", "block": "center"}]


# The reader picks the TOC entry of a section 600px down, at the URL's hash.
PICK_SECTION = """window.location.hash = '#section';
    globalThis.updateActiveTOCItem = () => {};
    main.getBoundingClientRect = () => ({ top: 0 });
    const section = { style: {}, getBoundingClientRect: () => ({ top: 620 - main.scrollTop }) };
    document.getElementById = id => ({ section, 'café': section, '100%': section, 'a%20b': section, main })[id] ?? null;
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    jumpToAnchor()"""
LAND = "await wait(120); animate(); emit('scrollend'); await settled()"


def test_picking_a_section_beats_a_late_position_response():
    steps = f"""navigationType = 'reload'; restoreScrollPosition(null); await settled(); {PICK_SECTION};
        await load(); {LAND}; await respond(0, true, false, {{ chapter_index: 0, scroll_percent: 0.2 }})"""
    assert open_chapter(steps, "main.scrollTop") == 600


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


@pytest.mark.parametrize("hash_", ["#caf%C3%A9", "#100%", "#a%20b", "#section"])
def test_picking_a_section_finds_encoded_and_oddly_named_anchors(hash_):
    steps = f"""media = {{}}; navigationType = 'reload'; restoreScrollPosition(null);
        {PICK_SECTION.replace("#section", hash_)}; await load(); {LAND};
        await respond(0, true, false, {{ chapter_index: 0, scroll_percent: 0.2 }}); saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == [600, [["read"], ["beacon", 0.6]]]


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


@pytest.mark.parametrize("target, jump", [("#highlight-x", "jumpToLinkedHighlight"), ("#section", "jumpToLinkedAnchor")])
@pytest.mark.parametrize("then, expected", [
    ("closeInlineEditor(note, true)", True),
    ("scrollBy(300); closeInlineEditor(note, true)", False),  # the reader went elsewhere
])
def test_opening_a_link_does_not_scroll_away_from_a_note_being_edited(target, jump, then, expected):
    steps = f"""{NOTE}; const jumps = [];
        globalThis.scrollToHighlightFromHash = scrollToAnchor = () => jumps.push(main.scrollTop);
        globalThis.updateActiveTOCItem = () => {{}};
        window.location.hash = '{target}'; restoreScrollPosition({jump}());
        openInlineEditor(note, 'h'); await load(); await settled();
        editorClosed()"""  # something else waiting for it must not get in the way
    assert open_chapter(steps, "jumps") == []
    assert open_chapter(f"{steps}; {then}; await settled()", "jumps.length === 1") is expected


@pytest.mark.parametrize("target, jump", [("#highlight-x", "jumpToLinkedHighlight()"), ("#section", "anchorJump")])
def test_editing_a_note_does_not_block_saving_for_good_on_a_link(target, jump):
    steps = f"""{NOTE}; const wait = setTimeout; globalThis.setTimeout = (f, ms) => wait(f, ms === 5000 ? 0 : ms);
        window.location.hash = '{target}'; anchorJump = jumpToLinkedAnchor(); restoreScrollPosition({jump});
        openInlineEditor(note, 'h');
        await load(); await settled(); emit('scrollend'); await settled()"""
    assert open_chapter(steps, "scrollRestored") is True


# `edit` types, and `answer(i, ok)` responds to the i-th write. The server's copy is `server`.
WRITES = f"""{NOTE}; const writes = [], kept = [], answers = [], record = {{ id: 'h', note: 'old', tags: [] }};
    let server = 'old', removed = false;
    globalThis.saveInlineNoteToServer = saveNoteForReal;
    globalThis.updateHighlightMarkMetadata = globalThis.renderBulkTagSuggestions = () => {{}};
    globalThis.findHighlightById = id => id === record.id ? record : undefined;
    globalThis.fetch = (url, {{ body, keepalive }}) => {{
        const text = JSON.parse(body).note;
        writes.push(text); kept.push(keepalive);
        return new Promise((resolve, reject) => answers.push(async ok => {{
            if (ok) server = text;
            if (ok === null) reject(new Error('offline'));
            else resolve({{ ok, json: async () => ok ? {{ success: true, highlight: {{ id: 'h', note: text }} }} : {{ detail: 'no' }} }});
            await settled();
        }}));
    }};
    const answer = (i, ok = true) => answers[i](ok);
    note.remove = () => {{ removed = true; }};
    const open = () => openInlineEditor(note, 'h'), close = () => closeInlineEditor(note, true);
    const edit = text => {{ note.querySelector().value = text; note.type(); }};
    const status = () => note.label.dataset.saveStatus"""


def write_notes(steps: str, result: str):
    setup = OPENING_CHAPTER + "const saveNoteForReal = saveInlineNoteToServer;"
    return run_js(f"(async () => {{ {WRITES}; {steps}; return {result}; }})()", setup)


@pytest.mark.parametrize("steps, expected", [
    ("", []),  # it may be newer on the server by now
    ("edit('new')", ["new"]),
    ("edit('')", [""]),
    ("edit('new'); saveNoteDraft('h'); await answer(0)", ["new"]),  # autosaved while open
])
def test_only_edited_notes_are_written(steps, expected):
    assert write_notes(f"open(); {steps}; close(); await settled()", "writes") == expected


def test_a_new_note_closed_without_typing_is_removed_but_not_written():
    assert write_notes("record.note = ''; open(); close()", "[removed, writes]") == [True, []]


@pytest.mark.parametrize("failure", ["false", "null"])
def test_an_edit_that_was_not_saved_says_so_and_is_saved_by_closing_it_again(failure):
    steps = f"open(); edit('new'); close(); const pending = status(); await answer(0, {failure})"
    # Shown as unsaved, and not taken for what the server has.
    assert write_notes(steps, "[pending, status(), record.note]") == ["Saving…", "Not saved", "old"]
    steps += "; open(); const shown = note.querySelector().value; close(); await answer(1)"
    assert write_notes(steps, "[shown, writes, server, status(), record.note]") \
        == ["new", ["new", "new"], "new", "Saved", "new"]
    assert write_notes(f"{steps}; open(); close()", "writes.length") == 2  # nothing left to save


def test_an_emptied_note_stays_until_that_is_saved():
    steps = "open(); edit(''); close(); await answer(0, null)"
    assert write_notes(steps, "[removed, status()]") == [False, "Not saved"]
    assert write_notes(f"{steps}; open(); close(); await answer(1)", "[removed, server]") == [True, ""]


def test_reopening_a_note_before_its_save_is_answered_shows_the_new_text():
    steps = "open(); edit('new'); close(); open(); const shown = note.querySelector().value; close(); await answer(0)"
    assert write_notes(steps, "[shown, writes, record.note]") == ["new", ["new"], "new"]


@pytest.mark.parametrize("ok", ["true", "false"])
def test_a_note_changed_while_saving_is_saved_after_that(ok):
    # Never both at once: the older text could arrive last.
    steps = "open(); edit('a'); saveNoteDraft('h'); edit('ab'); close(); await settled()"
    assert write_notes(steps, "writes") == ["a"]
    steps += f"; await answer(0, {ok})"
    assert write_notes(steps, "[writes, status()]") == [["a", "ab"], "Saving…"]
    assert write_notes(f"{steps}; await answer(1)", "[server, record.note, status(), noteDrafts.size]") \
        == ["ab", "ab", "Saved", 0]


def test_leaving_the_page_saves_what_is_not_saved_yet():
    # The browser finishes the request after the page is gone.
    assert write_notes("open(); edit('a'); saveDraftsOnLeaving()", "[writes, kept]") == [["a"], [True]]
    assert write_notes("open(); edit('a'); saveNoteDraft('h'); await answer(0, null); saveDraftsOnLeaving()", "writes") \
        == ["a", "a"]
    assert write_notes("open(); close(); saveDraftsOnLeaving()", "writes") == []


def test_leaving_the_page_while_a_note_is_saved_sends_nothing_that_could_be_overtaken():
    steps = "open(); edit('a'); saveNoteDraft('h'); edit('ab'); saveDraftsOnLeaving()"
    assert write_notes(steps, "[writes, kept]") == [["a"], [True]]
    # Staying after all (or coming back to this page), the rest follows in order.
    assert write_notes(f"{steps}; await answer(0); await answer(1)", "[writes, server, status()]") \
        == [["a", "ab"], "ab", "Saved"]


def test_notes_too_long_to_outlive_the_page_are_still_saved():
    # Browsers refuse keepalive requests over 64 KB.
    assert write_notes("open(); edit('é'.repeat(70000)); close()", "kept") == [False]


def test_the_save_status_is_rendered_by_the_element_that_has_it():
    # attr() only sees the attributes of the element the text is generated for.
    css = SCRIPT.with_suffix(".css").read_text(encoding="utf-8")
    assert re.findall(r"([^{}]*?)\s*\{[^}]*attr\(data-save-status\)", css) \
        == ["\n.inline-note .inline-note-label[data-save-status]::after"]


# The page was rendered with 'old' while the save of 'new' was on its way.
REFRESH = """READER.highlights = [record];
    globalThis.updateInlineNote = (id, text) => shown.push(text);
    const shown = [], reads = [], save = globalThis.fetch;
    globalThis.fetch = (url, options) => options ? save(url, options)
        : new Promise((resolve, reject) => reads.push({ resolve, reject }));
    const arrive = async (note = 'new') => {
        reads[0].resolve({ json: async () => ({ highlights: [{ id: 'h', note }, { id: 'other', note: 'x' }] }) });
        await settled();
    }"""


@pytest.mark.parametrize("setup", ["navigationType = 'reload'", "navigationType = 'back_forward'",
                                   "document.wasDiscarded = true", "document.referrer = window.location.href"])
def test_a_note_saved_while_the_page_was_rendered_is_shown(setup):
    steps = f"{REFRESH}; {setup}; refreshNotes(); await settled(); const early = reads.length; await load()"
    assert write_notes(f"{steps}; await arrive()", "[early, shown, record.note, writes]") == [0, ["new"], "new", []]
    assert write_notes(f"{steps}; await arrive('old')", "shown") == []
    assert write_notes(f"{steps}; reads[0].reject(new Error('offline')); await settled()", "record.note") == "old"


def test_opening_a_book_does_not_ask_for_notes_again():
    assert write_notes(f"{REFRESH}; refreshNotes(); await load()", "reads.length") == 0


def test_a_refreshed_note_that_is_already_open_can_be_edited_from_its_new_text():
    steps = f"{REFRESH}; navigationType = 'reload'; refreshNotes(); await load(); open(); await arrive()"
    assert write_notes(steps, "[note.querySelector().value, shown]") == ["new", []]
    assert write_notes(f"{steps}; close()", "writes") == []


@pytest.mark.parametrize("edits", ["open(); edit('mine')", "open(); edit('mine'); close(); await answer(0)"])
def test_refreshing_notes_does_not_undo_edits_made_meanwhile(edits):
    steps = f"{REFRESH}; navigationType = 'reload'; refreshNotes(); await load(); {edits}; await arrive()"
    assert write_notes(steps, "[note.querySelector().value, shown]") == ["mine", []]


def test_a_highlight_deleted_while_its_note_is_saved_stays_deleted():
    steps = """globalThis.removeInlineNote = globalThis.unwrapHighlightMarks = globalThis.updateBulkHighlightToolbar = () => {};
        globalThis.selectedHighlightIds = new Set(); globalThis.lastHighlightId = globalThis.currentHighlightId = null;
        globalThis.loadedHighlights = [record];
        globalThis.findHighlightById = id => loadedHighlights.find(h => h.id === id);
        open(); edit('new'); close(); removeHighlightLocally('h'); await answer(0, false); saveDraftsOnLeaving()"""
    assert write_notes(steps, "[loadedHighlights, writes]") == [[], ["new"]]


def test_tagging_highlights_leaves_their_notes_alone():
    # The response was made before the note was saved.
    steps = """globalThis.selectedHighlightIds = new Set(['h']); globalThis.currentHighlightId = null;
        globalThis.parseHighlightTagInput = () => ['tag'];
        record.note = 'new'; open(); edit('newer');
        globalThis.fetch = async () => ({ ok: true, json: async () => (
            { success: true, updated_highlights: [{ id: 'h', note: 'old', tags: ['tag'] }] }) });
        await applyBulkTags()"""
    assert write_notes(steps, "[record.note, record.tags, note.querySelector().value, noteDrafts.get('h')]") \
        == ["new", ["tag"], "newer", "newer"]


# Read-aloud starts at a paragraph `top` px down that is taller than the window.
READ_ALOUD = """
    main.getBoundingClientRect = () => ({{ top: 0, bottom: 100, height: 100 }});
    const element = {{ getBoundingClientRect: () => ({{ top: {top} - main.scrollTop, bottom: {top} + 200 - main.scrollTop }}) }};
    ({{ state: {{ segments: [{{ element }}] }}, {method} }}).scrollToSegment(0)"""


@pytest.mark.parametrize("top, expected", [
    (10, [700, [["read"], ["beacon", 0.7]]]),  # nowhere to scroll to: not a new position
    (430, [400, [["read"], ["beacon", 0.4]]]),
])
def test_read_aloud_replaces_the_saved_position_only_if_it_scrolls(top, expected):
    player = SCRIPT.with_name("tts") / "tts-player.js"
    method = re.search(r"^    scrollToSegment: .*?^    }", player.read_text(encoding="utf-8"), re.M | re.S).group(0)
    steps = f"""navigationType = 'reload'; restoreScrollPosition(null); await load();
        {READ_ALOUD.format(top=top, method=method)}; await settled(); saveProgress(true);
        animate(); emit('scrollend'); await settled(); await {POSITION}; saveProgress(true)"""
    assert open_chapter(steps, "[main.scrollTop, sent]") == expected


@pytest.mark.parametrize("link", ["hash = '#highlight-x'", "search = '?search=word'"])
@pytest.mark.parametrize("early", [True, False])
def test_scrolling_away_from_a_stalled_link_allows_saving(link, early):
    scroll, load = "scrollBy(300)", "await load()"
    steps = "; ".join([scroll, load] if early else [load, scroll])
    steps = f"""window.location.{link}; restoreScrollPosition(linkJump); saveProgress(true); {steps};
        await settled(); saveProgress(true)"""  # may still be moving: no scrollend yet
    # The late jump checks latestJump before it scrolls.
    assert open_chapter(steps, "[sent, latestJump?.kind]") == [[["beacon", 0.3]], "scroll"]


def test_scrolling_after_giving_up_on_a_link_still_stops_its_late_jump():
    steps = """const wait = setTimeout; globalThis.setTimeout = (f, ms) => wait(f, ms === 5000 ? 0 : ms);
        window.location.hash = '#highlight-x'; restoreScrollPosition(linkJump); await load();
        await settled(); scrollBy(300)"""
    assert open_chapter(steps, "latestJump?.kind") == "scroll"


# Pulling past the top on iOS stretches the page there, then it comes back.
@pytest.mark.parametrize("opening", [
    "window.location.hash = '#highlight-x'; restoreScrollPosition(linkJump); await load()",
    "navigationType = 'reload'; restoreScrollPosition(null); await load()",
    "navigationType = 'reload'; restoreScrollPosition(null); await load(); openInlineEditor(note, 'h')",
])
def test_elastic_overscroll_is_not_scrolling_away(opening):
    steps = f"{NOTE}; {opening}; scrollBy(-60); scrollBy(30); scrollBy(30)"
    assert open_chapter(steps, "latestJump") is None
    assert open_chapter(f"{steps}; scrollBy(300)", "latestJump?.kind") == "scroll"


def test_scroll_positions_ignore_elastic_overscroll():
    steps = "const at = top => { main.scrollTop = top; return [getScrollLayout().top, canScrollTo(0), canScrollTo(2000)]; }"
    assert open_chapter(steps, "[at(-60), at(1060)]") == [[0, False, True], [1000, True, False]]


def test_a_link_with_an_anchor_ignores_the_browsers_own_scrolling():
    steps = """window.location.search = '?search=word'; window.location.hash = '#section';
        restoreScrollPosition(linkJump); scrollBy(300); await load(); saveProgress(true)"""
    assert open_chapter(steps, "[sent, latestJump]") == [[], None]


def test_highlights_come_with_the_page():
    steps = """
        globalThis.loadedHighlights = []; globalThis.crossChapterResults = null;
        const marks = [], suggest = [];
        globalThis.applyHighlightsToDOM = highlights => marks.push(...highlights.map(h => [h.id, h.note, h.tags]));
        globalThis.renderBulkTagSuggestions = () => suggest.push(loadedHighlights.length);
        READER.highlights = [{ id: 'a', note: null, tags: [' X '] }, { id: 'b', note: 'mine' }];
        await loadHighlights()"""
    assert run_js(f"(async () => {{ {steps}; return [marks, suggest, sent]; }})()") \
        == [[["a", "", ["x"]], ["b", "mine", []]], [2], []]


# Search responses list one local match per entry; records which index is scrolled to.
SEARCHING = """
    const element = { classList: { add() {}, remove() {} } };
    Object.assign(globalThis, {
        document: { getElementById: () => element }, searchAbortController: null, searchCurrentIndex: -1,
        searchRanges: [], flatResults: [], crossChapterResults: null, scrolls: [],
        clearInChapterHighlights() {}, highlightInChapter() {}, renderResultsPanel() {},
        updateSearchUI() {}, highlightActiveResult() {}, scrollToCurrentMatch() { scrolls.push(searchCurrentIndex); },
    });
    const found = () => respond(0, true, false, { results: [{ chapter_index: 0, matches: [{}, {}, {}, {}] }] })"""


@pytest.mark.parametrize("jump, expected", [("", [0]), ("startReaderJump('anchor')", [])])
def test_late_search_results_do_not_undo_a_newer_jump(jump, expected):
    steps = f"{SEARCHING}; performSearch('word'); {jump}; await found()"
    assert run_js(f"(async () => {{ {steps}; return scrolls; }})()") == expected


def test_opening_a_search_link_does_not_scroll_away_from_a_note_being_edited():
    steps = f"""{SEARCHING}; globalThis.window = {{ location: {{ search: '?search=word&si=3' }} }};
        activeInlineEditor = {{}}; const opened = restoreSearch();
        await new Promise(resolve => setTimeout(resolve, 250)); await found(); const whileEditing = [...scrolls];
        activeInlineEditor = null; editorWaiters.forEach(f => f()); await opened"""
    assert run_js(f"(async () => {{ {steps}; return [whileEditing, scrolls, searchCurrentIndex]; }})()") == [[], [3], 3]


@pytest.mark.parametrize("before, after, scrolls", [
    ("", "", [3]), ("startReaderJump('scroll')", "", []), ("", "startReaderJump('scroll')", []),
])
def test_scrolling_away_from_a_search_link_only_selects_its_match(before, after, scrolls):
    # `before` happens while the link still waits to search, `after` during its request.
    steps = f"""{SEARCHING}; globalThis.window = {{ location: {{ search: '?search=word&si=3' }} }};
        const opened = restoreSearch(); {before};
        await new Promise(resolve => setTimeout(resolve, 250)); {after}; await found(); await opened"""
    assert run_js(f"(async () => {{ {steps}; return [scrolls, searchCurrentIndex]; }})()") == [scrolls, 3]
