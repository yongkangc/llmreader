/**
 * Asks for chapters before they are opened. The service worker keeps the answers and opens
 * the chapters from them (see sw.js), so without one there is nothing to gain.
 *
 * mode "open": opens at the reader's saved place, if that is in this chapter.
 * mode "turn": opens at the start. Within a book the saved place is in the chapter being left.
 */
function prefetchChapter(url, mode) {
    if (!navigator.serviceWorker?.controller || navigator.connection?.saveData || !navigator.onLine) return;
    fetch(url, { headers: { 'X-Reader-Prefetch': mode }, priority: mode === 'open' ? 'auto' : 'low' }).catch(() => {});
}

/** Run `task` once the page has loaded and has nothing better to do. */
function whenIdle(task) {
    const start = () => (window.requestIdleCallback || setTimeout)(() => task());
    if (document.readyState === 'complete') start();
    else window.addEventListener('load', start, { once: true });
}

/**
 * Prefetch a link's chapter when it is pressed, about 100ms before the click, or pointed at.
 * `chapterUrlOf` returns the URL of the chapter an element opens, if any.
 */
function prefetchOnIntent(chapterUrlOf, mode) {
    let hoverTimer = null;
    const prefetch = event => {
        const url = event.target instanceof Element && chapterUrlOf(event.target);
        if (url) prefetchChapter(url, mode);
    };
    document.addEventListener('pointerdown', event => { if (event.button === 0) prefetch(event); }, { passive: true });
    document.addEventListener('pointerover', event => {
        clearTimeout(hoverTimer);
        if (event.pointerType === 'mouse') hoverTimer = setTimeout(prefetch, 80, event);
    }, { passive: true });
}
