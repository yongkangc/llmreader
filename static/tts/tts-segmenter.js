/**
 * Splits a chapter into sentences to read aloud.
 *
 * A sentence is { text, parts, paragraph }. `text` is what gets spoken. Each part says where a
 * piece of it is: characters start to end of an element's own text (see ownTextNodes), and where
 * the piece begins in `text`. These positions stay right when highlights and notes are added to
 * or removed from the page, which text nodes and ranges would not.
 */
const TtsSegmenter = {
    // Elements within a line of text; all others start a new paragraph
    INLINE: new Set(('A ABBR B BDI BDO BIG CITE CODE DEL DFN EM FONT I INS KBD LABEL MARK Q RB RUBY S SAMP SMALL SPAN STRIKE '
        + 'STRONG SUB SUP TIME TT U VAR WBR').split(' ')),
    NOT_READ: 'pre, script, style, nav, svg, math, noscript, template, rt, rp, button, select, textarea, .inline-note, .note-editor',
    NOTE_NUMBER: /^\s*[[(]?[\d*†‡§]+[\])]?\s*$/,

    // Longer sentences are read in pieces: some voices stop after about 15 seconds, and it is
    // hard to find your place in them.
    MAX_LENGTH: 220,
    MAX_LENGTH_CJK: 80, // Chinese, Japanese and Korean say more with each character
    CJK: /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/,

    // Full stops that don't end a sentence. Those that can, like "etc." and "Inc.", are left out.
    ABBREVIATION: /(?:^|[\s("'“‘[])(?:Mr|Mrs|Ms|Dr|Prof|St|Gen|Col|Sgt|Capt|Lt|Sen|Gov|Rev|Hon|vs|cf|viz|e\.g|i\.e|approx|(?:\p{Lu}\.)*\p{Lu})\.$/u,
    ABBREVIATION_BEFORE_NUMBER: /(?:^|[\s(["'“‘])(?:No|Nos|Fig|Figs|Eq|Vol|Ch|Sec|Art|pp?|c|ca)\.$/i,

    /** All sentences of the chapter, in reading order. */
    segment(content) {
        return this.paragraphs(content).flatMap((runs, paragraph) => this.splitParagraph(runs, paragraph));
    },

    acceptNode(node) {
        if (node.nodeType === Node.TEXT_NODE || node.tagName === 'BR') return NodeFilter.FILTER_ACCEPT;
        const isSkipped = node.matches(this.NOT_READ)
            // The number of a footnote, not e.g. an exponent
            || (node.tagName === 'SUP' && this.NOTE_NUMBER.test(node.textContent) && (node.closest('a') || node.querySelector('a')));
        return isSkipped ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_SKIP;
    },

    /** A line break counts as one character, or it would join the words around it. */
    textOf(node) {
        return node.tagName === 'BR' ? '\n' : node.data;
    },

    textWalker(root) {
        return document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, { acceptNode: node => this.acceptNode(node) });
    },

    paragraphOf(node) {
        let element = node.parentElement;
        while (this.INLINE.has(element.tagName)) element = element.parentElement;
        return element;
    },

    /** Lists of { element, start, end, text }, each a run of text without other paragraphs in between. */
    paragraphs(content) {
        const lengths = new Map(); // of the elements' own text so far
        const runs = [];
        const walker = this.textWalker(content);
        while (walker.nextNode()) {
            const node = walker.currentNode;
            const text = this.textOf(node);
            const element = this.paragraphOf(node);
            const start = lengths.get(element) ?? 0;
            lengths.set(element, start + text.length);
            let run = runs[runs.length - 1];
            if (run?.element !== element) {
                // Whitespace between paragraphs belongs to the element around them
                if (!text.trim()) continue;
                run = { element, start, end: start, text: '', isCode: true };
                runs.push(run);
            }
            run.text += text;
            run.end += text.length;
            run.isCode &&= !text.trim() || !!node.parentElement.closest('code, samp, kbd');
        }

        const paragraphs = [];
        for (const run of runs) {
            if (run.isCode || /^T[DH]$/.test(run.element.tagName) || !/[\p{L}\p{N}]/u.test(run.text)) continue;
            const previous = paragraphs[paragraphs.length - 1];
            if (previous && this.continues(previous[previous.length - 1], run)) previous.push(run);
            else paragraphs.push([run]);
        }
        return paragraphs;
    },

    /** Whether a paragraph goes on with the sentence of the one before, as in many converted PDFs. */
    continues(before, run) {
        const isPlain = ({ element }) => element.tagName === 'P' || element.tagName === 'DIV';
        return isPlain(before) && isPlain(run) && /^\s*\p{Ll}/u.test(run.text) && !/[.!?:;…]["'”’)\]]*\s*$/.test(before.text);
    },

    /**
     * Text as it is spoken: whitespace collapsed and soft hyphens removed. `positions` has the
     * place in the original of each character, and of the end.
     */
    clean(raw) {
        const chars = [];
        const positions = [];
        for (let i = 0; i < raw.length; i++) {
            const char = raw[i];
            if (char === '\u00AD') continue;
            const isSpace = /\s/.test(char);
            if (isSpace && (!chars.length || chars[chars.length - 1] === ' ')) continue;
            chars.push(isSpace ? ' ' : char);
            positions.push(i);
        }
        if (chars[chars.length - 1] === ' ') {
            chars.pop();
            positions.pop();
        }
        positions.push(chars.length ? positions[positions.length - 1] + 1 : 0);
        return { text: chars.join(''), positions };
    },

    splitParagraph(runs, paragraph) {
        let text = '';
        const pieces = runs.map(run => {
            const cleaned = this.clean(run.text);
            if (text) text += ' ';
            const offset = text.length;
            text += cleaned.text;
            return { run, offset, ...cleaned, end: text.length };
        });

        return this.splitText(text).map(([start, end]) => ({
            paragraph,
            text: text.slice(start, end),
            parts: pieces.filter(piece => piece.offset < end && piece.end > start).map(piece => {
                const from = Math.max(start, piece.offset);
                const to = Math.min(end, piece.end);
                return {
                    element: piece.run.element,
                    start: piece.run.start + piece.positions[from - piece.offset],
                    end: piece.run.start + piece.positions[to - piece.offset - 1] + 1,
                    textStart: from - start
                };
            })
        }));
    },

    /** [start, end] of each sentence in clean text. */
    splitText(text) {
        const sentences = [];
        for (let [start, end] of this.roughSentences(text)) {
            while (start < end && text[start] === ' ') start++;
            while (end > start && text[end - 1] === ' ') end--;
            if (start === end) continue;
            const previous = sentences[sentences.length - 1];
            if (previous && !this.isBreak(text.slice(previous[0], previous[1]), text.slice(start, end))) previous[1] = end;
            else sentences.push([start, end]);
        }
        return sentences.flatMap(([start, end]) => this.splitLong(text, start, end));
    },

    roughSentences(text) {
        if (typeof Intl !== 'undefined' && Intl.Segmenter) {
            this.sentenceSegmenter ??= new Intl.Segmenter(undefined, { granularity: 'sentence' });
            return Array.from(this.sentenceSegmenter.segment(text), ({ index, segment }) => [index, index + segment.length]);
        }
        return Array.from(text.matchAll(/.+?(?:[.!?…]+["'”’)\]]*(?=\s|$)|[。！？]+[”’」』）]*|$)/g), match => [match.index, match.index + match[0].length]);
    },

    /** Whether a sentence really ends between these two pieces. */
    isBreak(before, after) {
        if (/^\p{Ll}/u.test(after)) return false; // “Why?” he asked.
        if (!/[\p{L}\p{N}]/u.test(after)) return false; // a closing quote or bracket
        if (!/\p{L}/u.test(before) && before.length < 8) return false; // the number of a heading or list item
        if (/^\d/.test(after) && this.ABBREVIATION_BEFORE_NUMBER.test(before)) return false;
        return !this.ABBREVIATION.test(before);
    },

    /** Split at a pause, or else between words. */
    splitLong(text, start, end) {
        const pieces = [];
        const isCJK = this.CJK.test(text.slice(start, end));
        const maxLength = isCJK ? this.MAX_LENGTH_CJK : this.MAX_LENGTH;
        while (end - start > maxLength) {
            const window = text.slice(start, start + maxLength);
            const pause = Math.max(...['; ', ': ', ', ', ' – ', ' — ', '—', '，', '、', '；', '：'].map(mark => {
                const at = window.lastIndexOf(mark);
                return at < 0 ? -1 : at + mark.trimEnd().length;
            }));
            let at = pause > maxLength / 3 ? pause : window.lastIndexOf(' ');
            if (at <= 0) at = isCJK ? maxLength : text.indexOf(' ', start) - start; // no spaces, or a long web address
            if (at <= 0 || start + at >= end) break;
            pieces.push([start, start + at]);
            start += at;
            while (text[start] === ' ') start++;
        }
        pieces.push([start, end]);
        return pieces;
    },

    // ===== From sentences to places on the page =====

    /** The text nodes and line breaks read as part of an element itself, not of a paragraph inside it. */
    ownTextNodes(element) {
        const nodes = [];
        const walker = this.textWalker(element);
        while (walker.nextNode()) {
            if (this.paragraphOf(walker.currentNode) === element) nodes.push(walker.currentNode);
        }
        return nodes;
    },

    range(element, start, end) {
        const range = document.createRange();
        let position = 0;
        let hasStart = false;
        for (const node of this.ownTextNodes(element)) {
            const { length } = this.textOf(node);
            if (!hasStart && start < position + length) {
                range.setStart(node, start - position);
                hasStart = true;
            }
            if (hasStart && end <= position + length) {
                range.setEnd(node, end - position);
                return range;
            }
            position += length;
        }
        return null;
    },

    sentenceRanges(sentence) {
        return sentence.parts.map(part => this.range(part.element, part.start, part.end)).filter(Boolean);
    },

    /** Range of the word at an index in the sentence's spoken text. */
    wordRange(sentence, charIndex) {
        const word = sentence.text.slice(charIndex).match(/^\s*(\S+)/);
        const part = sentence.parts.findLast(({ textStart }) => textStart <= charIndex);
        if (!word || !part) return null;
        const raw = this.ownTextNodes(part.element).map(node => this.textOf(node)).join('').slice(part.start, part.end);
        const { positions } = this.clean(raw);
        const end = charIndex + word[0].length - part.textStart;
        const start = end - word[1].length;
        if (end >= positions.length) return null;
        return this.range(part.element, part.start + positions[start], part.start + positions[end - 1] + 1);
    },

    /** Index of the sentence at a place in the page's text, or -1. */
    sentenceAt(sentences, node, offset) {
        if (node?.nodeType !== Node.TEXT_NODE) return -1;
        const element = this.paragraphOf(node);
        let position = offset;
        for (const own of this.ownTextNodes(element)) {
            if (own === node) break;
            position += this.textOf(own).length;
        }
        // The space after a sentence belongs to it
        let found = -1;
        sentences.forEach(({ parts }, i) => {
            if (parts.some(part => part.element === element && part.start <= position)) found = i;
        });
        return found;
    },

    /** Index of the first sentence that starts, or is still going on, below `top` in the window. */
    firstVisible(sentences, top) {
        const isBelow = box => box.getBoundingClientRect().bottom > top;
        const isSentenceBelow = i => this.sentenceRanges(sentences[i]).some(isBelow);
        const elementAt = i => sentences[i]?.parts[sentences[i].parts.length - 1].element;
        let first = 0;
        while (first < sentences.length) {
            const element = elementAt(first);
            let last = first;
            while (elementAt(last + 1) === element) last++;
            // The element can also hold paragraphs further down, so look at its last sentence too
            if (isBelow(element) && isSentenceBelow(last)) {
                // By halves: one element can have thousands of sentences
                while (first < last) {
                    const middle = (first + last) >> 1;
                    if (isSentenceBelow(middle)) last = middle;
                    else first = middle + 1;
                }
                return first;
            }
            first = last + 1;
        }
        return -1;
    }
};
