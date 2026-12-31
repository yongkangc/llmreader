/**
 * Reads a list of sentences with the browser's speech synthesis.
 *
 * Browsers differ in what they report: a cancelled sentence can still "end" later, some voices
 * stop without a word, and speech may silently not start until the reader taps something. So
 * events of an earlier read() are ignored, and a timer notices when nothing is happening.
 */
const TtsEngine = {
    START_TIMEOUT: 8000, // ms; voices from the internet can take a while
    CHARS_PER_SECOND: 14, // at normal speed
    CJK_CHARS_PER_SECOND: 4.5,
    CJK: /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/g,
    SLOWEST: 2.5, // times the estimate a sentence may take before the voice counts as stuck
    MAX_SILENT: 3, // sentences in a row that weren't really read

    // Voices that sing, whisper or make noises (macOS)
    NOVELTY: /^(Albert|Bad News|Bahh|Bells|Boing|Bubbles|Cellos|Good News|Jester|Organ|Superstar|Trinoids|Whisper|Wobble|Zarvox|Hysterical|Deranged|Pipe Organ)\b/i,
    ROBOTIC: /^(Fred|Junior|Kathy|Ralph|Eddy|Flo|Grandma|Grandpa|Reed|Rocko|Sandy|Shelley)\b|espeak/i,
    FEMALE: /\b(female|samantha|victoria|karen|moira|tessa|fiona|veena|zira|hazel|susan|linda|google us english|allison|ava|joanna|kendra|kimberly|salli|ivy|kate|nicole|emma|aria|jenny|michelle|serena)\b/i,

    synth: typeof window !== 'undefined' ? window.speechSynthesis : undefined,
    session: 0,
    utterances: [], // kept, or Chrome may drop them before they end
    timer: null,

    get isSupported() {
        return !!this.synth && typeof SpeechSynthesisUtterance !== 'undefined';
    },

    /** Estimated time to read a text. */
    seconds(text, rate) {
        const cjk = text.match(this.CJK)?.length ?? 0;
        return (cjk / this.CJK_CHARS_PER_SECOND + (text.length - cjk) / this.CHARS_PER_SECOND) / rate;
    },

    /**
     * Read from texts[index] to the last. options: voice, lang, rate, pitch, and the callbacks
     * onSentence(index), onWord(charIndex), onEnd() and onError(code), after which nothing is read.
     */
    read(texts, index, options, silent = 0) {
        this.stop();
        const session = this.session;
        let current = index;
        let hasStarted = false;
        let queuedError = null;

        const fail = code => {
            this.stop();
            options.onError(code);
        };
        /** Returns whether there is a sentence to go on with. */
        const advance = wasRead => {
            silent = wasRead ? 0 : silent + 1;
            if (silent >= this.MAX_SILENT) fail('synthesis-failed');
            else if (queuedError) fail(queuedError);
            else if (current + 1 >= texts.length) {
                this.stop();
                options.onEnd();
            } else {
                current++;
                return true;
            }
            return false;
        };
        const onEnd = () => {
            if (!advance(hasStarted)) return;
            hasStarted = false;
            watch();
            queue(current + 1); // ahead of time, so there is no gap
            options.onSentence(current);
        };
        const onStuck = () => {
            if (!hasStarted) fail('not-started');
            else if (advance(false)) {
                this.read(texts, current, options, silent);
                options.onSentence(current);
            }
        };
        const watch = () => {
            clearTimeout(this.timer);
            const speaking = hasStarted ? this.seconds(texts[current], options.rate) * this.SLOWEST * 1000 : 0;
            this.timer = setTimeout(onStuck, this.START_TIMEOUT + speaking);
        };
        const queue = i => {
            if (i >= texts.length) return;
            const utterance = new SpeechSynthesisUtterance(texts[i]);
            if (options.voice) utterance.voice = options.voice;
            utterance.lang = options.voice?.lang.replace('_', '-') || options.lang || '';
            utterance.rate = options.rate;
            utterance.pitch = options.pitch;
            const on = (type, handle) => utterance.addEventListener(type, event => {
                if (session === this.session && i === current) handle(event);
                else if (session === this.session && i > current && type === 'error') queuedError = event.error;
            });
            on('start', () => {
                hasStarted = true;
                watch();
            });
            on('boundary', event => {
                hasStarted = true;
                watch();
                if (event.name !== 'sentence') options.onWord(event.charIndex);
            });
            on('end', onEnd);
            on('error', event => fail(event.error));
            this.utterances = [...this.utterances.slice(-2), utterance];
            this.synth.speak(utterance);
        };

        watch();
        queue(current);
        queue(current + 1);
    },

    stop() {
        this.session++;
        clearTimeout(this.timer);
        if (!this.synth) return;
        this.synth.cancel();
        this.synth.resume(); // Chrome stays paused otherwise
    },

    // ===== Voices =====

    /** 'en' for 'en-US', 'en_GB' and 'eng'. */
    baseLanguage(lang) {
        try {
            return Intl.getCanonicalLocales((lang || '').trim().replace(/_/g, '-'))[0].split('-')[0];
        } catch {
            return '';
        }
    },

    /** All voices, best first. Loaded late by some browsers: see onVoicesChanged. */
    voices() {
        return (this.synth?.getVoices() ?? [])
            .filter(voice => !this.NOVELTY.test(voice.name))
            .map(voice => ({ voice, score: this.voiceScore(voice) }))
            .sort((a, b) => b.score - a.score)
            .map(({ voice }) => voice);
    },

    voicesFor(lang) {
        const language = this.baseLanguage(lang);
        return this.voices().filter(voice => this.baseLanguage(voice.lang) === language);
    },

    voiceScore(voice) {
        let score = 0;
        if (/natural|neural|premium/i.test(voice.name + voice.voiceURI)) score += 40;
        else if (/enhanced|siri/i.test(voice.name + voice.voiceURI)) score += 30;
        else if (/google/i.test(voice.name)) score += 20;
        if (this.ROBOTIC.test(voice.name)) score -= 30;
        if (this.FEMALE.test(voice.name)) score += 8;
        if (voice.lang.replace('_', '-') === navigator.language) score += 4;
        if (voice.default) score += 2;
        if (!voice.localService && !navigator.onLine) score -= 100;
        return score;
    },

    onVoicesChanged(callback) {
        this.synth?.addEventListener?.('voiceschanged', callback);
    }
};

window.TtsEngine = TtsEngine;
