"""Runs the read-aloud scripts in Node against minimal browser stand-ins."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

TTS = Path(__file__).resolve().parents[1] / "static" / "tts"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

# h('p', 'text', h('em', 'more')) builds an element; only what the segmenter uses is implemented.
FAKE_DOM = """
globalThis.Node = { TEXT_NODE: 3 };
globalThis.NodeFilter = { FILTER_ACCEPT: 1, FILTER_REJECT: 2, FILTER_SKIP: 3, SHOW_TEXT: 4, SHOW_ELEMENT: 1 };
class Text {
    nodeType = 3;
    constructor(data) { this.data = data; }
    get length() { return this.data.length; }
    get textContent() { return this.data; }
}
class Element {
    nodeType = 1;
    constructor(name, children) {
        [this.tagName, this.className] = name.toUpperCase().split('.');
        this.children = children;
        children.forEach(child => { child.parentElement = this; });
    }
    get textContent() { return this.children.map(child => child.textContent).join(''); }
    matches(selector) {
        return selector.split(/,\\s*/).some(part => part.startsWith('.')
            ? this.className === part.slice(1).toUpperCase() : this.tagName === part.toUpperCase());
    }
    closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector) ?? null; }
    querySelector(selector) {
        for (const child of this.children) {
            if (child.nodeType === 1 && child.matches(selector)) return child;
            const found = child.querySelector?.(selector);
            if (found) return found;
        }
        return null;
    }
}
const h = (name, ...children) => new Element(name, children.map(child => typeof child === 'string' ? new Text(child) : child));
globalThis.document = {
    createTreeWalker(root, show, filter) {
        const nodes = [];
        (function visit(element) {
            for (const node of element.children) {
                const result = filter.acceptNode(node);
                if (result === NodeFilter.FILTER_ACCEPT) nodes.push(node);
                if (result !== NodeFilter.FILTER_REJECT && node.nodeType === 1) visit(node);
            }
        })(root);
        let i = -1;
        return { nextNode: () => nodes[++i] ?? null, get currentNode() { return nodes[i]; } };
    },
    createRange: () => ({
        setStart(node, offset) { this.start = [node, offset]; },
        setEnd(node, offset) { this.end = [node, offset]; }
    })
};
const rangeText = (element, range) => {
    const nodes = TtsSegmenter.ownTextNodes(element);
    const from = nodes.indexOf(range.start[0]), to = nodes.indexOf(range.end[0]);
    return nodes.slice(from, to + 1).map((node, i) => node.data.slice(
        i === 0 ? range.start[1] : 0, i === to - from ? range.end[1] : undefined)).join('');
};
const texts = content => TtsSegmenter.segment(content).map(({ text }) => text);
"""

FAKE_SPEECH = """
globalThis.window = globalThis;
Object.defineProperty(globalThis, 'navigator', { value: { language: 'en-US', onLine: true }, configurable: true });
globalThis.SpeechSynthesisUtterance = class extends EventTarget { constructor(text) { super(); this.text = text; } };
const spoken = [];
let voices = [];
globalThis.speechSynthesis = {
    speaking: false, getVoices: () => voices, cancel() {}, resume() {}, speak(utterance) { spoken.push(utterance); }
};
const send = (utterance, type, values = {}) => utterance.dispatchEvent(Object.assign(new Event(type), values));
const seen = [];
const options = {
    rate: 1, pitch: 1, voice: null, lang: 'en',
    onSentence: index => seen.push(index), onWord: at => seen.push(`word ${at}`),
    onEnd: () => seen.push('end'), onError: code => seen.push(`error ${code}`)
};
"""


def run_js(script, setup, body):
    """Run `body` after a script and return what it passes to `done`."""
    code = "\n".join([
        setup, (TTS / script).read_text(),
        "const done = value => { console.log(JSON.stringify(value)); process.exit(0); };", body,
    ])
    result = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def segment(body):
    return run_js("tts-segmenter.js", FAKE_DOM, body)


def split(text):
    return segment(f"const text = {json.dumps(text)};"
                   "done(TtsSegmenter.splitText(text).map(([start, end]) => text.slice(start, end)));")


@pytest.mark.parametrize("sentences", [
    ["Mr. Smith met Dr. J. K. Lee at 3.5 p.m. on Monday.", "They left."],
    ["See Fig. 3 for more.", "No.", "I won't."],
    ["“Why?” he asked.", "“Go!”", "She left."],
    ["1. Introduction to things.", "It starts here."],
    ["The U.S. Army said so.", "He works at Acme Inc.", "She agreed."],
    ["他说：“你好。”", "然后走了。"],
])
def test_splits_text_into_sentences(sentences):
    joiner = "" if sentences[0][0] > "\u3000" else " "
    assert split(joiner.join(sentences)) == sentences


def test_long_sentences_are_split_at_pauses():
    text = "It started slowly, " + "and then it went on for a while, " * 12 + "until it ended."
    pieces = split(text)
    assert " ".join(pieces) == text
    assert all(len(piece) <= 220 for piece in pieces)
    assert all(piece.endswith(",") for piece in pieces[:-1])


def test_splitting_without_intl_segmenter():
    assert segment("delete Intl.Segmenter;"
                   "done(TtsSegmenter.splitText('One here. Two there? “Three!” Mr. Four.').length);") == 4


def test_reads_loose_text_but_not_code_notes_or_footnote_numbers():
    assert segment("""
        done(texts(h('div', 'Loose ', h('em', 'text'), ' here.', h('pre', 'x = 1;'),
            h('p', 'A claim.', h('sup', h('a', '12')), ' Ten', h('sup', '2'), ' is more.'),
            h('div.inline-note', 'My note.'), h('ul', h('li', 'An item'), h('li', h('p', 'Another'))),
            h('p', h('code', 'run();')), h('table', h('td', '42')), h('p', ' * * * '))));
    """) == ["Loose text here.", "A claim.", "Ten2 is more.", "An item", "Another"]


def test_a_sentence_can_go_on_in_the_next_paragraph():
    assert segment("""
        const sentences = TtsSegmenter.segment(h('div', h('p', 'It was a dark and'), h('p', 'stormy night. Rain fell.'),
            h('p', 'then a new one.')));
        done(sentences.map(({ text, parts, paragraph }) => [text, parts.length, paragraph]));
    """) == [["It was a dark and stormy night.", 2, 0], ["Rain fell.", 1, 0], ["then a new one.", 1, 1]]


def test_places_survive_highlights_added_to_the_text():
    assert segment("""
        const p = h('p', '  First one.  The sec\\u00ADond ', h('b', 'sentence'), ' is\\n here. ');
        const [, second] = TtsSegmenter.segment(h('div', p));
        const read = () => [rangeText(p, TtsSegmenter.sentenceRanges(second)[0]),
            rangeText(p, TtsSegmenter.wordRange(second, second.text.indexOf('second'))),
            rangeText(p, TtsSegmenter.wordRange(second, second.text.indexOf('here')))];
        const before = read();
        // Highlight a part of it, as the reader does
        const [first] = p.children;
        const mark = h('mark', first.data.slice(5, 20));
        mark.parentElement = p;
        const tail = Object.assign(new Text(first.data.slice(20)), { parentElement: p });
        first.data = first.data.slice(0, 5);
        p.children.splice(1, 0, mark, tail);
        done([second.text, before, read()]);
    """) == ["The second sentence is here."] + [
        ["The sec\u00adond sentence is\n here.", "sec\u00adond", "here."]] * 2


def test_finds_the_sentence_at_a_place():
    assert segment("""
        const p = h('p', 'One here. Two ', h('i', 'there'), '.');
        const content = h('div', p, h('pre', 'code'));
        const sentences = TtsSegmenter.segment(content);
        const at = (node, offset) => TtsSegmenter.sentenceAt(sentences, node, offset);
        done([at(p.children[0], 3), at(p.children[0], 11), at(p.children[1].children[0], 2), at(content.children[1].children[0], 1), at(null, 0)]);
    """) == [0, 1, 1, -1, -1]


def test_line_breaks_separate_words():
    assert segment("""
        const content = h('div', h('p', 'He left.', h('br'), 'She stayed'), h('p', 'Chapter 1', h('br'), 'The Beginning'));
        const sentences = TtsSegmenter.segment(content);
        const { element, start, end } = sentences[1].parts[0];
        done([sentences.map(({ text }) => text), rangeText(element, TtsSegmenter.range(element, start, end))]);
    """) == [["He left.", "She stayed", "Chapter 1 The Beginning"], "She stayed"]


def test_long_text_without_spaces():
    chinese = split("我们走了很远的路，" * 40)
    assert len(chinese) > 3 and all(len(piece) <= 80 and piece.endswith("，") for piece in chinese)
    address = "https://example.com/" + "a" * 300
    assert split(f"{address} is long. Next one.")[0].startswith(address)


def test_first_sentence_on_the_screen():
    # Loose text at the top of an element that also holds the paragraphs below it
    assert segment("""
        const content = h('div', 'Intro one. Intro two.', ...Array.from({ length: 9 }, (_, i) => h('p', `Paragraph ${i}.`)));
        const sentences = TtsSegmenter.segment(content);
        const box = bottom => ({ getBoundingClientRect: () => ({ bottom }) });
        content.getBoundingClientRect = box(1000).getBoundingClientRect;
        content.children.slice(1).forEach((p, i) => { p.getBoundingClientRect = box(100 * (i + 1)).getBoundingClientRect; });
        TtsSegmenter.sentenceRanges = sentence => [box(sentence.text.startsWith('Intro') ? (sentence.text.endsWith('one.') ? 5 : 10) : 100 * (Number(sentence.text.at(-2)) + 1))];
        done([0, 7, 350, 5000].map(top => TtsSegmenter.firstVisible(sentences, top)));
    """) == [0, 1, 5, -1]


def speak(body):
    return run_js("tts.js", FAKE_SPEECH, body)


def test_reads_on_and_ignores_what_was_cancelled():
    assert speak("""
        TtsEngine.read(['a', 'b', 'c'], 0, options);
        const [a, b] = spoken;
        send(a, 'start'); send(a, 'end'); send(a, 'end'); // some browsers say so twice
        send(spoken[1], 'boundary', { name: 'word', charIndex: 4 });
        TtsEngine.read(['a', 'b', 'c'], 2, options);
        send(b, 'error', { error: 'interrupted' }); send(b, 'end');
        const last = spoken[spoken.length - 1];
        send(last, 'start'); send(last, 'end'); send(last, 'end');
        done([seen, spoken.map(({ text }) => text)]);
    """) == [[1, "word 4", "end"], ["a", "b", "c", "c"]]


def test_reports_errors_and_speech_that_never_starts():
    assert speak("""
        TtsEngine.START_TIMEOUT = 10;
        TtsEngine.read(['a'], 0, options);
        send(spoken[0], 'error', { error: 'not-allowed' }); send(spoken[0], 'end');
        TtsEngine.read(['a'], 0, options);
        setTimeout(() => done(seen), 60);
    """) == ["error not-allowed", "error not-started"]


def test_a_voice_that_reads_nothing_does_not_run_through_the_book():
    assert speak("""
        TtsEngine.read(['a', 'b', 'c', 'd', 'e'], 0, options);
        for (let i = 0; i < 5; i++) if (spoken[i]) send(spoken[i], 'end');
        done(seen);
    """) == [1, 2, "error synthesis-failed"]


def test_an_error_in_the_next_sentence_waits_for_its_turn():
    assert speak("""
        TtsEngine.read(['a', 'b'], 0, options);
        send(spoken[0], 'start'); send(spoken[1], 'error', { error: 'network' });
        const before = [...seen];
        send(spoken[0], 'end');
        done([before, seen]);
    """) == [[], ["error network"]]


def test_goes_on_when_a_voice_gets_stuck():
    assert speak("""
        TtsEngine.START_TIMEOUT = 10; TtsEngine.CHARS_PER_SECOND = 1000;
        TtsEngine.read(['a', 'b'], 0, options);
        speechSynthesis.speaking = true;
        send(spoken[0], 'start');
        setTimeout(() => { TtsEngine.stop(); done(seen.slice(0, 1)); }, 60);
    """) == [1]


def test_voices_match_the_book_and_the_best_come_first():
    assert speak("""
        voices = [['Zarvox', 'en-US'], ['Fred', 'en-US'], ['Daniel', 'en_GB'], ['Samantha', 'en-US'],
            ['Ava (Premium)', 'en-US'], ['Aria Online (Natural)', 'en-US', false], ['Thomas', 'fr-FR']]
            .map(([name, lang, localService = true]) => ({ name, lang, localService, voiceURI: name }));
        const names = lang => TtsEngine.voicesFor(lang).map(({ name }) => name);
        const online = names('eng');
        navigator.onLine = false;
        done([online, names('en').at(-1), names('fr'), names('de'), names('')]);
    """) == [["Ava (Premium)", "Aria Online (Natural)", "Samantha", "Daniel", "Fred"],
             "Aria Online (Natural)", ["Thomas"], [], []]


FAKE_PLAYER = """
const store = () => { const data = {}; return { getItem: key => data[key] ?? null, setItem(key, value) { data[key] = String(value); }, removeItem(key) { delete data[key]; } }; };
globalThis.window = globalThis;
globalThis.localStorage = store();
globalThis.sessionStorage = store();
globalThis.READER = { root: '', nextIdx: 5 };
globalThis.location = { href: '', hash: '' };
const elements = {};
globalThis.document = { getElementById: id => elements[id] ??= { hidden: false } };
let available = [{ name: 'Best', voiceURI: 'best' }, { name: 'Other', voiceURI: 'other' }];
globalThis.TtsEngine = { isSupported: true, stop() {}, baseLanguage: () => 'en', voicesFor: () => available, voices: () => available, onVoicesChanged() {} };
"""

PLAYER = """
Object.assign(TtsPlayer, { bookId: 'b', chapterIndex: 4, language: 'en', main: { scrollTop: 0 },
    showSentence() { this.savePosition(); }, showState() {}, showMessage() {}, scrollToSentence() {} });
TtsPlayer.state.sentences = [0, 0, 0, 1, 1, 2].map((paragraph, i) => ({ text: `Sentence ${i}`, paragraph }));
"""


def play(body):
    return run_js("tts-player.js", FAKE_PLAYER, PLAYER + body)


def test_moves_by_sentence_and_paragraph():
    assert play("""
        const seen = [];
        const move = (by, step) => { TtsPlayer[by](step); seen.push(TtsPlayer.state.index); };
        move('moveBySentence', 1); move('moveByParagraph', 1); move('moveBySentence', 1); move('moveByParagraph', -1);
        move('moveByParagraph', -1); move('moveBySentence', -1);
        move('moveByParagraph', 1); move('moveByParagraph', 1); move('moveByParagraph', 1); move('moveBySentence', 1);
        done(seen);
    """) == [1, 3, 4, 3, 0, 0, 3, 5, 5, 5]


def test_a_finished_chapter_starts_over_next_time():
    assert play("""
        TtsPlayer.isOnScreen = () => true; TtsPlayer.rectOf = () => ({});
        TtsPlayer.moveTo(5);
        const before = [TtsPlayer.startIndex(false), TtsPlayer.startIndex(true)];
        TtsPlayer.onChapterEnd();
        done([...before, TtsPlayer.startIndex(false), location.href]);
    """) == [5, 0, 0, "/read/b/5"]


@pytest.mark.parametrize("left, starts", [
    ({"bookId": "b", "chapterIndex": 3}, True),
    ({"bookId": "b", "chapterIndex": 5}, True),
    ({"bookId": "b", "chapterIndex": 9}, False),
    ({"bookId": "other", "chapterIndex": 3}, False),
    ({"bookId": "b", "chapterIndex": 3, "time": 0}, False),
    (None, False),
])
def test_goes_on_reading_in_the_chapter_next_to_it(left, starts):
    assert play(f"""
        const left = {json.dumps(left)};
        sessionStorage.setItem('tts_continue', left ? JSON.stringify({{ time: Date.now(), ...left }}) : 'broken{{');
        let hasStarted = false;
        TtsPlayer.start = () => {{ hasStarted = true; }};
        TtsPlayer.continueFromLastChapter().then(() => done([hasStarted, sessionStorage.getItem('tts_continue')]));
    """) == [starts, None]


def test_uses_the_chosen_voice_while_it_is_there():
    assert play("""
        const voice = () => TtsPlayer.currentVoice()?.name ?? null;
        const seen = [voice()];
        localStorage.setItem('tts_voice_en', 'other'); seen.push(voice());
        available = available.slice(0, 1); seen.push(voice());
        available = []; seen.push(voice());
        done(seen);
    """) == ["Best", "Other", "Best", None]


def test_goes_on_when_the_reader_comes_back_from_another_app():
    assert play("""
        let plays = 0;
        TtsPlayer.play = () => { plays++; };
        TtsEngine.synth = { speaking: false };
        TtsPlayer.state.isPlaying = true;
        document.hidden = true;
        TtsPlayer.onError('interrupted'); TtsPlayer.onReturn();
        document.hidden = false;
        TtsPlayer.onReturn();
        setTimeout(() => {
            TtsPlayer.onError('interrupted'); // on the screen it stops
            done([plays, TtsPlayer.state.isPlaying]);
        }, 700);
    """) == [1, False]
