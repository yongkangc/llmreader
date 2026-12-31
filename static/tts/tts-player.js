/**
 * The read-aloud player: reads the chapter sentence by sentence, marks the one being read, and
 * lets the reader move between sentences with buttons, keys, the slider, or by tapping the text.
 */
const TtsPlayer = {
    CONTINUE_KEY: 'tts_continue', // set when the page is left while reading
    CONTINUE_WITHIN: 30000, // ms
    NOT_TAPPABLE: 'a, button, input, select, textarea, label, summary, img, video, audio, mark.highlight, .inline-note, .note-editor',

    state: {
        isActive: false,    // the player is open
        isPlaying: false,
        isFollowing: true,  // the page moves along; false once the reader scrolls away
        sentences: [],
        index: 0,
        word: null,         // position in the sentence of the word being read
        speed: 1,
        pitch: 1
    },
    secondsBefore: [0],     // time to read all before each sentence, at normal speed
    voiceInUse: null,
    wakeLock: null,
    isAutoScrolling: false, // the player is moving the page, not the reader
    isDismissing: false,    // the tap going on only closes something
    playTimer: null,
    scrollTimer: null,
    scrollFrame: null,
    markFrame: null,

    init() {
        this.bookId = READER.bookId;
        this.chapterIndex = READER.chapterIndex;
        this.language = READER.language || 'en';
        this.main = document.getElementById('main');
        this.content = document.getElementById('chapterContent');
        this.player = document.getElementById('ttsPlayer');
        this.settings = document.getElementById('ttsSettings');
        this.slider = document.getElementById('ttsSlider');
        const byId = id => document.getElementById(id);

        this.state.speed = parseFloat(localStorage.getItem('tts_speed')) || 1;
        this.state.pitch = parseFloat(localStorage.getItem('tts_pitch')) || 1;
        this.showSettings();
        TtsEngine.onVoicesChanged(() => this.onVoicesChanged());

        const onClick = (id, action) => byId(id).addEventListener('click', event => {
            action();
            // After a mouse click, Space should play or pause, not press the same button again
            if (event.detail) event.currentTarget.blur();
        });
        onClick('ttsBtn', () => this.toggle());
        onClick('ttsPlayPause', () => this.playPause());
        onClick('ttsPrevSentence', () => this.moveBySentence(-1));
        onClick('ttsNextSentence', () => this.moveBySentence(1));
        onClick('ttsPrevParagraph', () => this.moveByParagraph(-1));
        onClick('ttsNextParagraph', () => this.moveByParagraph(1));
        onClick('ttsClose', () => this.close());
        onClick('ttsFollow', () => this.follow());
        onClick('ttsSettingsBtn', () => this.toggleSettings());

        this.slider.addEventListener('input', () => this.moveTo(Number(this.slider.value)));
        byId('ttsVoice').addEventListener('change', event => {
            localStorage.setItem(this.voiceKey(), event.target.value);
            this.restart();
        });
        byId('ttsPitch').addEventListener('input', event => this.setPitch(Number(event.target.value)));
        byId('ttsSpeeds').addEventListener('click', event => {
            const button = event.target.closest('button');
            if (!button) return;
            this.setSpeed(Number(button.dataset.speed));
            if (event.detail) button.blur();
        });
        document.addEventListener('click', event => {
            if (!event.target.closest('#ttsSettings, #ttsSettingsBtn')) this.toggleSettings(false);
        });

        this.main.addEventListener('pointerdown', () => { this.isDismissing = this.hasSomethingToDismiss(); }, true);
        this.content.addEventListener('click', event => this.onTextClick(event));
        this.main.addEventListener('scroll', () => this.onScroll(), { passive: true });
        this.main.addEventListener('scrollend', () => this.onScrolled());
        ['wheel', 'touchmove', 'pointerdown'].forEach(type =>
            this.main.addEventListener(type, () => { this.isAutoScrolling = false; }, { passive: true }));
        // Highlights and notes added while reading replace the text that is marked
        this.contentObserver = new MutationObserver(() => {
            cancelAnimationFrame(this.markFrame);
            this.markFrame = requestAnimationFrame(() => this.mark());
        });

        // Before the reader's own keys, which would scroll the page
        document.addEventListener('keydown', event => this.onKey(event), true);
        document.addEventListener('keydown', event => this.onEscape(event));

        window.addEventListener('pagehide', () => this.onLeave());
        document.addEventListener('visibilitychange', () => this.onReturn());
        this.continueFromLastChapter();
    },

    // ===== Opening and closing =====

    toggle() {
        if (this.state.isActive) this.close();
        else this.start();
    },

    start({ isContinuing = false } = {}) {
        const { state } = this;
        state.sentences = TtsSegmenter.segment(this.content);
        state.isActive = true;
        this.secondsBefore = [0];
        state.sentences.forEach(({ text }, i) => this.secondsBefore.push(this.secondsBefore[i] + TtsEngine.seconds(text, 1)));
        this.slider.max = Math.max(0, state.sentences.length - 1);
        document.body.classList.add('tts-active');
        this.player.classList.add('visible');
        this.player.inert = false;
        this.contentObserver.observe(this.content, { childList: true, subtree: true });

        if (!TtsEngine.isSupported) this.showMessage("This browser can't read aloud");
        else if (!state.sentences.length) this.showMessage('This chapter has no text to read');
        else {
            state.index = this.startIndex(isContinuing);
            this.showHint();
            this.play();
        }
        this.showState();
    },

    /** The sentence reading stopped at if it is on the screen, or else the first one there. */
    startIndex(isContinuing) {
        const { sentences } = this.state;
        const saved = isContinuing ? -1 : this.savedIndex();
        if (saved >= 0 && this.isOnScreen(this.rectOf(saved))) return saved;
        if (this.main.scrollTop < 8) return 0;
        const first = TtsSegmenter.firstVisible(sentences, this.readingArea().top);
        return first < 0 ? sentences.length - 1 : first; // below the text there can be a picture
    },

    close() {
        this.pause();
        // Closed with the keyboard: go back to where it was opened
        if (this.player.contains(document.activeElement)) document.getElementById('ttsBtn').focus();
        this.state.isActive = false;
        this.state.sentences = [];
        this.contentObserver.disconnect();
        this.mark();
        this.setFollowing(true);
        this.hideHint();
        this.toggleSettings(false);
        this.player.classList.remove('visible');
        this.player.inert = true;
        document.body.classList.remove('tts-active');
        this.showState();
    },

    // ===== Playing =====

    play() {
        const { state } = this;
        if (!state.sentences.length || !TtsEngine.isSupported) return;
        clearTimeout(this.playTimer);
        state.isPlaying = true;
        this.showMessage('');
        this.showSentence();
        this.follow();
        this.voiceInUse = this.currentVoice();
        TtsEngine.read(state.sentences.map(({ text }) => text), state.index, {
            voice: this.voiceInUse,
            lang: this.language,
            rate: state.speed,
            pitch: state.pitch,
            onSentence: index => {
                state.index = index;
                this.showSentence();
                if (state.isFollowing) this.scrollToSentence();
                else if (this.isOnScreen(this.rectOf(index))) this.setFollowing(true); // caught up
            },
            onWord: charIndex => {
                state.word = charIndex;
                this.mark();
            },
            onEnd: () => this.onChapterEnd(),
            onError: code => this.onError(code)
        });
        this.showState();
    },

    /** Stops; playing again starts the same sentence over. */
    pause() {
        clearTimeout(this.playTimer);
        TtsEngine.stop();
        this.state.isPlaying = false;
        this.showState();
    },

    playPause() {
        if (this.state.isPlaying) this.pause();
        else this.play();
    },

    /** Read the current sentence again, e.g. with another voice. */
    restart() {
        if (this.state.isPlaying) this.moveTo(this.state.index);
    },

    onChapterEnd() {
        localStorage.removeItem(this.positionKey()); // next time from the start
        if (READER.nextIdx !== null) {
            // isPlaying stays on, so the next page goes on reading (see onLeave)
            window.location.href = `${READER.root}/read/${this.bookId}/${READER.nextIdx}`;
            return;
        }
        this.pause();
        this.state.index = 0;
        this.showSentence();
        localStorage.removeItem(this.positionKey());
        this.showMessage('End of the book');
    },

    onError(code) {
        if (document.hidden) return; // another app is open: see onReturn
        this.pause();
        const messages = {
            'not-allowed': 'Tap play to read aloud',
            'not-started': 'Tap play to read aloud',
            interrupted: 'Tap play to go on',
            canceled: 'Tap play to go on',
            network: 'This voice needs the internet. Try another one.'
        };
        this.showMessage(messages[code] ?? (TtsEngine.voices().length
            ? "This voice isn't working. Try another one." : 'This device has no voices to read with'));
    },

    onLeave() {
        const { isPlaying } = this.state;
        this.pause(); // or it would go on over the next page
        if (isPlaying) {
            sessionStorage.setItem(this.CONTINUE_KEY, JSON.stringify({ bookId: this.bookId, chapterIndex: this.chapterIndex, time: Date.now() }));
        }
    },

    /** Phones stop the voice when the screen locks or another app is opened. */
    onReturn() {
        if (document.hidden || !this.state.isPlaying) return;
        this.keepAwake();
        setTimeout(() => {
            if (!document.hidden && this.state.isPlaying && !TtsEngine.synth.speaking) this.play();
        }, 600);
    },

    /** Keep the screen on while reading: locking the phone would stop the voice. */
    async keepAwake() {
        if (!this.state.isPlaying) {
            this.wakeLock?.release();
            this.wakeLock = null;
            return;
        }
        if (this.wakeLock && !this.wakeLock.released) return;
        try {
            const lock = await navigator.wakeLock?.request('screen');
            this.wakeLock?.release();
            this.wakeLock = lock ?? null;
            if (!this.state.isPlaying) this.keepAwake();
        } catch {
            // Not allowed, e.g. to save power
        }
    },

    /** Go on reading when the page before was left for this chapter while reading. */
    async continueFromLastChapter() {
        const saved = this.parse(sessionStorage.getItem(this.CONTINUE_KEY));
        sessionStorage.removeItem(this.CONTINUE_KEY);
        if (!saved || saved.bookId !== this.bookId || Date.now() - saved.time > this.CONTINUE_WITHIN) return;
        if (Math.abs(saved.chapterIndex - this.chapterIndex) !== 1) return;
        await this.waitForVoices();
        // The page still has to jump to its anchor
        if (location.hash && document.readyState !== 'complete') await new Promise(resolve => window.addEventListener('load', resolve, { once: true }));
        if (this.state.isActive) return;
        this.start({ isContinuing: true });
        // Pages with only a picture don't stop the reading
        if (!this.state.sentences.length && saved.chapterIndex < this.chapterIndex && READER.nextIdx !== null) {
            this.state.isPlaying = true;
            this.onChapterEnd();
        }
    },

    /** The chosen voice can be missing right after the page opens. */
    waitForVoices() {
        return new Promise(resolve => {
            if (TtsEngine.voices().length) resolve();
            TtsEngine.onVoicesChanged(resolve);
            setTimeout(resolve, 1000);
        });
    },

    // ===== Moving =====

    moveTo(index) {
        const { state } = this;
        if (!state.sentences.length) return;
        state.index = Math.min(Math.max(index, 0), state.sentences.length - 1);
        this.showMessage('');
        this.showSentence();
        this.follow();
        if (!state.isPlaying) return;
        // Read once the reader stops: they may be pressing next several times
        TtsEngine.stop();
        clearTimeout(this.playTimer);
        this.playTimer = setTimeout(() => this.play(), 180);
    },

    moveBySentence(step) {
        const { sentences, index } = this.state;
        if (step < 0 || index < sentences.length - 1) this.moveTo(index + step);
    },

    /** Back goes to the start of this paragraph first. */
    moveByParagraph(step) {
        const { sentences, index } = this.state;
        if (!sentences.length) return;
        const startOf = i => sentences.findIndex(({ paragraph }) => paragraph === sentences[i].paragraph);
        if (step > 0) {
            const next = sentences.findIndex(({ paragraph }) => paragraph > sentences[index].paragraph);
            if (next >= 0) this.moveTo(next);
        } else {
            const start = startOf(index);
            this.moveTo(start < index || index === 0 ? start : startOf(index - 1));
        }
    },

    /** Whether a tap on the text now closes something, like a selection or a menu. */
    hasSomethingToDismiss() {
        return !getSelection().isCollapsed || !this.settings.hidden
            || document.body.classList.contains('sidebar-open')
            || !!document.querySelector('.highlight-popup.show, .note-editor.show');
    },

    onTextClick(event) {
        const { state } = this;
        if (!state.isActive || this.isDismissing || event.target.closest(this.NOT_TAPPABLE) || !getSelection().isCollapsed) return;
        const { clientX: x, clientY: y } = event;
        const position = document.caretPositionFromPoint?.(x, y);
        const range = position ? null : document.caretRangeFromPoint?.(x, y);
        const node = position?.offsetNode ?? range?.startContainer;
        const index = TtsSegmenter.sentenceAt(state.sentences, node, position?.offset ?? range?.startOffset);
        if (index < 0) return;
        // The nearest text is found for a click in the margin too
        const isOnText = this.rectsOf(index).some(rect =>
            x > rect.left - 8 && x < rect.right + 8 && y > rect.top - 8 && y < rect.bottom + 8);
        if (!isOnText) return;
        this.hideHint(true);
        state.index = index;
        this.play();
    },

    onKey(event) {
        const { target, key } = event;
        if (!this.state.isActive || event.altKey || event.ctrlKey || event.metaKey) return;
        if (target !== this.slider && target.closest?.('input, textarea, select, [contenteditable]')) return;
        if (this.settings.contains(target)) return;
        if (event.shiftKey && !getSelection().isCollapsed) return; // changing the selection

        const step = { ArrowUp: -1, ArrowDown: 1, '[': -1, ']': 1 }[key];
        if (step) {
            event.preventDefault();
            if (event.shiftKey) this.moveByParagraph(step);
            else this.moveBySentence(step);
        } else if (key === ' ' && (target === this.slider || !target.closest?.('a, button, summary'))) {
            event.preventDefault();
            if (!event.repeat) this.playPause();
        } else if (target === this.slider && /^Arrow(Left|Right)$/.test(key)) {
            event.stopPropagation(); // moves the slider
        }
    },

    /** Other things that Escape closes come first; some look at it only once all handlers ran. */
    onEscape(event) {
        if (event.key !== 'Escape' || !this.state.isActive) return;
        const isSidebarOpen = window.innerWidth <= 768 && document.body.classList.contains('sidebar-open');
        if (event.defaultPrevented || isSidebarOpen || event.target.closest?.('textarea, input:not(#ttsSlider, #ttsPitch)')) return;
        event.preventDefault();
        if (this.settings.hidden) this.close();
        else {
            if (this.settings.contains(document.activeElement)) document.getElementById('ttsSettingsBtn').focus();
            this.toggleSettings(false);
        }
    },

    // ===== Keeping the sentence on the screen =====

    rectsOf(index) {
        const sentence = this.state.sentences[index];
        return sentence ? TtsSegmenter.sentenceRanges(sentence).flatMap(range => Array.from(range.getClientRects())) : [];
    },

    rectOf(index) {
        const rects = this.rectsOf(index).filter(({ width, height }) => width && height);
        return rects.length && { top: Math.min(...rects.map(rect => rect.top)), bottom: Math.max(...rects.map(rect => rect.bottom)) };
    },

    /** Part of the window where text isn't covered by the toolbar or the player. */
    readingArea() {
        const { top, bottom } = this.main.getBoundingClientRect();
        const covered = this.state.isActive ? this.player.offsetHeight : 0;
        return { top: top + 56, bottom: bottom - covered - 8 };
    },

    isOnScreen(rect) {
        const area = this.readingArea();
        return !!rect && rect.bottom > area.top && rect.top < area.bottom;
    },

    scrollToSentence() {
        const rect = this.rectOf(this.state.index);
        if (!rect) return;
        const area = this.readingArea();
        const height = area.bottom - area.top;
        const isComfortable = rect.top >= area.top && rect.bottom <= area.bottom - height * 0.1;
        if (isComfortable) return;
        const space = Math.max(0, height - (rect.bottom - rect.top));
        const distance = rect.top - (area.top + Math.min(height * 0.2, space / 2));
        const isFar = Math.abs(distance) > height * 2 || matchMedia('(prefers-reduced-motion: reduce)').matches;
        this.isAutoScrolling = true;
        clearTimeout(this.scrollTimer);
        this.scrollTimer = setTimeout(() => this.onScrolled(), 1200); // without scrollend
        this.main.scrollBy({ top: distance, behavior: isFar ? 'instant' : 'smooth' });
    },

    /** Our own scrolling is over; the reader may have scrolled meanwhile. */
    onScrolled() {
        this.isAutoScrolling = false;
        this.onScroll();
    },

    follow() {
        this.setFollowing(true);
        this.scrollToSentence();
    },

    setFollowing(isFollowing) {
        this.state.isFollowing = isFollowing;
        document.getElementById('ttsFollow').hidden = isFollowing;
    },

    /** Leave the page alone once the reader scrolls away, until the sentence is back in sight. */
    onScroll() {
        if (!this.state.isActive || !this.state.sentences.length || this.isAutoScrolling || this.scrollFrame) return;
        this.scrollFrame = requestAnimationFrame(() => {
            this.scrollFrame = null;
            if (!this.state.isActive || this.isAutoScrolling) return;
            const rect = this.rectOf(this.state.index);
            this.setFollowing(this.isOnScreen(rect));
            document.getElementById('ttsFollow').classList.toggle('is-above', !!rect && rect.top < this.readingArea().top);
        });
    },

    // ===== Showing =====

    showSentence() {
        const { sentences, index } = this.state;
        this.state.word = null;
        this.mark();
        this.savePosition();
        this.slider.value = index;
        this.slider.style.setProperty('--done', `${sentences.length > 1 ? index / (sentences.length - 1) * 100 : 0}%`);
        this.slider.setAttribute('aria-valuetext', `Sentence ${index + 1} of ${sentences.length}`);
        this.showTimeLeft();
    },

    showTimeLeft() {
        const { sentences, index, speed } = this.state;
        if (!sentences.length) return;
        const minutes = Math.round((this.secondsBefore[sentences.length] - this.secondsBefore[index]) / speed / 60);
        document.getElementById('ttsTime').textContent = minutes < 1 ? '<1 min left'
            : minutes < 60 ? `${minutes} min left` : `${Math.floor(minutes / 60)} h ${minutes % 60} min left`;
    },

    /** Mark the sentence and word being read, without changing the chapter's HTML. */
    mark() {
        const { isActive, sentences, index, word } = this.state;
        const sentence = isActive ? sentences[index] : null;
        if (typeof CSS === 'undefined' || !CSS.highlights) {
            document.querySelectorAll('.tts-current').forEach(element => element.classList.remove('tts-current'));
            sentence?.parts.forEach(({ element }) => element.classList.add('tts-current'));
            return;
        }
        const show = (name, ranges) => {
            if (ranges.length) CSS.highlights.set(name, new Highlight(...ranges));
            else CSS.highlights.delete(name);
        };
        show('tts-sentence', sentence ? TtsSegmenter.sentenceRanges(sentence) : []);
        const wordRange = sentence && word !== null && TtsSegmenter.wordRange(sentence, word);
        show('tts-word', wordRange ? [wordRange] : []);
        const wordHighlight = CSS.highlights.get('tts-word');
        if (wordHighlight) wordHighlight.priority = 1;
    },

    showState() {
        const { isActive, isPlaying } = this.state;
        const button = document.getElementById('ttsPlayPause');
        button.classList.toggle('playing', isPlaying);
        button.title = isPlaying ? 'Pause (Space)' : 'Play (Space)';
        button.setAttribute('aria-label', isPlaying ? 'Pause' : 'Play');
        const opener = document.getElementById('ttsBtn');
        opener.classList.toggle('active', isActive);
        opener.setAttribute('aria-pressed', isActive);
        this.keepAwake();
    },

    showMessage(text) {
        document.getElementById('ttsMessage').textContent = text;
        this.player.classList.toggle('has-message', !!text);
    },

    /** Tell once that the text can be tapped. */
    showHint() {
        if (localStorage.getItem('tts_hint_seen')) return;
        document.getElementById('ttsHint').hidden = false;
        setTimeout(() => this.hideHint(true), 6000);
    },

    hideHint(wasSeen = false) {
        document.getElementById('ttsHint').hidden = true;
        if (wasSeen) localStorage.setItem('tts_hint_seen', '1');
    },

    // ===== Voice, speed and pitch =====

    toggleSettings(isOpen = this.settings.hidden) {
        this.settings.hidden = !isOpen;
        document.getElementById('ttsSettingsBtn').setAttribute('aria-expanded', isOpen);
        if (isOpen) this.showSettings();
    },

    showSettings() {
        const { speed, pitch } = this.state;
        const button = document.getElementById('ttsSettingsBtn');
        button.textContent = `${speed}×`;
        button.setAttribute('aria-label', `Voice and speed, ${speed}×`);
        document.querySelectorAll('#ttsSpeeds button').forEach(button =>
            button.setAttribute('aria-pressed', Number(button.dataset.speed) === speed));
        document.getElementById('ttsPitch').value = pitch;
        this.showVoices();
    },

    showVoices() {
        const matching = TtsEngine.voicesFor(this.language);
        const select = document.getElementById('ttsVoice');
        const options = (matching.length ? matching : TtsEngine.voices())
            .map(voice => new Option(this.voiceLabel(voice), voice.voiceURI));
        if (!matching.length) options.unshift(new Option('Browser default', ''));
        select.replaceChildren(...options);
        select.disabled = options.length < 2;
        select.value = this.currentVoice()?.voiceURI ?? '';
    },

    onVoicesChanged() {
        this.showVoices();
        if (this.state.isPlaying && !this.voiceInUse && this.currentVoice()) this.restart();
    },

    /** 'Aria · US' for 'Microsoft Aria Online (Natural) - English (United States)' */
    voiceLabel({ name, lang }) {
        const region = lang.replace('_', '-').split('-').find((part, i) => i && /^[A-Za-z]{2}$/.test(part));
        const short = name.replace(/^Microsoft\s+/, '').replace(/\s+-\s+.*$/, '').replace(/\s+Online\b/, '');
        return region ? `${short} · ${region.toUpperCase()}` : short;
    },

    voiceKey() {
        return `tts_voice_${TtsEngine.baseLanguage(this.language)}`;
    },

    currentVoice() {
        const saved = localStorage.getItem(this.voiceKey());
        return TtsEngine.voices().find(({ voiceURI }) => voiceURI === saved) ?? TtsEngine.voicesFor(this.language)[0] ?? null;
    },

    setSpeed(speed) {
        this.state.speed = speed;
        localStorage.setItem('tts_speed', speed);
        this.showSettings();
        this.showTimeLeft();
        this.restart();
    },

    setPitch(pitch) {
        this.state.pitch = pitch;
        localStorage.setItem('tts_pitch', pitch);
        this.restart();
    },

    // ===== Where reading stopped =====

    positionKey() {
        return `tts_sentence_${this.bookId}_${this.chapterIndex}`;
    },

    savePosition() {
        const { sentences, index } = this.state;
        localStorage.setItem(this.positionKey(), JSON.stringify({ index, text: sentences[index].text.slice(0, 60) }));
    },

    savedIndex() {
        const saved = this.parse(localStorage.getItem(this.positionKey()));
        // The text differs if the book was imported again since
        return saved && this.state.sentences[saved.index]?.text.startsWith(saved.text) ? saved.index : -1;
    },

    parse(json) {
        try {
            return JSON.parse(json);
        } catch {
            return null;
        }
    }
};

window.TtsPlayer = TtsPlayer;
