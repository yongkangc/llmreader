/* Reader page behaviour. Page-specific values come from window.READER (see reader.html). */
const READER = window.READER;

const pageLoaded = document.readyState === 'complete'
    ? Promise.resolve()
    : new Promise(resolve => window.addEventListener('load', resolve, { once: true }));

// The latest spot the reader asked to see since the page opened (TOC entry, search
// result, read-aloud, or by scrolling away from a pending link), or null. Once set,
// work left over from opening may not scroll.
let latestJump = null;
let supersedeOpening;
const openingSuperseded = new Promise(resolve => { supersedeOpening = resolve; });

// `started` may be a promise for when the jump begins to scroll.
function startReaderJump(kind, started) {
    latestJump = { kind };
    supersedeOpening(started);
}

// Whether scrolling to `top` would move the page at all. If not, a jump there leaves the
// saved position to be restored as usual.
function canScrollTo(top) {
    const layout = getScrollLayout();
    return Math.abs(Math.min(layout.range, Math.max(0, top)) - layout.top) > 2;
}

// Highlight state
let currentSelection = null;
let currentHighlightId = null;
let loadedHighlights = [];
// Helper to map TOC filenames to Spine Indices
// Pass the spine data from python to JS
const spineMap = READER.spineMap;

// Decode URL escapes (e.g. %27 → '), leaving any that are malformed as they are.
function decodeEscapes(text) {
    return text.replace(/(?:%[0-9a-f]{2})+/gi, escapes => {
        try { return decodeURIComponent(escapes); } catch (e) { return escapes; }
    });
}

// The element the URL's anchor points to, which browsers find as written or decoded.
function findAnchorTarget() {
    const id = window.location.hash.substring(1);
    return document.getElementById(id) || document.getElementById(decodeEscapes(id));
}

function findAndGo(filename) {
    // The TOC usually has specific filenames e.g. "text/part001.html"
    // Sometimes it has anchors "text/part001.html#header"
    // Decode it to match spineMap keys
    filename = decodeEscapes(filename);
    const cleanFile = filename.split('#')[0];
    const anchor = filename.split('#')[1];

    const idx = spineMap[cleanFile];

    // Same chapter: just move to the anchor (many books keep several sections in one file).
    if (idx === READER.chapterIndex && anchor) {
        if (window.innerWidth <= 768) closeSidebar();
        const previousHash = window.location.hash;
        window.location.hash = anchor;
        // The same section again: there is no hashchange event
        if (window.location.hash === previousHash) jumpToAnchor();
        return;
    }

    if (idx !== undefined) {
        let url = `${READER.root}/read/${READER.bookId}/` + idx;
        // If there's an anchor, preserve it in the URL hash
        if (anchor) {
            url += "#" + anchor;
        }

        // The mobile TOC is an overlay; the desktop TOC is persistent.
        if (window.innerWidth <= 768) closeSidebar();

        window.location.href = url;
    } else {
    }
}

// Go to the URL's anchor on the reader's request.
function jumpToAnchor() {
    const started = scrollToAnchor();
    if (findAnchorTarget()) startReaderJump('anchor', started);
    updateActiveTOCItem();
}

// Resolves once the scroll has started.
async function scrollToAnchor() {
    // Check if there's a hash in the URL
    const hash = window.location.hash;
    if (hash) {
        const targetElement = findAnchorTarget();

        if (targetElement) {
            await new Promise(resolve => setTimeout(resolve, 100));

            // Scroll within the #main container, not the window
            const mainContainer = document.getElementById('main');
            const containerRect = mainContainer.getBoundingClientRect();
            const targetRect = targetElement.getBoundingClientRect();

            // Calculate the scroll position: current scroll + target position relative to container
            const scrollTo = mainContainer.scrollTop + (targetRect.top - containerRect.top) - 20; // 20px offset from top

            // Smooth scroll within the container
            mainContainer.scrollTo({ top: scrollTo, behavior: 'smooth' });

            // Add a temporary highlight to show where we scrolled
            targetElement.style.backgroundColor = 'rgba(52, 152, 219, 0.2)';
            setTimeout(() => {
                targetElement.style.backgroundColor = '';
            }, 2000);
        }
    }
}

function scrollSidebarToActive() {
    // Find the currently active TOC link
    const activeLink = document.querySelector('.toc-link.active');
    if (!activeLink) {
        return;
    }

    const sidebar = document.querySelector('#sidebar');
    if (!sidebar) {
        return;
    }


    // Get positions
    const sidebarRect = sidebar.getBoundingClientRect();
    const linkRect = activeLink.getBoundingClientRect();

    // Calculate scroll position: current scroll + link position relative to sidebar - offset to center
    const scrollTo = sidebar.scrollTop + (linkRect.top - sidebarRect.top) - (sidebarRect.height / 3);


    // Smooth scroll the sidebar
    sidebar.scrollTo({
        top: Math.max(0, scrollTo),
        behavior: 'smooth'
    });
}

function tocLinkHref(link) {
    return decodeEscapes(link.dataset.href || '');
}

function activateTOCLink(activeLink, { revealInSidebar = true } = {}) {
    document.querySelectorAll('.toc-link.active, .toc-link.active-parent').forEach(link => {
        link.classList.remove('active', 'active-parent');
        link.removeAttribute('aria-current');
    });
    if (!activeLink) return;

    activeLink.classList.add('active');
    activeLink.setAttribute('aria-current', 'location');

    // Highlight the parent chapter of a nested entry
    const parentUl = activeLink.closest('li.toc-item')?.parentElement;
    const grandparentTocItem = parentUl?.classList.contains('toc-list') ? parentUl.closest('li.toc-item') : null;
    grandparentTocItem?.querySelector(':scope > a.toc-link')?.classList.add('active-parent');

    if (revealInSidebar) {
        // Small delay so layout has settled before measuring
        setTimeout(scrollSidebarToActive, 100);
    }
}

function updateActiveTOCItem() {
    const currentChapterFile = READER.chapterHref;
    const currentHash = decodeEscapes(window.location.hash.substring(1));
    const targetHref = currentHash ? `${currentChapterFile}#${currentHash}` : currentChapterFile;

    let exactLink = null;
    let firstChapterLink = null; // First link matching the chapter file (fallback)
    document.querySelectorAll('.toc-link[data-href]').forEach(link => {
        const href = tocLinkHref(link);
        if (!exactLink && href === targetHref) exactLink = link;
        else if (!firstChapterLink && href.split('#')[0] === currentChapterFile) firstChapterLink = link;
    });

    activateTOCLink(exactLink || firstChapterLink);
}

// Last section starting at or above `position`; sections are sorted by top.
// Sections sharing a top resolve to the first of them.
function findActiveSection(sections, position) {
    let low = 0;
    let high = sections.length;
    while (low < high) {
        const mid = (low + high) >> 1;
        if (sections[mid].top <= position) low = mid + 1;
        else high = mid;
    }
    let index = low - 1;
    while (index > 0 && sections[index - 1].top === sections[index].top) index--;
    return sections[index] || null;
}

// Scroll-spy: keep the TOC in sync with the section being read when one file
// holds several TOC entries (e.g. a whole book in a single chapter).
let sectionOffsetsStale = true;
function setupTocScrollSpy() {
    const main = document.getElementById('main');
    if (!main) return;

    let sections = null;
    function collectSections() {
        sections = [];
        document.querySelectorAll('.toc-link[data-href]').forEach(link => {
            const [file, anchor] = tocLinkHref(link).split('#');
            if (!anchor || file !== READER.chapterHref) return;
            const el = document.getElementById(anchor);
            if (el && main.contains(el)) sections.push({ link, el, top: 0 });
        });
    }

    // Offsets within the scrolled content, so scrolling itself measures nothing.
    function measureSections() {
        const origin = main.getBoundingClientRect().top - main.scrollTop;
        for (const section of sections) section.top = section.el.getBoundingClientRect().top - origin;
        sections.sort((a, b) => a.top - b.top); // stable: TOC order breaks ties
        sectionOffsetsStale = false;
    }

    let ticking = false;
    let currentLink = null;
    function update() {
        ticking = false;
        if (sections === null) collectSections();
        if (sections.length < 2) return;
        if (sectionOffsetsStale) measureSections();

        const active = findActiveSection(sections, main.scrollTop + main.clientHeight * 0.25)?.link;
        if (!active) return;
        if (active !== currentLink) {
            currentLink = active;
            activateTOCLink(active, { revealInSidebar: false });
            revealLinkIfHidden(active);
        }
    }

    // Anchors move when typography, images, notes or the window resize the chapter, and
    // when the search results above it resize the container around both.
    const resizeObserver = new ResizeObserver(() => { sectionOffsetsStale = true; });
    const content = document.getElementById('chapterContent');
    [main, content.parentElement, content].forEach(el => resizeObserver.observe(el));

    function revealLinkIfHidden(link) {
        const sidebar = document.getElementById('sidebar');
        if (!sidebar || sidebar.offsetParent === null) return;
        const s = sidebar.getBoundingClientRect();
        const l = link.getBoundingClientRect();
        if (l.top < s.top + 40 || l.bottom > s.bottom - 40) {
            sidebar.scrollTo({ top: sidebar.scrollTop + (l.top - s.top) - s.height / 3, behavior: 'auto' });
        }
    }

    main.addEventListener('scroll', () => {
        if (!ticking) {
            ticking = true;
            requestAnimationFrame(update);
        }
    }, { passive: true });
}
setupTocScrollSpy();

// Mark the current TOC entry right away.
updateActiveTOCItem();

// Call scrollToAnchor when the page loads. Without an anchor the scroll-spy may
// already be tracking the restored position, so leave the TOC to it.
async function jumpToLinkedAnchor() {
    await pageLoaded;
    await editorClosed();
    if (!window.location.hash || (latestJump && latestJump.kind !== 'anchor')) return;
    updateActiveTOCItem();
    await scrollToAnchor();
}
const anchorJump = jumpToLinkedAnchor();

// Also call scrollToAnchor when navigating within the same page (hash changes)
window.addEventListener('hashchange', jumpToAnchor);

// ── Preserve scroll position across orientation changes / resizes ──
// Position as a ratio (resilient to layout changes); null until something scrolls,
// when there is no position to put back.
let scrollRatio = null;
let resizing = false;

function trackScrollRatio() {
    if (resizing) return;
    const main = document.getElementById('main');
    const maxScroll = main.scrollHeight - main.clientHeight;
    scrollRatio = maxScroll > 0 ? main.scrollTop / maxScroll : 0;
}

// On resize/orientation change, restore position after layout settles
function keepPositionOnResize() {
    resizing = true;
    requestAnimationFrame(() => {
        requestAnimationFrame(() => {
            resizing = false;
            if (scrollRatio === null) return;
            const main = document.getElementById('main');
            // Instantly: a second resize during a smooth scroll would keep a halfway position.
            main.scrollTo({ top: scrollRatio * (main.scrollHeight - main.clientHeight), behavior: 'instant' });
            editorLayout = getScrollLayout(); // not the reader scrolling
        });
    });
}

document.getElementById('main').addEventListener('scroll', trackScrollRatio, { passive: true });
window.addEventListener('resize', keepPositionOnResize);
screen.orientation?.addEventListener('change', keepPositionOnResize);

function copyChapter() {
    const content = document.getElementById('chapterContent');
    // Copy only the book text: hide note/search UI injected into the chapter while reading innerText.
    const injected = content.querySelectorAll('.inline-note, .note-editor, .highlight-popup');
    injected.forEach(el => { el.dataset.copyDisplay = el.style.display; el.style.display = 'none'; });
    const text = content.innerText || content.textContent;
    injected.forEach(el => { el.style.display = el.dataset.copyDisplay; delete el.dataset.copyDisplay; });

    navigator.clipboard.writeText(text).then(() => {
        const btn = document.getElementById('copyBtn');
        const originalHTML = btn.innerHTML;
        btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><path d="M13.854 3.646a.5.5 0 0 1 0 .708l-7 7a.5.5 0 0 1-.708 0l-3.5-3.5a.5.5 0 1 1 .708-.708L6.5 10.293l6.646-6.647a.5.5 0 0 1 .708 0z"></path></svg>';
        btn.classList.add('copied');

        setTimeout(() => {
            btn.innerHTML = originalHTML;
            btn.classList.remove('copied');
        }, 2000);
    }).catch(err => {
        console.error('Failed to copy:', err);
        alert('Failed to copy to clipboard');
    });
}

// Dark Mode Functions
function updateThemeIcon(isDark) {
    const icon = document.getElementById('themeIcon');
    if (isDark) {
        // Sun icon for dark mode (click to go light)
        icon.innerHTML = '<path d="M8 11a3 3 0 1 1 0-6 3 3 0 0 1 0 6zm0 1a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM8 0a.5.5 0 0 1 .5.5v2a.5.5 0 0 1-1 0v-2A.5.5 0 0 1 8 0zm0 13a.5.5 0 0 1 .5.5v2a.5.5 0 0 1-1 0v-2A.5.5 0 0 1 8 13zm8-5a.5.5 0 0 1-.5.5h-2a.5.5 0 0 1 0-1h2a.5.5 0 0 1 .5.5zM3 8a.5.5 0 0 1-.5.5h-2a.5.5 0 0 1 0-1h2A.5.5 0 0 1 3 8zm10.657-5.657a.5.5 0 0 1 0 .707l-1.414 1.415a.5.5 0 1 1-.707-.708l1.414-1.414a.5.5 0 0 1 .707 0zm-9.193 9.193a.5.5 0 0 1 0 .707L3.05 13.657a.5.5 0 0 1-.707-.707l1.414-1.414a.5.5 0 0 1 .707 0zm9.193 2.121a.5.5 0 0 1-.707 0l-1.414-1.414a.5.5 0 0 1 .707-.707l1.414 1.414a.5.5 0 0 1 0 .707zM4.464 4.465a.5.5 0 0 1-.707 0L2.343 3.05a.5.5 0 1 1 .707-.707l1.414 1.414a.5.5 0 0 1 0 .708z"></path>';
    } else {
        // Moon icon for light mode (click to go dark)
        icon.innerHTML = '<path d="M6 .278a.768.768 0 0 1 .08.858 7.208 7.208 0 0 0-.878 3.46c0 4.021 3.278 7.277 7.318 7.277.527 0 1.04-.055 1.533-.16a.787.787 0 0 1 .81.316.733.733 0 0 1-.031.893A8.349 8.349 0 0 1 8.344 16C3.734 16 0 12.286 0 7.71 0 4.266 2.114 1.312 5.124.06A.752.752 0 0 1 6 .278z"></path>';
    }
}

function toggleDarkMode() {
    setReaderTheme(document.body.classList.contains('dark-mode') ? 'light' : 'dark');
}

function initTheme() {
    // Reader settings own the reading theme. Only migrate the legacy
    // app-wide light/dark preference when no reader settings exist.
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem('readerSettings:v1')); } catch (error) { /* use default */ }
    const legacyTheme = localStorage.getItem('theme');
    const theme = saved && ['light', 'warm', 'dark'].includes(saved.theme)
        ? saved.theme
        : (legacyTheme === 'dark' ? 'dark' : 'light');

    if (theme === 'dark') {
        document.body.classList.add('dark-mode');
        updateThemeIcon(true);
    } else if (theme === 'warm') {
        document.body.classList.add('warm-mode');
    }
}

// Initialize theme on page load (before body renders to avoid flash)
initTheme();

// ===== FONT SETTINGS =====
const fontFamilies = {
    serif: 'Georgia, "Times New Roman", serif',
    sans: '-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    mono: '"SF Mono", Menlo, Consolas, monospace'
};
const readerSettingsKey = 'readerSettings:v1';
const readerDefaults = { version: 1, fontSize: 18, fontFamily: 'serif', measure: 66, lineHeight: 1.72, theme: 'light' };
let readerSettings = { ...readerDefaults };
let currentFontSize = readerDefaults.fontSize;
let currentFontFamily = readerDefaults.fontFamily;

function clampNumber(value, min, max, fallback) {
    if (value === null || value === undefined || value === '') return fallback;
    const numeric = Number(value);
    return Number.isFinite(numeric) ? Math.min(max, Math.max(min, numeric)) : fallback;
}

function sanitizeReaderSettings(value) {
    const source = value && value.version === 1 ? value : {};
    const family = fontFamilies[source.fontFamily] ? source.fontFamily : readerDefaults.fontFamily;
    const theme = ['light', 'warm', 'dark'].includes(source.theme) ? source.theme : readerDefaults.theme;
    return {
        version: 1,
        fontSize: clampNumber(source.fontSize, 12, 28, readerDefaults.fontSize),
        fontFamily: family,
        measure: clampNumber(source.measure, 50, 82, readerDefaults.measure),
        lineHeight: clampNumber(source.lineHeight, 1.4, 2, readerDefaults.lineHeight),
        theme
    };
}

function getPassageAnchor() {
    const main = document.getElementById('main');
    const mainTop = main.getBoundingClientRect().top;
    const candidates = document.querySelectorAll('#chapterContent p, #chapterContent li, #chapterContent h1, #chapterContent h2, #chapterContent h3');
    for (const element of candidates) {
        const rect = element.getBoundingClientRect();
        if (rect.bottom > mainTop + 8) return { element, offset: rect.top - mainTop };
    }
    return null;
}

function preservePassageWhile(change) {
    const anchor = getPassageAnchor();
    change();
    if (!anchor) return;
    requestAnimationFrame(() => {
        const main = document.getElementById('main');
        const nextOffset = anchor.element.getBoundingClientRect().top - main.getBoundingClientRect().top;
        main.scrollTop += nextOffset - anchor.offset;
        updateReadingProgress();
    });
}

function toggleFontSettings() {
    const panel = document.getElementById('fontSettingsPanel');
    const isOpen = panel.classList.toggle('show');
    document.getElementById('fontSettingsBtn').setAttribute('aria-expanded', String(isOpen));
}

function changeFontSize(delta) {
    const minSize = 12;
    const maxSize = 28;
    currentFontSize = Math.max(minSize, Math.min(maxSize, currentFontSize + delta));
    preservePassageWhile(applyFontSettings);
    saveFontSettings();
}

function changeFontFamily(family) {
    currentFontFamily = family;

    // Update active button state
    document.querySelectorAll('.font-family-option').forEach(btn => {
        btn.classList.remove('active');
        if (btn.dataset.font === family) {
            btn.classList.add('active');
        }
    });

    preservePassageWhile(applyFontSettings);
    saveFontSettings();
}

function setReaderTheme(theme) {
    readerSettings.theme = ['light', 'warm', 'dark'].includes(theme) ? theme : readerDefaults.theme;
    applyReaderTheme();
    saveFontSettings();
}

function applyReaderTheme() {
    document.body.classList.toggle('dark-mode', readerSettings.theme === 'dark');
    document.body.classList.toggle('warm-mode', readerSettings.theme === 'warm');
    updateThemeIcon(readerSettings.theme === 'dark');
    // Keep the Aa panel in sync when the moon button changes the theme
    updatePresetButtons();
}

function applyFontSettings() {
    const content = document.getElementById('chapterContent');
    content.style.fontSize = currentFontSize + 'px';
    content.style.fontFamily = fontFamilies[currentFontFamily];
    content.style.maxWidth = readerSettings.measure + 'ch';
    content.style.lineHeight = readerSettings.lineHeight;

    // Update the size display
    document.getElementById('fontSizeValue').textContent = currentFontSize;
    applyReaderTheme();
}

function updatePresetButtons() {
    document.querySelectorAll('.reader-preset-option').forEach(btn => {
        const selected = btn.dataset.setting === 'theme'
            ? btn.dataset.value === readerSettings.theme
            : Number(btn.dataset.value) === readerSettings[btn.dataset.setting];
        btn.classList.toggle('active', selected);
        btn.setAttribute('aria-pressed', String(selected));
    });
}

function saveFontSettings() {
    readerSettings.fontSize = currentFontSize;
    readerSettings.fontFamily = currentFontFamily;
    localStorage.setItem(readerSettingsKey, JSON.stringify(sanitizeReaderSettings(readerSettings)));
}

function loadFontSettings() {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(readerSettingsKey)); } catch (error) { /* use safe defaults */ }
    if (!saved) {
        const legacyTheme = localStorage.getItem('theme');
        saved = {
            version: 1,
            fontSize: localStorage.getItem('readerFontSize'),
            fontFamily: localStorage.getItem('readerFontFamily'),
            theme: legacyTheme === 'dark' ? 'dark' : 'light'
        };
    }
    readerSettings = sanitizeReaderSettings(saved);
    currentFontSize = readerSettings.fontSize;
    currentFontFamily = readerSettings.fontFamily;

    // Update active button state
    document.querySelectorAll('.font-family-option').forEach(btn => {
        btn.classList.remove('active');
        if (btn.dataset.font === currentFontFamily) {
            btn.classList.add('active');
        }
    });

    applyFontSettings();
    saveFontSettings();
}

function resetReaderSettings() {
    preservePassageWhile(() => {
        readerSettings = { ...readerDefaults };
        currentFontSize = readerDefaults.fontSize;
        currentFontFamily = readerDefaults.fontFamily;
        applyFontSettings();
    });
    saveFontSettings();
}

document.querySelectorAll('.reader-preset-option').forEach(btn => {
    btn.addEventListener('click', () => {
        const setting = btn.dataset.setting;
        if (setting === 'theme') {
            setReaderTheme(btn.dataset.value);
            applyFontSettings();
            return;
        }
        preservePassageWhile(() => {
            readerSettings[setting] = Number(btn.dataset.value);
            applyFontSettings();
        });
        saveFontSettings();
    });
});

// Initialize font settings
loadFontSettings();

// Close font panel when clicking outside
document.addEventListener('click', (e) => {
    const panel = document.getElementById('fontSettingsPanel');
    const btn = document.getElementById('fontSettingsBtn');
    if (!panel.contains(e.target) && !btn.contains(e.target)) {
        panel.classList.remove('show');
        btn.setAttribute('aria-expanded', 'false');
    }
});

// Sidebar Toggle Functions
function updateSidebarIcon(isCollapsed) {
    const icon = document.getElementById('sidebarIcon');
    const sidebar = document.getElementById('sidebar');
    const main = document.getElementById('main');
    const isMobileOpen = window.innerWidth <= 768 && !isCollapsed;
    document.getElementById('sidebarToggle').setAttribute('aria-expanded', String(!isCollapsed));
    sidebar.setAttribute('aria-hidden', String(isCollapsed));
    sidebar.toggleAttribute('inert', isCollapsed);
    main.toggleAttribute('inert', isMobileOpen);
    if (isMobileOpen) {
        main.setAttribute('aria-hidden', 'true');
    } else {
        main.removeAttribute('aria-hidden');
    }
    if (isCollapsed) {
        // Hamburger icon (sidebar closed - click to open)
        icon.innerHTML = '<path fill-rule="evenodd" d="M2.5 12a.5.5 0 0 1 .5-.5h10a.5.5 0 0 1 0 1H3a.5.5 0 0 1-.5-.5zm0-4a.5.5 0 0 1 .5-.5h10a.5.5 0 0 1 0 1H3a.5.5 0 0 1-.5-.5zm0-4a.5.5 0 0 1 .5-.5h10a.5.5 0 0 1 0 1H3a.5.5 0 0 1-.5-.5z"></path>';
    } else {
        // Left arrow/chevron icon (sidebar open - click to close)
        icon.innerHTML = '<path fill-rule="evenodd" d="M11.354 1.646a.5.5 0 0 1 0 .708L5.707 8l5.647 5.646a.5.5 0 0 1-.708.708l-6-6a.5.5 0 0 1 0-.708l6-6a.5.5 0 0 1 .708 0z"></path>';
    }
}

function closeSidebar(returnFocus = false) {
    const isMobile = window.innerWidth <= 768;
    if (isMobile) {
        document.body.classList.remove('sidebar-open');
    } else {
        document.body.classList.add('sidebar-collapsed');
        localStorage.setItem('readerSidebarDesktop', 'closed');
    }
    if (returnFocus) document.getElementById('sidebarToggle').focus();
    updateSidebarIcon(true);
}

function toggleSidebar() {
    const body = document.body;
    const isMobile = window.innerWidth <= 768;

    if (isMobile) {
        // On mobile, toggle sidebar-open class
        const isOpen = body.classList.toggle('sidebar-open');
        updateSidebarIcon(!isOpen); // Icon shows opposite state

        // Scroll to active chapter when opening sidebar
        if (isOpen) {
            setTimeout(scrollSidebarToActive, 100);
            setTimeout(() => document.getElementById('sidebarClose').focus(), 0);
        }
    } else {
        // On desktop, toggle sidebar-collapsed class
        const isCollapsed = body.classList.toggle('sidebar-collapsed');
        localStorage.setItem('readerSidebarDesktop', isCollapsed ? 'closed' : 'open');
        updateSidebarIcon(isCollapsed);

        // Scroll to active chapter when opening sidebar
        if (!isCollapsed) {
            setTimeout(scrollSidebarToActive, 100);
        }
    }
}

function initSidebar() {
    const isMobile = window.innerWidth <= 768;
    const desktopState = localStorage.getItem('readerSidebarDesktop') || localStorage.getItem('sidebar') || 'open';
    document.body.classList.remove('sidebar-open', 'sidebar-collapsed');
    if (isMobile) {
        // Mobile uses a transient overlay and always starts closed.
        updateSidebarIcon(true);
    } else {
        if (desktopState === 'closed') {
            document.body.classList.add('sidebar-collapsed');
            updateSidebarIcon(true);
        } else {
            updateSidebarIcon(false);
        }
    }
}

// Initialize sidebar on page load
initSidebar();
const sidebarBreakpoint = window.matchMedia('(max-width: 768px)');
sidebarBreakpoint.addEventListener('change', initSidebar);

// Toolbar: hide while scrolling down through text, reveal on scroll up or near the top.
(function setupToolbarAutoHide() {
    const main = document.getElementById('main');
    const toolbar = document.querySelector('.top-actions');
    if (!main || !toolbar) return;
    let lastTop = main.scrollTop;
    main.addEventListener('scroll', () => {
        const top = main.scrollTop;
        const delta = top - lastTop;
        if (Math.abs(delta) < 6) return;
        const menuOpen = toolbar.querySelector('.show, [aria-expanded="true"]');
        toolbar.classList.toggle('toolbar-hidden', delta > 0 && top > 160 && !menuOpen);
        lastTop = top;
    }, { passive: true });
})();

// Auto-hide sidebar toggle button on mobile after inactivity
if (window.innerWidth <= 768) {
    let hideTimeout;
    const sidebarToggle = document.getElementById('sidebarToggle');

    function resetHideTimer() {
        sidebarToggle.classList.remove('hidden');
        clearTimeout(hideTimeout);
        hideTimeout = setTimeout(() => {
            if (!document.body.classList.contains('sidebar-open')) {
                sidebarToggle.classList.add('hidden');
            }
        }, 1000);
    }

    document.addEventListener('touchstart', resetHideTimer);
    document.addEventListener('touchmove', resetHideTimer);
    document.addEventListener('scroll', resetHideTimer, true);

    // Initial timer
    resetHideTimer();
}

// Keyboard shortcut: Cmd/Ctrl + Shift + P to toggle sidebar
document.addEventListener('keydown', function(e) {
    // Check for Cmd+Shift+P (Mac) or Ctrl+Shift+P (Windows/Linux)
    if ((e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === 'P' || e.key === 'p')) {
        e.preventDefault();
        toggleSidebar();
    }
    if (e.key === 'Escape') {
        // Other Escape handlers (search, inline editing) are registered later on
        // document. A microtask would run before them, so wait for dispatch to
        // finish and let their preventDefault take precedence.
        setTimeout(() => {
            if (e.defaultPrevented) return;
            const isMobileOpen = window.innerWidth <= 768 && document.body.classList.contains('sidebar-open');
            const isDesktopOpen = window.innerWidth > 768 && !document.body.classList.contains('sidebar-collapsed');
            if (isMobileOpen || isDesktopOpen) {
                e.preventDefault();
                closeSidebar(true);
            }
        }, 0);
    }
});

// Keyboard navigation: Arrow keys for chapter navigation and scrolling
document.addEventListener('keydown', function(e) {
    // Ignore interactive/editable targets and modified shortcuts.
    const target = e.target;
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey ||
        (target instanceof Element && target.closest('input, textarea, select, button, a, [contenteditable], [role="textbox"], [role="button"], [role="link"], [role="menuitem"], [role="slider"]'))) {
        return;
    }

    const mainContainer = document.getElementById('main');
    const scrollAmount = window.innerHeight * 0.8; // Scroll 80% of viewport height
    const scrollBehavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';

    switch (e.key) {
        case 'ArrowLeft':
            // Navigate to previous chapter
            if (READER.prevIdx !== null) {
                e.preventDefault();
                window.location.href = `${READER.root}/read/${READER.bookId}/${READER.prevIdx}`;
            }
            break;
        case 'ArrowRight':
            // Navigate to next chapter
            if (READER.nextIdx !== null) {
                e.preventDefault();
                window.location.href = `${READER.root}/read/${READER.bookId}/${READER.nextIdx}`;
            }
            break;
        case 'ArrowUp':
            e.preventDefault();
            mainContainer.scrollBy({
                top: -scrollAmount,
                behavior: scrollBehavior
            });
            break;
        case 'ArrowDown':
            e.preventDefault();
            mainContainer.scrollBy({
                top: scrollAmount,
                behavior: scrollBehavior
            });
            break;
        case ' ':
            if (typeof TtsPlayer !== 'undefined' && TtsPlayer.state && TtsPlayer.state.isActive) return;
            e.preventDefault();
            mainContainer.scrollBy({ top: e.shiftKey ? -scrollAmount : scrollAmount, behavior: scrollBehavior });
            break;
        case 'PageUp':
            e.preventDefault();
            mainContainer.scrollBy({ top: -scrollAmount, behavior: scrollBehavior });
            break;
        case 'PageDown':
            e.preventDefault();
            mainContainer.scrollBy({ top: scrollAmount, behavior: scrollBehavior });
            break;
        case 'Home':
            e.preventDefault();
            mainContainer.scrollTo({ top: 0, behavior: scrollBehavior });
            break;
        case 'End':
            e.preventDefault();
            mainContainer.scrollTo({ top: mainContainer.scrollHeight, behavior: scrollBehavior });
            break;
    }
});

// ===== HIGHLIGHTING SYSTEM =====

const bookId = READER.bookId;
const chapterIndex = READER.chapterIndex;
const chapterHref = READER.chapterHref;
const selectedHighlightIds = new Set();

function normalizeHighlightTags(tags) {
    const rawTags = Array.isArray(tags)
        ? tags
        : (typeof tags === 'string' ? tags.split(',') : []);

    return rawTags
        .map(tag => String(tag || '').trim().toLowerCase())
        .filter(tag => tag && tag.length <= 30)
        .filter((tag, index, allTags) => allTags.indexOf(tag) === index)
        .slice(0, 12);
}

function parseHighlightTagInput(value) {
    return normalizeHighlightTags((value || '').split(','));
}

function findHighlightById(highlightId) {
    return loadedHighlights.find(highlight => highlight.id === highlightId);
}

function upsertLoadedHighlight(highlight) {
    const normalizedHighlight = {
        ...highlight,
        note: highlight.note || '',
        tags: normalizeHighlightTags(highlight.tags || [])
    };
    const existingIndex = loadedHighlights.findIndex(item => item.id === normalizedHighlight.id);

    if (existingIndex === -1) {
        loadedHighlights.push(normalizedHighlight);
    } else {
        loadedHighlights[existingIndex] = {
            ...loadedHighlights[existingIndex],
            ...normalizedHighlight
        };
    }

    return normalizedHighlight;
}

function renderBulkTagSuggestions() {
    const datalist = document.getElementById('bulkTagSuggestions');
    if (!datalist) return;

    const tags = Array.from(new Set(
        loadedHighlights.flatMap(highlight => normalizeHighlightTags(highlight.tags || []))
    )).sort((a, b) => a.localeCompare(b));

    datalist.innerHTML = tags
        .map(tag => `<option value="${escapeHtml(tag)}"></option>`)
        .join('');
}

function setHighlightSelectedState(highlightId, isSelected) {
    document.querySelectorAll(`mark[data-highlight-id="${highlightId}"]`).forEach(mark => {
        mark.classList.toggle('is-selected', isSelected);
    });
}

function updateHighlightMarkMetadata(highlight) {
    const noteText = highlight.note || '';
    const tags = normalizeHighlightTags(highlight.tags || []);

    document.querySelectorAll(`mark[data-highlight-id="${highlight.id}"]`).forEach(mark => {
        mark.dataset.note = noteText;
        mark.dataset.tags = JSON.stringify(tags);
        mark.classList.toggle('has-note', Boolean(noteText.trim()));
        mark.classList.toggle('is-selected', selectedHighlightIds.has(highlight.id));
    });
}

function renderHighlightPopupTags(highlight) {
    const popupMeta = document.getElementById('highlightPopupMeta');
    const popupTags = document.getElementById('highlightPopupTags');
    if (!popupMeta || !popupTags) return;

    const tags = normalizeHighlightTags(highlight?.tags || []);
    if (tags.length === 0) {
        popupMeta.classList.remove('show');
        popupTags.innerHTML = '';
        return;
    }

    popupTags.innerHTML = tags
        .map(tag => `<span class="highlight-tag-chip">#${escapeHtml(tag)}</span>`)
        .join('');
    popupMeta.classList.add('show');
}

function updateBulkHighlightToolbar() {
    const toolbar = document.getElementById('bulkHighlightToolbar');
    const countLabel = document.getElementById('bulkHighlightCount');
    const selectionCount = selectedHighlightIds.size;

    countLabel.textContent = `${selectionCount} selected highlight${selectionCount === 1 ? '' : 's'}`;
    toolbar.classList.toggle('show', selectionCount > 0);

    const selectButtonLabel = document.getElementById('selectButtonLabel');
    if (selectButtonLabel) {
        selectButtonLabel.textContent = currentHighlightId && selectedHighlightIds.has(currentHighlightId)
            ? 'Deselect'
            : 'Select';
    }
}

function clearSelectedHighlights() {
    Array.from(selectedHighlightIds).forEach(highlightId => {
        setHighlightSelectedState(highlightId, false);
    });
    selectedHighlightIds.clear();
    updateBulkHighlightToolbar();
}

function toggleHighlightSelection(highlightId) {
    if (selectedHighlightIds.has(highlightId)) {
        selectedHighlightIds.delete(highlightId);
        setHighlightSelectedState(highlightId, false);
    } else {
        selectedHighlightIds.add(highlightId);
        setHighlightSelectedState(highlightId, true);
    }

    updateBulkHighlightToolbar();
}

function toggleCurrentHighlightSelection() {
    if (!currentHighlightId) return;
    toggleHighlightSelection(currentHighlightId);
    hideHighlightPopup();
}

function handleHighlightClick(e, highlightId) {
    e.stopPropagation();

    if (selectedHighlightIds.size > 0) {
        toggleHighlightSelection(highlightId);
        return;
    }

    showHighlightPopup(e, highlightId);
}

function unwrapHighlightMarks(highlightId) {
    const marks = document.querySelectorAll(`mark[data-highlight-id="${highlightId}"]`);
    marks.forEach(mark => {
        const parent = mark.parentNode;
        while (mark.firstChild) {
            parent.insertBefore(mark.firstChild, mark);
        }
        parent.removeChild(mark);
        parent.normalize();
    });
}

function removeHighlightLocally(highlightId) {
    noteDrafts.delete(highlightId);
    removeInlineNote(highlightId);
    unwrapHighlightMarks(highlightId);

    loadedHighlights = loadedHighlights.filter(highlight => highlight.id !== highlightId);
    selectedHighlightIds.delete(highlightId);

    if (lastHighlightId === highlightId) {
        lastHighlightId = null;
    }

    if (currentHighlightId === highlightId) {
        hideHighlightPopup();
    } else {
        updateBulkHighlightToolbar();
    }

    renderBulkTagSuggestions();
}

function createContentTextWalker(content) {
    return document.createTreeWalker(content, NodeFilter.SHOW_TEXT, {
        acceptNode(node) {
            if (!node.textContent || node.textContent.length === 0) {
                return NodeFilter.FILTER_REJECT;
            }

            const parent = node.parentElement;
            if (parent && parent.closest('.inline-note')) {
                return NodeFilter.FILTER_REJECT;
            }

            return NodeFilter.FILTER_ACCEPT;
        }
    });
}

// Show the chapter's highlights and notes, which come with the page
async function loadHighlights() {
    await null; // let this script finish setting up first
    try {
        loadedHighlights = READER.highlights.map(highlight => ({
            ...highlight,
            note: highlight.note || '',
            tags: normalizeHighlightTags(highlight.tags || [])
        }));

        applyHighlightsToDOM(loadedHighlights);
        refreshSearchMatches();
        renderBulkTagSuggestions();
    } catch (error) {
        console.error('Failed to load highlights:', error);
    }
}

// The page can be rendered before the outgoing one's last note save arrives, so then ask
// for the notes again after load. Notes edited here are newer than the response.
async function refreshNotes() {
    if (isFreshPage() || READER.highlights.length === 0) return;
    await pageLoaded;
    try {
        const response = await fetch(`${READER.root}/api/books/${bookId}/highlights?chapter_index=${chapterIndex}`);
        (await response.json()).highlights.forEach(({ id, note }) => {
            const highlight = findHighlightById(id);
            if (!highlight || editedNotes.has(id) || highlight.note === (note || '')) return;
            highlight.note = note || '';
            updateHighlightMarkMetadata(highlight);
            showRefreshedNote(id, highlight.note);
        });
    } catch (error) {
        console.error('Failed to refresh notes:', error);
    }
}

function showRefreshedNote(highlightId, noteText) {
    if (activeInlineEditor?.dataset.forHighlight !== highlightId) return updateInlineNote(highlightId, noteText);
    // Opened but not edited yet
    const textarea = activeInlineEditor.querySelector('.inline-note-textarea');
    textarea.value = noteText;
    autoGrowTextarea(textarea);
}

// Scroll to a highlight if the URL hash contains a highlight ID
function scrollToHighlightFromHash() {
    const hash = window.location.hash;
    if (!hash || !hash.startsWith('#highlight-')) return;

    const highlightId = hash.substring('#highlight-'.length);
    const highlightMark = document.querySelector(`mark[data-highlight-id="${highlightId}"]`);

    if (highlightMark) {
        scrollToElementAndHighlight(highlightMark);
    } else {
        // Fallback: try to scroll to the approximate position using offset
        const highlight = loadedHighlights.find(h => h.id === highlightId);
        if (highlight && Number.isFinite(highlight.start_offset)) {
            scrollToOffset(highlight.start_offset, highlight.text);
        } else {
            console.log('Highlight not found:', highlightId);
        }
    }
}

// Helper function to scroll to an element and highlight it
function scrollToElementAndHighlight(element) {
    const mainContainer = document.getElementById('main');
    const containerRect = mainContainer.getBoundingClientRect();
    const targetRect = element.getBoundingClientRect();

    // Calculate scroll position to center the highlight in view
    const scrollTo = mainContainer.scrollTop + (targetRect.top - containerRect.top) - (containerRect.height / 3);

    // Smooth scroll to the highlight
    mainContainer.scrollTo({
        top: Math.max(0, scrollTo),
        behavior: 'smooth'
    });

    // Add a temporary visual emphasis to show which highlight we scrolled to
    const originalBackground = element.style.backgroundColor;
    element.style.backgroundColor = '#ff6b6b';
    element.style.transition = 'background-color 0.3s';
    setTimeout(() => {
        element.style.backgroundColor = originalBackground || '';
        setTimeout(() => {
            element.style.transition = '';
        }, 300);
    }, 2000);
}

// Scroll to a position in the content based on text offset
function scrollToOffset(targetOffset, searchText) {
    const content = document.getElementById('chapterContent');
    const walker = createContentTextWalker(content);

    let currentOffset = 0;
    let node;

    while (node = walker.nextNode()) {
        const nodeLength = node.textContent.length;
        const nodeEndOffset = currentOffset + nodeLength;

        // Check if target offset falls within this node or text is found
        if (targetOffset < nodeEndOffset || node.textContent.includes(searchText)) {
            // Found the approximate location - scroll to this node's parent element
            let targetElement = node.parentElement;

            // Try to find a better parent (paragraph, div, etc.)
            while (targetElement && !['P', 'DIV', 'SECTION', 'ARTICLE', 'LI', 'BLOCKQUOTE'].includes(targetElement.tagName)) {
                if (targetElement.parentElement && targetElement.parentElement.id !== 'chapterContent') {
                    targetElement = targetElement.parentElement;
                } else {
                    break;
                }
            }

            if (targetElement) {
                scrollToElementAndHighlight(targetElement);
            }
            return;
        }

        currentOffset += nodeLength;
    }
}

function addHighlightMarkListeners(mark, highlightId) {
    mark.addEventListener('click', (e) => handleHighlightClick(e, highlightId));
    mark.addEventListener('mouseenter', (e) => showNoteTooltip(e, highlightId));
    mark.addEventListener('mouseleave', hideNoteTooltip);
}

function createHighlightMarkElement(highlightId, noteText = '', tags = []) {
    const mark = document.createElement('mark');
    mark.className = 'highlight';
    if (noteText && noteText.trim()) {
        mark.classList.add('has-note');
    }
    mark.dataset.highlightId = highlightId;
    mark.dataset.note = noteText || '';
    mark.dataset.tags = JSON.stringify(normalizeHighlightTags(tags));
    mark.classList.toggle('is-selected', selectedHighlightIds.has(highlightId));
    return mark;
}

function getTextNodesInRange(content, range) {
    const walker = createContentTextWalker(content);
    const textNodes = [];
    let node;

    while (node = walker.nextNode()) {
        if (range.intersectsNode(node)) {
            textNodes.push(node);
        }
    }

    return textNodes;
}

// Index the chapter's text nodes with their offsets, in document order.
function buildTextIndex(content) {
    const walker = createContentTextWalker(content);
    const index = [];
    let start = 0;
    let node;
    while (node = walker.nextNode()) {
        index.push({ node, start });
        start += node.length;
    }
    return index;
}

// Position of the first entry ending after `offset` (index.length if there is none).
function findTextEntry(index, offset) {
    let low = 0;
    let high = index.length;
    while (low < high) {
        const mid = (low + high) >> 1;
        if (index[mid].start + index[mid].node.length > offset) high = mid;
        else low = mid + 1;
    }
    return low;
}

// Wrap the text between two offsets, one mark per text node, keeping the index
// in step with the split nodes. Returns the marks in document order.
function wrapIndexedText(index, startOffset, endOffset, createMark) {
    const marks = [];
    for (let i = findTextEntry(index, startOffset); i < index.length && index[i].start < endOffset; i++) {
        let { node, start } = index[i];
        if (startOffset > start) {
            node = node.splitText(startOffset - start);
            start = startOffset;
            index.splice(++i, 0, { node, start });
        }
        if (endOffset < start + node.length) {
            index.splice(i + 1, 0, { node: node.splitText(endOffset - start), start: endOffset });
        }
        const mark = createMark();
        node.parentNode.insertBefore(mark, node);
        mark.appendChild(node);
        marks.push(mark);
    }
    return marks;
}

// Text range of a saved highlight: its offsets, or the first text node containing
// its text when it has no usable offsets (legacy records).
function resolveHighlightOffsets(index, highlight) {
    const text = highlight.text || '';
    const last = index[index.length - 1];
    const contentLength = last ? last.start + last.node.length : 0;

    if (Number.isFinite(highlight.start_offset)) {
        // Whole characters only: splitting text truncates offsets, and the index must agree
        const savedStart = Math.trunc(highlight.start_offset);
        const start = Math.max(0, savedStart);
        const end = Number.isFinite(highlight.end_offset) && highlight.end_offset > highlight.start_offset
            ? Math.trunc(highlight.end_offset)
            : savedStart + text.length;
        if (end > start && end <= contentLength) return { start, end };
    }

    if (text) {
        for (const { node, start } of index) {
            const localIndex = node.data.indexOf(text);
            if (localIndex !== -1) return { start: start + localIndex, end: start + localIndex + text.length };
        }
    }
    return null;
}

// Restore saved highlights with a single walk of the chapter. They are applied in
// order, so of two overlapping highlights the later one is innermost (clickable).
function applyHighlightsToDOM(highlights) {
    if (highlights.length === 0) return;
    const index = buildTextIndex(document.getElementById('chapterContent'));

    for (const highlight of highlights) {
        const offsets = resolveHighlightOffsets(index, highlight);
        if (!offsets) continue;

        const marks = wrapIndexedText(index, offsets.start, offsets.end, () => {
            const mark = createHighlightMarkElement(highlight.id, highlight.note, highlight.tags);
            addHighlightMarkListeners(mark, highlight.id);
            return mark;
        });
        if (marks.length > 0) createInlineNote(marks[0], highlight.id, highlight.note);
    }
}

// Text selection detection - Instant highlight on selection
const chapterContent = document.getElementById('chapterContent');
let lastHighlightId = null;
let undoToastTimeout = null;

// Create highlight when selection changes and user releases
document.addEventListener('mouseup', handleSelectionEnd);
document.addEventListener('touchend', (e) => {
    // Delay for mobile to let selection finalize
    setTimeout(() => handleSelectionEnd(e), 150);
});

function handleSelectionEnd(e) {
    const selection = window.getSelection();
    const selectedText = selection.toString().trim();

    if (selectedHighlightIds.size > 0) return;

    // Need at least 3 characters to highlight
    if (selectedText.length < 3) return;

    // Don't highlight if clicking on existing highlight or popup
    if (e && e.target && (e.target.closest('.highlight') || e.target.closest('.highlight-popup') || e.target.closest('.highlight-undo-toast'))) {
        return;
    }

    // Check if selection is within chapter content
    if (!selection.rangeCount) return;
    const range = selection.getRangeAt(0);
    if (!chapterContent.contains(range.commonAncestorContainer)) return;

    currentSelection = {
        text: selectedText,
        range: range.cloneRange()
    };

    // Get selection rect before we modify anything
    const rect = range.getBoundingClientRect();

    // Create highlight instantly
    createHighlightInstant(rect);
}

// Wrap each text node in a range with a <mark> highlight.
// Works across element boundaries by wrapping individual text node segments.
function applyHighlightToRange(range, highlightId, noteText = '', tags = []) {
    const content = document.getElementById('chapterContent');
    const textNodes = getTextNodesInRange(content, range);
    let marksApplied = 0;

    for (const textNode of textNodes) {
        const nodeRange = document.createRange();
        nodeRange.selectNodeContents(textNode);

        if (textNode === range.startContainer) {
            nodeRange.setStart(textNode, range.startOffset);
        }

        if (textNode === range.endContainer) {
            nodeRange.setEnd(textNode, range.endOffset);
        }

        if (nodeRange.collapsed || nodeRange.toString().length === 0) {
            continue;
        }

        const mark = createHighlightMarkElement(highlightId, noteText, tags);
        try {
            nodeRange.surroundContents(mark);
            addHighlightMarkListeners(mark, highlightId);
            marksApplied += 1;
        } catch (e) {
            console.warn('Could not wrap text node:', e);
        }
    }

    return marksApplied;
}

// Create highlight and show undo toast above selection
async function createHighlightInstant(selectionRect) {
    if (!currentSelection) return;

    // Calculate the actual offset in the content
    const startOffset = calculateOffset(currentSelection.range);

    const highlightData = {
        text: currentSelection.text,
        chapter_index: chapterIndex,
        chapter_href: chapterHref,
        start_offset: startOffset,
        end_offset: startOffset + currentSelection.text.length,
        color: "yellow"
    };

    try {
        const response = await fetch(`${READER.root}/api/books/${bookId}/highlights`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(highlightData)
        });

        const result = await response.json();

        if (result.success) {
            // Apply highlight to DOM
            try {
                const range = currentSelection.range;
                const createdHighlight = upsertLoadedHighlight(result.highlight);

                applyHighlightToRange(range, createdHighlight.id, createdHighlight.note, createdHighlight.tags);
                renderBulkTagSuggestions();

                // Store for undo
                lastHighlightId = createdHighlight.id;

                // Show undo toast above where the selection was
                showUndoToast(selectionRect);

            } catch (e) {
                console.error('Failed to apply highlight:', e);
            }

            // Clear selection after a short delay so user sees what was highlighted
            setTimeout(() => window.getSelection().removeAllRanges(), 1000);
        }
    } catch (error) {
        console.error('Failed to create highlight:', error);
    }
}

function showUndoToast(selectionRect) {
    const toast = document.getElementById('highlightUndoToast');
    const containerRect = document.querySelector('.content-container').getBoundingClientRect();

    // Position above the selection
    toast.classList.remove('fade-out');
    toast.classList.add('show');

    // Get toast dimensions after showing
    const toastRect = toast.getBoundingClientRect();

    // Calculate position: above the selection, centered horizontally
    let top = selectionRect.top - containerRect.top - toastRect.height - 8;
    let left = selectionRect.left - containerRect.left + (selectionRect.width / 2) - (toastRect.width / 2);

    // Keep within container bounds
    left = Math.max(0, Math.min(left, containerRect.width - toastRect.width));

    // If would go above viewport, show below instead
    if (top < -containerRect.top + 10) {
        top = selectionRect.bottom - containerRect.top + 8;
    }

    toast.style.top = `${top}px`;
    toast.style.left = `${left}px`;

    // Auto-hide after 4 seconds
    clearTimeout(undoToastTimeout);
    undoToastTimeout = setTimeout(() => {
        hideUndoToast();
    }, 4000);
}

function hideUndoToast() {
    const toast = document.getElementById('highlightUndoToast');
    toast.classList.add('fade-out');
    setTimeout(() => {
        toast.classList.remove('show', 'fade-out');
    }, 200);
    clearTimeout(undoToastTimeout);
}

async function undoLastHighlight() {
    if (!lastHighlightId) return;

    try {
        const response = await fetch(`${READER.root}/api/highlights/${lastHighlightId}`, {
            method: 'DELETE'
        });

        const result = await response.json();

        if (result.success) {
            removeHighlightLocally(lastHighlightId);

            hideUndoToast();
        }
    } catch (error) {
        console.error('Failed to undo highlight:', error);
    }
}

// Calculate offset of a range in the content
function calculateOffset(range) {
    const content = document.getElementById('chapterContent');
    const walker = createContentTextWalker(content);

    let offset = 0;
    let node;
    let found = false;

    while (node = walker.nextNode()) {
        if (node === range.startContainer) {
            offset += range.startOffset;
            found = true;
            break;
        }
        offset += node.textContent.length;
    }

    return found ? offset : 0;
}

// Show popup menu for existing highlight
function showHighlightPopup(e, highlightId) {
    e.stopPropagation();

    currentHighlightId = highlightId;

    const highlight = findHighlightById(highlightId);
    if (!highlight) return;

    // Update note button label
    const noteLabel = document.getElementById('noteButtonLabel');
    noteLabel.textContent = highlight.note ? 'Edit' : 'Note';
    renderHighlightPopupTags(highlight);
    updateBulkHighlightToolbar();

    // Position popup
    const popup = document.getElementById('highlightPopup');
    const popupTarget = e.target.closest('mark[data-highlight-id]') || e.target;
    const rect = popupTarget.getBoundingClientRect();
    const containerRect = document.querySelector('.content-container').getBoundingClientRect();

    // Position relative to the content-container
    // Both rect and containerRect are viewport-relative, so their difference
    // gives us the position within the container (which is the popup's offsetParent)
    popup.style.top = `${rect.bottom - containerRect.top + 5}px`;
    popup.style.left = `${rect.left - containerRect.left}px`;
    popup.classList.add('show');

    // Hide note editor initially
    document.getElementById('noteEditor').classList.remove('show');
}

function hideHighlightPopup() {
    document.getElementById('highlightPopup').classList.remove('show');
    document.getElementById('highlightPopupMeta').classList.remove('show');
    document.getElementById('noteEditor').classList.remove('show');
    currentHighlightId = null;
    updateBulkHighlightToolbar();
}

// Note tooltip on hover (only for highlights without inline notes visible)
function showNoteTooltip(e, highlightId) {
    // Don't show tooltip - we use inline notes now
}

function hideNoteTooltip() {
    document.getElementById('noteTooltip').classList.remove('show');
}

// Inline note management
let activeInlineEditor = null; // track currently editing note
const editorWaiters = []; // called once it is closed
// Where the page was when it last moved by itself, or null if it may be about to
let editorLayout = null;
let inlineNoteSaveTimers = {}; // debounce timers per highlight
const noteDrafts = new Map(); // edited note texts the server hasn't confirmed, by highlight
const editedNotes = new Set(); // highlights whose note was edited on this page
const savingNotes = new Set(); // highlights whose draft is being saved

function insertAfterBlock(mark, el) {
    let blockParent = mark.parentElement;
    while (blockParent && !['P', 'DIV', 'SECTION', 'LI', 'BLOCKQUOTE', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6'].includes(blockParent.tagName)) {
        blockParent = blockParent.parentElement;
    }
    if (blockParent && blockParent.parentElement) {
        blockParent.parentElement.insertBefore(el, blockParent.nextSibling);
    } else {
        mark.parentElement.insertBefore(el, mark.nextSibling);
    }
}

function createInlineNote(mark, highlightId, noteText) {
    if (!noteText || !noteText.trim()) return;

    // Remove existing inline note / placeholder if any
    removeInlineNote(highlightId);

    const noteEl = document.createElement('div');
    noteEl.className = 'inline-note';
    noteEl.dataset.forHighlight = highlightId;
    noteEl.innerHTML = `<div class="inline-note-label"><svg viewBox="0 0 16 16" fill="currentColor"><path d="M12.146.146a.5.5 0 0 1 .708 0l3 3a.5.5 0 0 1 0 .708l-10 10a.5.5 0 0 1-.168.11l-5 2a.5.5 0 0 1-.65-.65l2-5a.5.5 0 0 1 .11-.168l10-10z"/></svg> Note</div><div class="inline-note-text">${escapeHtml(noteText)}</div><div class="inline-note-editor"><textarea class="inline-note-textarea" placeholder="Add your thoughts..."></textarea><div class="inline-note-status"><span class="inline-note-hint">Esc to close</span></div></div>`;

    // Click on inline note → open in-place editor
    noteEl.addEventListener('click', (e) => {
        e.stopPropagation();
        if (!noteEl.classList.contains('editing')) {
            openInlineEditor(noteEl, highlightId);
        }
    });

    insertAfterBlock(mark, noteEl);
}

function removeInlineNote(highlightId) {
    const existing = document.querySelector(`.inline-note[data-for-highlight="${highlightId}"]`);
    if (existing) {
        if (existing.classList.contains('editing')) closeInlineEditor(existing, false);
        existing.remove();
    }
    const placeholder = document.querySelector(`.inline-note-placeholder[data-for-highlight="${highlightId}"]`);
    if (placeholder) placeholder.remove();
}

function updateInlineNote(highlightId, noteText) {
    const mark = document.querySelector(`mark[data-highlight-id="${highlightId}"]`);
    if (!mark) return;

    if (noteText && noteText.trim()) {
        createInlineNote(mark, highlightId, noteText);
    } else {
        removeInlineNote(highlightId);
    }
}

function openInlineEditor(noteEl, highlightId) {
    // Close any other active editor
    if (activeInlineEditor && activeInlineEditor !== noteEl) {
        closeInlineEditor(activeInlineEditor, true);
    }

    noteEl.classList.add('editing');
    activeInlineEditor = noteEl;
    // Switching notes can move sections between them without changing the chapter's height
    sectionOffsetsStale = true;

    const textarea = noteEl.querySelector('.inline-note-textarea');
    const highlight = findHighlightById(highlightId);
    textarea.value = noteDrafts.get(highlightId) ?? (highlight?.note || '');
    autoGrowTextarea(textarea);
    textarea.focus({ preventScroll: true }); // revealed below
    // Place cursor at end
    textarea.selectionStart = textarea.selectionEnd = textarea.value.length;

    // Update label
    const label = noteEl.querySelector('.inline-note-label');
    label.innerHTML = `<svg viewBox="0 0 16 16" fill="currentColor"><path d="M12.146.146a.5.5 0 0 1 .708 0l3 3a.5.5 0 0 1 0 .708l-10 10a.5.5 0 0 1-.168.11l-5 2a.5.5 0 0 1-.65-.65l2-5a.5.5 0 0 1 .11-.168l10-10z"/></svg> Editing`;

    // Auto-save on input with debounce
    textarea._inputHandler = () => {
        editedNotes.add(highlightId);
        noteDrafts.set(highlightId, textarea.value.trim());
        expectOwnMovement();
        autoGrowTextarea(textarea);
        debouncedSaveInlineNote(highlightId);
    };
    textarea.addEventListener('input', textarea._inputHandler);

    // Escape to close
    textarea._keydownHandler = (e) => {
        expectOwnMovement();
        if (e.key === 'Escape') {
            e.preventDefault();
            closeInlineEditor(noteEl, true);
        }
    };
    textarea.addEventListener('keydown', textarea._keydownHandler);

    // Show the whole editor. The page moves at once while editing, so that any movement
    // from here on is the reader's (see yieldToScrollingWhileEditing).
    document.getElementById('main').style.scrollBehavior = 'auto';
    noteEl.scrollIntoView({ behavior: 'instant', block: 'nearest' });
    editorLayout = getScrollLayout();
}

function closeInlineEditor(noteEl, save) {
    if (!noteEl || !noteEl.classList.contains('editing')) return;

    const highlightId = noteEl.dataset.forHighlight;
    const textarea = noteEl.querySelector('.inline-note-textarea');

    // Clean up listeners
    if (textarea._inputHandler) textarea.removeEventListener('input', textarea._inputHandler);
    if (textarea._keydownHandler) textarea.removeEventListener('keydown', textarea._keydownHandler);

    // Flush any pending save
    if (inlineNoteSaveTimers[highlightId]) {
        clearTimeout(inlineNoteSaveTimers[highlightId]);
        delete inlineNoteSaveTimers[highlightId];
    }

    const noteText = textarea.value.trim();

    // Without a draft there is nothing to save: the note may be newer elsewhere by now
    if (save) saveNoteDraft(highlightId);

    noteEl.classList.remove('editing');
    activeInlineEditor = null;
    document.getElementById('main').style.scrollBehavior = '';
    editorWaiters.splice(0).forEach(resolve => resolve());

    // If note is now empty, remove the inline note element, once that is saved
    if (!noteText && !noteDrafts.has(highlightId)) {
        noteEl.remove();
        return;
    }

    // Update the display text
    const textEl = noteEl.querySelector('.inline-note-text');
    textEl.textContent = noteText;

    // Restore label
    const label = noteEl.querySelector('.inline-note-label');
    label.innerHTML = `<svg viewBox="0 0 16 16" fill="currentColor"><path d="M12.146.146a.5.5 0 0 1 .708 0l3 3a.5.5 0 0 1 0 .708l-10 10a.5.5 0 0 1-.168.11l-5 2a.5.5 0 0 1-.65-.65l2-5a.5.5 0 0 1 .11-.168l10-10z"/></svg> Note`;
}

function autoGrowTextarea(textarea) {
    textarea.style.height = 'auto';
    textarea.style.height = textarea.scrollHeight + 'px';
}

function debouncedSaveInlineNote(highlightId) {
    clearTimeout(inlineNoteSaveTimers[highlightId]);
    inlineNoteSaveTimers[highlightId] = setTimeout(() => {
        delete inlineNoteSaveTimers[highlightId];
        saveNoteDraft(highlightId);
    }, 600);
}

// Save the draft, if any, and what it is changed to meanwhile. One request at a time, so
// that an older text can't arrive last. After a failure the draft is kept: it is tried
// again on the next edit, when the note is closed again and when leaving the page.
async function saveNoteDraft(highlightId) {
    if (savingNotes.has(highlightId)) return;
    savingNotes.add(highlightId);
    while (noteDrafts.has(highlightId)) {
        const noteText = noteDrafts.get(highlightId);
        await saveInlineNoteToServer(highlightId, noteText);
        if (noteDrafts.get(highlightId) === noteText) break; // failed
    }
    savingNotes.delete(highlightId);
}

// Once the server confirms the text it is no longer a draft.
async function saveInlineNoteToServer(highlightId, noteText) {
    showNoteStatus(highlightId, 'Saving…');
    const body = JSON.stringify({ note: noteText });
    let saved = false;
    try {
        const response = await fetch(`${READER.root}/api/highlights/${highlightId}`, {
            method: 'PUT',
            headers: {'Content-Type': 'application/json'},
            body,
            keepalive: body.length < 15000 // finish even when leaving the page; limited to 64 KB
        });
        saved = (await response.json()).success === true;
    } catch (error) {
        console.error('Failed to save note:', error);
    }
    if (saved) {
        if (noteDrafts.get(highlightId) === noteText) noteDrafts.delete(highlightId);
        // Only the note: the rest of the response may be older than what is shown
        const highlight = findHighlightById(highlightId);
        if (highlight) {
            highlight.note = noteText;
            updateHighlightMarkMetadata(highlight);
        }
    }
    showNoteStatus(highlightId, noteDrafts.has(highlightId) ? 'Not saved' : 'Saved');
}

// Next to the note's label, whether it is open or closed
function showNoteStatus(highlightId, status) {
    const noteEl = document.querySelector(`.inline-note[data-for-highlight="${highlightId}"]`);
    if (!noteEl) return;

    const label = noteEl.querySelector('.inline-note-label');
    label.dataset.saveStatus = status;
    if (status !== 'Saved') return;
    if (!findHighlightById(highlightId)?.note && !noteEl.classList.contains('editing')) noteEl.remove();
    setTimeout(() => {
        if (label.dataset.saveStatus === 'Saved') delete label.dataset.saveStatus;
    }, 1500);
}

// A note being saved right now isn't sent again: the two could arrive in either order
function saveDraftsOnLeaving() {
    noteDrafts.forEach((noteText, highlightId) => saveNoteDraft(highlightId));
}
window.addEventListener('pagehide', saveDraftsOnLeaving);

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// Copy highlight text to clipboard
function copyHighlightText() {
    const highlight = findHighlightById(currentHighlightId);
    if (!highlight) return;

    navigator.clipboard.writeText(highlight.text).then(() => {
        hideHighlightPopup();
    }).catch(err => {
        console.error('Failed to copy:', err);
    });
}

// Toggle note editor — now uses in-place editing on the inline note
function toggleNoteEditor() {
    const highlightId = currentHighlightId;
    if (!highlightId) return;

    hideHighlightPopup();

    const highlight = findHighlightById(highlightId);
    const mark = document.querySelector(`mark[data-highlight-id="${highlightId}"]`);
    if (!mark) return;

    // Ensure inline note element exists (create one if note is empty)
    let noteEl = document.querySelector(`.inline-note[data-for-highlight="${highlightId}"]`);
    if (!noteEl) {
        // Create a blank inline note element for editing
        noteEl = document.createElement('div');
        noteEl.className = 'inline-note';
        noteEl.dataset.forHighlight = highlightId;
        noteEl.innerHTML = `<div class="inline-note-label"><svg viewBox="0 0 16 16" fill="currentColor"><path d="M12.146.146a.5.5 0 0 1 .708 0l3 3a.5.5 0 0 1 0 .708l-10 10a.5.5 0 0 1-.168.11l-5 2a.5.5 0 0 1-.65-.65l2-5a.5.5 0 0 1 .11-.168l10-10z"/></svg> Note</div><div class="inline-note-text"></div><div class="inline-note-editor"><textarea class="inline-note-textarea" placeholder="Add your thoughts..."></textarea><div class="inline-note-status"><span class="inline-note-hint">Esc to close</span></div></div>`;
        noteEl.addEventListener('click', (e) => {
            e.stopPropagation();
            if (!noteEl.classList.contains('editing')) {
                openInlineEditor(noteEl, highlightId);
            }
        });
        insertAfterBlock(mark, noteEl);
    }

    // Open the in-place editor
    openInlineEditor(noteEl, highlightId);
}

// Save note (legacy — kept for compatibility, uses new inline save)
async function saveNote() {
    const note = document.getElementById('noteInput').value.trim();
    if (!currentHighlightId) return;
    noteDrafts.set(currentHighlightId, note);
    await saveNoteDraft(currentHighlightId);
    if (noteDrafts.has(currentHighlightId)) return;
    updateInlineNote(currentHighlightId, note);
    document.getElementById('noteEditor').classList.remove('show');
    hideHighlightPopup();
}

// Remove highlight
async function removeHighlight() {
    const highlightId = currentHighlightId;
    try {
        const response = await fetch(`${READER.root}/api/highlights/${highlightId}`, {
            method: 'DELETE'
        });

        const result = await response.json();

        if (result.success) {
            removeHighlightLocally(highlightId);
        }
    } catch (error) {
        console.error('Failed to remove highlight:', error);
        alert('Failed to remove highlight. Please try again.');
    }
}

async function applyBulkTags() {
    const highlightIds = Array.from(selectedHighlightIds);
    if (highlightIds.length === 0) return;

    const tagInput = document.getElementById('bulkTagInput');
    const tags = parseHighlightTagInput(tagInput.value);
    if (tags.length === 0) {
        alert('Enter at least one tag to apply.');
        tagInput.focus();
        return;
    }

    try {
        const response = await fetch(`${READER.root}/api/highlights/bulk/tags`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                highlight_ids: highlightIds,
                tags: tags,
                mode: 'add'
            })
        });
        const result = await response.json();

        if (!response.ok || !result.success) {
            throw new Error(result.detail || 'Failed to update highlight tags');
        }

        // Only the tags: a note may have been edited or saved since the response was made
        result.updated_highlights.forEach(({ id, tags }) => {
            const highlight = findHighlightById(id);
            if (!highlight) return;
            highlight.tags = normalizeHighlightTags(tags || []);
            updateHighlightMarkMetadata(highlight);
        });

        renderBulkTagSuggestions();
        tagInput.value = '';

        if (currentHighlightId) {
            renderHighlightPopupTags(findHighlightById(currentHighlightId));
        }
    } catch (error) {
        console.error('Failed to apply bulk tags:', error);
        alert('Failed to update tags. Please try again.');
    }
}

async function deleteSelectedHighlights() {
    const highlightIds = Array.from(selectedHighlightIds);
    if (highlightIds.length === 0) return;

    const confirmed = window.confirm(
        `Delete ${highlightIds.length} selected highlight${highlightIds.length === 1 ? '' : 's'}?`
    );
    if (!confirmed) return;

    try {
        const response = await fetch(`${READER.root}/api/highlights/bulk/delete`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({highlight_ids: highlightIds})
        });
        const result = await response.json();

        if (!response.ok || !result.success) {
            throw new Error(result.detail || 'Failed to delete highlights');
        }

        result.deleted_ids.forEach(highlightId => {
            removeHighlightLocally(highlightId);
        });

        clearSelectedHighlights();
    } catch (error) {
        console.error('Failed to bulk delete highlights:', error);
        alert('Failed to delete selected highlights. Please try again.');
    }
}

// Click outside to hide popups
// Hide popups/toolbars when clicking/touching outside
function handleOutsideInteraction(e) {
    if (!e.target.closest('.highlight-popup') && !e.target.closest('.highlight') && !e.target.closest('.inline-note') && !e.target.closest('.note-editor')) {
        hideHighlightPopup();
        // Close active inline editor when clicking outside
        if (activeInlineEditor && !e.target.closest('.inline-note')) {
            closeInlineEditor(activeInlineEditor, true);
        }
    }
    // Don't hide undo toast here - it has its own auto-hide timer
    // and we don't want to interfere with the highlight creation flow

    // Close/collapse sidebar when clicking on main content area
    // But NOT when clicking toolbar buttons (top-actions, search, font settings)
    const isMobile = window.innerWidth <= 768;
    const clickedOnMain = e.target.closest('#main');
    const clickedOutsideSidebar = !e.target.closest('#sidebar') && !e.target.closest('.sidebar-toggle');
    const clickedToolbar = e.target.closest('.top-actions') || e.target.closest('.search-container') || e.target.closest('.font-settings-container');

    if (clickedOutsideSidebar && clickedOnMain && !clickedToolbar) {
        if (isMobile && document.body.classList.contains('sidebar-open')) {
            // On mobile, close the sidebar overlay
            document.body.classList.remove('sidebar-open');
            updateSidebarIcon(true);
        }
    }
}

document.addEventListener('click', handleOutsideInteraction);
document.addEventListener('touchend', handleOutsideInteraction);

// The chapter is already parsed here, so don't wait for images to show highlights.
const highlightsReady = loadHighlights();
refreshNotes();
// Jumping to one does wait: images above it would shift the target.
async function jumpToLinkedHighlight() {
    await pageLoaded;
    await highlightsReady;
    await editorClosed();
    if (!latestJump) scrollToHighlightFromHash();
}
const highlightJump = jumpToLinkedHighlight();

// ===== READING PROGRESS TRACKING =====
const totalChapters = READER.totalChapters;

function getScrollPercent() {
    const mainContainer = document.getElementById('main');
    const scrollableHeight = mainContainer.scrollHeight - mainContainer.clientHeight;
    return scrollableHeight > 0 ? Math.min(1, Math.max(0, mainContainer.scrollTop / scrollableHeight)) : 0;
}

// Weight progress by section length so a 1-page preface and a 300-page section
// don't count the same (mirrors compute_percent_complete on the server).
const sectionWeights = Array.isArray(READER.sectionWeights) && READER.sectionWeights.length === totalChapters
    ? READER.sectionWeights : null;
const weightBefore = sectionWeights ? sectionWeights.slice(0, chapterIndex).reduce((a, b) => a + b, 0) : 0;
const weightTotal = sectionWeights ? sectionWeights.reduce((a, b) => a + b, 0) : 0;

function overallPercentFor(chapterPercent) {
    if (sectionWeights && weightTotal > 0) {
        return ((weightBefore + chapterPercent * sectionWeights[chapterIndex]) / weightTotal) * 100;
    }
    return totalChapters > 0 ? ((chapterIndex + chapterPercent) / totalChapters) * 100 : 100;
}

let progressFrame = null;
let shownProgress = null;
function updateReadingProgress() {
    const chapterPercent = getScrollPercent();
    const overallPercent = overallPercentFor(chapterPercent);
    document.getElementById('readingProgressFill').style.transform = `scaleX(${overallPercent / 100})`;

    const roundedOverall = Math.round(overallPercent);
    const progressText = `Section ${chapterIndex + 1} of ${totalChapters}, ${Math.round(chapterPercent * 100)}% through this section, ${roundedOverall}% through the book`;
    if (progressText === shownProgress) return;
    shownProgress = progressText;
    const progress = document.getElementById('readingProgress');
    progress.setAttribute('aria-valuenow', String(roundedOverall));
    progress.setAttribute('aria-valuetext', progressText);
    document.getElementById('readingProgressStatus').textContent = `Section ${chapterIndex + 1} of ${totalChapters} · ${roundedOverall}%`;
}

function requestProgressUpdate() {
    if (progressFrame !== null) return;
    progressFrame = requestAnimationFrame(() => {
        progressFrame = null;
        updateReadingProgress();
    });
}

// Restore scroll position when returning to a chapter. Until this is true nothing may
// be saved: the position isn't the reader's yet, or missing images make the chapter
// so short that its end looks reached (which marks the book completed for good).
let scrollRestored = false;

function scrollToPercent(percent) {
    const main = document.getElementById('main');
    main.scrollTo({ top: percent * (main.scrollHeight - main.clientHeight), behavior: 'instant' });
    scrollRatio = percent; // a resize may come before the scroll event
    updateReadingProgress();
}

// Whether this page was opened from somewhere other than this book, e.g. the library.
// No referrer (bookmarks, typed URLs) could be either, so it doesn't count.
function cameFromOutsideBook() {
    if (!document.referrer) return false;
    // Reader URLs are {root}/read/{book}/{chapter}, so siblings share a directory.
    const bookUrl = url => {
        const { href } = new URL('.', url);
        try { return decodeURI(href); } catch (e) { return href; } // e.g. a bare % in the name
    };
    return bookUrl(document.referrer) !== bookUrl(window.location.href);
}

// Whether nothing this page shows could still have been on its way to the server from
// another page of this book when it was rendered.
function isFreshPage() {
    const navigation = performance.getEntriesByType('navigation')[0];
    return navigation?.type === 'navigate' && !document.wasDiscarded && cameFromOutsideBook();
}

// Usually the position is restored after load, and asked from the server: coming from
// this book (or a reload of it, or going back) the page can be rendered before the
// outgoing one's last save arrives. Opening a book from elsewhere the rendered position
// is current, and without media that is still to change the chapter's height it can be
// used right away.
function canRestoreBeforeLoad() {
    return isFreshPage() &&
        !document.getElementById('chapterContent').querySelector('img, image, picture, video, iframe, object, embed');
}

async function loadSavedProgress() {
    try {
        const response = await fetch(`${READER.root}/api/books/${bookId}/progress`);
        if (response.ok) return await response.json();
    } catch (err) {
        console.error('Failed to load reading progress:', err);
    }
    // The page's own copy may be older than where the reader has scrolled to by now
    return getScrollLayout().top > 2 ? null : READER.savedProgress;
}

// Resolves when the smooth scroll of a jump has landed, or there was nothing to scroll.
function scrollSettled() {
    return new Promise(resolve => {
        const main = document.getElementById('main');
        let lastTop = main.scrollTop;
        const timer = setInterval(() => {
            if (main.scrollTop === lastTop) finish();
            lastTop = main.scrollTop;
        }, 150);
        const finish = () => {
            clearInterval(timer);
            main.removeEventListener('scrollend', finish);
            resolve();
        };
        main.addEventListener('scrollend', finish);
    });
}

// The jump this page's URL asks for, or null to resume the saved position. Each
// link waits only for what it targets.
function findLinkJump({ search, highlight, anchor }) {
    if (new URLSearchParams(window.location.search).has('search')) return search;
    if (window.location.hash.startsWith('#highlight-')) return highlight;
    return window.location.hash ? anchor : null;
}

// Without elastic overscroll, which goes past either end and comes back by itself.
function getScrollLayout() {
    const main = document.getElementById('main');
    const range = main.scrollHeight - main.clientHeight;
    return { top: Math.max(0, Math.min(range, main.scrollTop)), range };
}

// The page may move by itself until the next frame: a key pressed in the note can scroll
// to its caret, and anything resizing the chapter can shift it.
function expectOwnMovement() {
    editorLayout = null;
    requestAnimationFrame(() => { editorLayout = getScrollLayout(); });
}

// While a note is being edited the page also moves by itself: when the chapter's height
// changes (which the observer below may not have reported yet), or to follow the caret.
// Any other scrolling is the reader's, by whatever means.
function yieldToScrollingWhileEditing() {
    if (!activeInlineEditor) return;
    const layout = getScrollLayout();
    if (layout.range !== editorLayout?.range) editorLayout = layout;
    else if (Math.abs(layout.top - editorLayout.top) > 2 && !latestJump) startReaderJump('scroll');
}

function trackEditorMovement() {
    const main = document.getElementById('main');
    main.addEventListener('scroll', yieldToScrollingWhileEditing, { passive: true });
    // Resizing often doesn't scroll. Without noticing it, the next scroll would seem due to it.
    const resizeObserver = new ResizeObserver(() => { if (activeInlineEditor) expectOwnMovement(); });
    const content = document.getElementById('chapterContent');
    [main, content.parentElement, content].forEach(el => resizeObserver.observe(el));
}
trackEditorMovement();

// The reader scrolling before `pending` settles supersedes what is waiting for it. While
// editing a note, yieldToScrollingWhileEditing decides instead.
function yieldToScrolling(pending) {
    const mainContainer = document.getElementById('main');
    const { top } = getScrollLayout();
    const onScroll = () => {
        const moved = Math.abs(getScrollLayout().top - top) > 2;
        if (moved && !latestJump && !activeInlineEditor) startReaderJump('scroll');
    };
    mainContainer.addEventListener('scroll', onScroll, { passive: true });
    pending.then(() => mainContainer.removeEventListener('scroll', onScroll));
}

// `linkJump` settles once the page has started scrolling to its target.
async function openLink(linkJump) {
    const jumped = linkJump.catch(err => console.error('Failed to open the linked position:', err));
    // The browser scrolls to an anchor by itself, so then scrolling says nothing
    const hasAnchor = /^#(?!highlight-)/.test(window.location.hash);
    if (!hasAnchor) yieldToScrolling(jumped);

    // A stalled request may not block saving for good
    const timeout = pageLoaded.then(() => new Promise(resolve => setTimeout(resolve, 5000)));
    await Promise.race([jumped, openingSuperseded, timeout]);
}

// Wait until no note is being edited, or the reader goes elsewhere.
async function editorClosed() {
    while (activeInlineEditor && !latestJump) {
        await Promise.race([new Promise(resolve => editorWaiters.push(resolve)), openingSuperseded]);
    }
}

async function restoreSavedPosition() {
    let progress = READER.savedProgress;
    if (!canRestoreBeforeLoad()) {
        await pageLoaded;
        const request = loadSavedProgress();
        yieldToScrolling(request);
        progress = await Promise.race([request, openingSuperseded]);
    }
    if (latestJump || !isSavedHere(progress)) return;

    await highlightsReady; // their notes make the chapter longer
    // Don't scroll away from a note being edited. Nothing is saved in the meantime.
    await editorClosed();
    if (!latestJump) scrollToPercent(progress.scroll_percent);
}

// Only restore if we're on the same chapter that was saved
function isSavedHere(progress) {
    return progress?.chapter_index === chapterIndex && progress.scroll_percent > 0.01;
}

async function restoreScrollPosition(linkJump) {
    await (linkJump ? openLink(linkJump) : restoreSavedPosition());
    await pageLoaded;
    // Wait for a jump to land. A reader scrolling by hand is already where they want to be.
    if (latestJump ? latestJump.kind !== 'scroll' : linkJump) {
        if (latestJump) await anchorJump; // repeats an anchor jump made before the images were in
        await scrollSettled();
    }
    scrollRestored = true;
}

function progressPayload() {
    return JSON.stringify({
        chapter_index: chapterIndex,
        scroll_percent: getScrollPercent(),
        total_chapters: totalChapters
    });
}

// Skip saves that would send the same position again (load + restore, or
// pagehide + visibilitychange, otherwise post duplicates).
let lastSavedProgress = null; // accepted by the server or handed to a beacon
let inFlightSave = null;

function saveProgress(finalSave = false) {
    if (!scrollRestored) return;
    const url = `${READER.root}/api/books/${bookId}/progress`;
    const body = progressPayload();
    if (body === lastSavedProgress) return;
    // A request still in flight may be cancelled with the page, so a final save
    // doesn't count on it.
    if (!finalSave && body === inFlightSave?.body) return;
    if (finalSave && navigator.sendBeacon) {
        const sent = navigator.sendBeacon(url, new Blob([body], { type: 'application/json' }));
        if (sent) {
            lastSavedProgress = body;
            inFlightSave = null;
            return;
        }
    }

    const save = { body };
    inFlightSave = save;
    lastSavedProgress = null;
    // Only the newest save says what the server holds; a failed one can be retried.
    const settle = saved => {
        if (inFlightSave !== save) return;
        inFlightSave = null;
        if (saved) lastSavedProgress = body;
    };
    fetch(url, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body,
        keepalive: finalSave
    }).then(response => {
        settle(response.ok && !response.redirected); // an expired session redirects to login
    }).catch(err => {
        settle(false);
        if (!finalSave || !navigator.sendBeacon || !navigator.sendBeacon(url, new Blob([body], { type: 'application/json' }))) {
            console.error('Failed to save progress:', err);
        }
    });
}

// Debounce scroll saves
let progressTimeout = null;
document.getElementById('main').addEventListener('scroll', () => {
    requestProgressUpdate();
    if (progressTimeout) clearTimeout(progressTimeout);
    progressTimeout = setTimeout(saveProgress, 1000);
}, { passive: true });

// Persist during lifecycle transitions where beforeunload is unreliable.
window.addEventListener('pagehide', () => saveProgress(true));
document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') saveProgress(true);
});
updateReadingProgress();

// Coming back from the back/forward cache reopens this chapter without a load. Another
// page may have saved since, so what we last sent no longer says what the server holds.
function saveReopenedPage(event) {
    if (!event.persisted) return;
    lastSavedProgress = null;
    inFlightSave = null;
    saveProgress();
}
window.addEventListener('pageshow', saveReopenedPage);

// ===== CHAPTER SEARCH (CSS Highlight API + cross-chapter) =====
const useHighlightAPI = typeof CSS !== 'undefined' && CSS.highlights;
let searchRanges = [];       // Range objects for current chapter
let searchCurrentIndex = -1;
let searchDebounceTimer = null;
let searchAbortController = null;
let crossChapterResults = null; // server results cache
let flatResults = [];        // flattened list: [{chapterIndex, snippetIndex, ...}]

function toggleSearch() {
    const c = document.getElementById('searchContainer');
    c.classList.contains('show') ? closeSearch() : openSearch();
}

function openSearch() {
    const c = document.getElementById('searchContainer');
    c.classList.add('show');
    const input = document.getElementById('searchInput');
    input.value = '';
    input.focus();
    updateSearchUI();
}

function closeSearch() {
    document.getElementById('searchContainer').classList.remove('show');
    document.getElementById('searchResultsPanel').classList.remove('show');
    document.getElementById('searchResultsPanel').innerHTML = '';
    clearInChapterHighlights();
    searchRanges = [];
    searchCurrentIndex = -1;
    crossChapterResults = null;
    flatResults = [];
    document.getElementById('searchInput').value = '';
    updateSearchUI();
}

function updateSearchUI() {
    const total = flatResults.length;
    const hasMatches = total > 0;
    document.getElementById('searchPrevBtn').disabled = !hasMatches;
    document.getElementById('searchNextBtn').disabled = !hasMatches;
    if (total > 0 && searchCurrentIndex >= 0) {
        const suffix = crossChapterResults && crossChapterResults.truncated ? '+' : '';
        document.getElementById('searchInfo').textContent = `${searchCurrentIndex + 1}/${total}${suffix}`;
    } else if (total === 0 && document.getElementById('searchInput').value.trim().length >= 2) {
        document.getElementById('searchInfo').textContent = 'No results';
    } else {
        document.getElementById('searchInfo').textContent = '';
    }
}

// ---- In-chapter highlighting (CSS Highlight API with DOM fallback) ----

// The chapter's text as runs of adjacent text nodes, each indexed like buildTextIndex.
// Saved highlights and their notes don't interrupt a run; any other element does.
function collectSearchRuns(content) {
    const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
        acceptNode(node) {
            if (node.nodeType === Node.TEXT_NODE) return NodeFilter.FILTER_ACCEPT;
            if (node.matches('.inline-note, script, style')) return NodeFilter.FILTER_REJECT;
            return node.matches('mark.highlight') ? NodeFilter.FILTER_SKIP : NodeFilter.FILTER_ACCEPT;
        }
    });

    const runs = [];
    let run = null;
    let runParent = null;
    let node;
    while (node = walker.nextNode()) {
        if (node.nodeType !== Node.TEXT_NODE) {
            run = null;
            continue;
        }
        let parent = node.parentElement;
        while (parent.matches('mark.highlight')) parent = parent.parentElement;
        if (!run || parent !== runParent) {
            run = [];
            runs.push(run);
            runParent = parent;
        }
        const previous = run[run.length - 1];
        run.push({ node, start: previous ? previous.start + previous.node.length : 0 });
    }
    return runs;
}

// Lowercase `text` as the server does, with a way back to the original characters a
// lowercase span covers: a few characters grow when lowercased (İ becomes two units).
function lowercaseWithOffsets(text) {
    const lower = text.toLowerCase();
    if (lower.length === text.length) return { lower, toOriginal: (start, end) => [start, end] };

    const offsets = [];
    let position = 0;
    for (const char of text) {
        for (let i = 0; i < char.toLowerCase().length; i++) offsets.push(position);
        position += char.length;
    }
    offsets.push(position);
    return {
        lower,
        toOriginal(start, end) {
            while (offsets[end] === offsets[end - 1]) end++; // ends within a character: take all of it
            return [offsets[start], offsets[end]];
        }
    };
}

function highlightInChapter(query) {
    clearInChapterHighlights();
    searchRanges = [];
    if (!query || query.length < 2) return;

    const qLower = query.toLowerCase();
    for (const run of collectSearchRuns(document.getElementById('chapterContent'))) {
        const { lower, toOriginal } = lowercaseWithOffsets(run.map(entry => entry.node.data).join(''));
        // Step like the server, so the nth match here is the nth result there
        for (let idx = 0; (idx = lower.indexOf(qLower, idx)) !== -1; idx += query.length) {
            const [start, end] = toOriginal(idx, idx + qLower.length);
            const first = run[findTextEntry(run, start)];
            const last = run[findTextEntry(run, end - 1)];
            const range = document.createRange();
            range.setStart(first.node, start - first.start);
            range.setEnd(last.node, end - last.start);
            if (!useHighlightAPI) {
                // DOM fallback: wrap the match, in one span per text node it covers
                const matchIndex = searchRanges.length;
                wrapIndexedText(run, start, end, () => {
                    const span = document.createElement('span');
                    span.className = 'search-match';
                    span.dataset.match = matchIndex;
                    return span;
                });
            }
            searchRanges.push(range);
        }
    }

    if (useHighlightAPI) CSS.highlights.set('search-results', new Highlight(...searchRanges));
}

function clearInChapterHighlights() {
    if (useHighlightAPI) {
        CSS.highlights.delete('search-results');
        CSS.highlights.delete('search-current');
    } else {
        document.querySelectorAll('#chapterContent .search-match').forEach(el => {
            const parent = el.parentNode;
            while (el.firstChild) parent.insertBefore(el.firstChild, el);
            parent.removeChild(el);
            parent.normalize();
        });
    }
}

// Mark the selected result if it is in this chapter. Returns the Range (or, in the
// DOM fallback, the element) to scroll to, or null.
function markCurrentMatch() {
    const current = flatResults[searchCurrentIndex];
    if (!current || current.chapterIndex !== chapterIndex) return null;

    const range = searchRanges[current.localIndex];
    if (!range) return null;
    if (useHighlightAPI) {
        CSS.highlights.set('search-current', new Highlight(range));
        return range;
    }
    document.querySelectorAll('#chapterContent .search-match.current').forEach(el => el.classList.remove('current'));
    const spans = document.querySelectorAll(`#chapterContent .search-match[data-match="${current.localIndex}"]`);
    spans.forEach(span => span.classList.add('current'));
    return spans[0] || null;
}

function scrollToCurrentMatch(opening = false) {
    const match = markCurrentMatch();
    if (!match) return;

    const main = document.getElementById('main');
    const rect = match.getBoundingClientRect();
    let top;
    if (useHighlightAPI) {
        // Land the match in the visible area below the search bar/results panel, not under it.
        const panel = document.getElementById('searchResultsPanel');
        const bar = document.getElementById('searchContainer');
        const overlay = panel.classList.contains('show') ? panel : bar;
        const occludedBottom = Math.max(0, overlay.getBoundingClientRect().bottom);
        const visibleTop = Math.min(occludedBottom, main.clientHeight * 0.6);
        top = main.scrollTop + rect.top - (visibleTop + (main.clientHeight - visibleTop) / 3);
    } else {
        top = main.scrollTop + rect.top - (main.clientHeight - rect.height) / 2;
    }
    if (canScrollTo(top) && !opening) startReaderJump('search');

    if (useHighlightAPI) main.scrollTo({ top, behavior: 'smooth' });
    // Native, so it also scrolls code listings and tables the match is inside
    else match.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

// Wrapping saved highlights moves text that existing search matches point into.
function refreshSearchMatches() {
    if (!crossChapterResults) return;
    highlightInChapter(crossChapterResults.query);
    markCurrentMatch();
}

// ---- Cross-chapter search via server ----
// `opening`: for the page's own URL rather than a request made on the page.
async function performSearch(query, opening = false) {
    const jumpBefore = latestJump;
    clearInChapterHighlights();
    searchRanges = [];
    searchCurrentIndex = -1;
    crossChapterResults = null;
    flatResults = [];
    document.getElementById('searchResultsPanel').innerHTML = '';
    document.getElementById('searchResultsPanel').classList.remove('show');

    if (!query || query.length < 2) {
        updateSearchUI();
        return;
    }

    // Abort previous request
    if (searchAbortController) searchAbortController.abort();
    searchAbortController = new AbortController();

    try {
        const resp = await fetch(`${READER.root}/api/books/${bookId}/search?q=${encodeURIComponent(query)}`, {
            signal: searchAbortController.signal
        });
        const data = await resp.json();
        crossChapterResults = data;

        // Build flat results list
        flatResults = [];
        let localCountForCurrentChapter = 0;
        for (const chapter of data.results) {
            for (let si = 0; si < chapter.matches.length; si++) {
                const isCurrentChapter = chapter.chapter_index === chapterIndex;
                flatResults.push({
                    chapterIndex: chapter.chapter_index,
                    chapterTitle: chapter.chapter_title,
                    snippet: chapter.matches[si].snippet,
                    matchStart: chapter.matches[si].match_start,
                    matchLen: chapter.matches[si].match_len,
                    localIndex: isCurrentChapter ? localCountForCurrentChapter : -1,
                });
                if (isCurrentChapter) localCountForCurrentChapter++;
            }
        }

        // Highlight current chapter
        highlightInChapter(query);

        // Build results panel
        renderResultsPanel(data, query);

        // Auto-select first result in current chapter, or first overall
        if (flatResults.length > 0) {
            const firstLocal = flatResults.findIndex(r => r.chapterIndex === chapterIndex);
            searchCurrentIndex = firstLocal >= 0 ? firstLocal : 0;
            updateSearchUI();
            highlightActiveResult();
            if (flatResults[searchCurrentIndex].chapterIndex === chapterIndex && latestJump === jumpBefore && !opening) {
                scrollToCurrentMatch();
            }
        } else {
            updateSearchUI();
        }
    } catch(e) {
        if (e.name !== 'AbortError') console.error('Search failed:', e);
    }
}

function renderResultsPanel(data, query) {
    const panel = document.getElementById('searchResultsPanel');
    if (!data.results.length) { panel.innerHTML = ''; return; }

    let html = '';
    let globalIdx = 0;
    for (const chapter of data.results) {
        const isCurrent = chapter.chapter_index === chapterIndex;
        const label = isCurrent ? `${chapter.chapter_title} (this chapter)` : chapter.chapter_title;
        html += `<div class="search-results-chapter"><div class="search-results-chapter-title">${escapeHtml(label)} · ${chapter.count}</div>`;
        for (const match of chapter.matches) {
            // Insert <mark> around the matched text in snippet
            const s = match.snippet;
            const before = escapeHtml(s.substring(0, match.match_start));
            const matched = escapeHtml(s.substring(match.match_start, match.match_start + match.match_len));
            const after = escapeHtml(s.substring(match.match_start + match.match_len));
            const activeClass = globalIdx === searchCurrentIndex ? ' active' : '';
            html += `<div class="search-result-item${activeClass}" data-idx="${globalIdx}" onclick="jumpToResult(${globalIdx})">${before}<mark>${matched}</mark>${after}</div>`;
            globalIdx++;
        }
        html += '</div>';
    }
    panel.innerHTML = html;
    panel.classList.add('show');
}

function highlightActiveResult() {
    document.querySelectorAll('.search-result-item.active').forEach(el => el.classList.remove('active'));
    const item = document.querySelector(`.search-result-item[data-idx="${searchCurrentIndex}"]`);
    if (item) {
        item.classList.add('active');
        item.scrollIntoView({ block: 'nearest' });
    }
}

function jumpToResult(idx) {
    searchCurrentIndex = idx;
    const result = flatResults[idx];
    if (!result) return;

    if (result.chapterIndex !== chapterIndex) {
        // Navigate to other chapter with search query preserved
        const query = document.getElementById('searchInput').value.trim();
        window.location.href = `${READER.root}/read/${READER.bookId}/${result.chapterIndex}?search=${encodeURIComponent(query)}&si=${idx}`;
    } else {
        updateSearchUI();
        highlightActiveResult();
        scrollToCurrentMatch();
    }
}

function searchNav(direction) {
    if (flatResults.length === 0) return;
    searchCurrentIndex += direction;
    if (searchCurrentIndex >= flatResults.length) searchCurrentIndex = 0;
    if (searchCurrentIndex < 0) searchCurrentIndex = flatResults.length - 1;

    const result = flatResults[searchCurrentIndex];
    if (result.chapterIndex !== chapterIndex) {
        // Cross-chapter navigation
        const query = document.getElementById('searchInput').value.trim();
        window.location.href = `${READER.root}/read/${READER.bookId}/${result.chapterIndex}?search=${encodeURIComponent(query)}&si=${searchCurrentIndex}`;
    } else {
        updateSearchUI();
        highlightActiveResult();
        scrollToCurrentMatch();
    }
}

// Input handler with debounce
document.getElementById('searchInput').addEventListener('input', (e) => {
    if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
    const query = e.target.value.trim();
    // Live search from 3 chars; 2-char queries (e.g. "AI") run on Enter.
    if (query.length === 2) return;
    searchDebounceTimer = setTimeout(() => {
        performSearch(query);
    }, 300);
});

// Keyboard shortcuts
document.getElementById('searchInput').addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); closeSearch(); }
    else if (e.key === 'Enter') {
        e.preventDefault();
        const query = e.target.value.trim();
        const searchedFor = crossChapterResults && crossChapterResults.query;
        if (query.length >= 2 && query !== searchedFor) {
            if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
            performSearch(query);
        } else {
            e.shiftKey ? searchNav(-1) : searchNav(1);
        }
    }
});

document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'f') {
        e.preventDefault();
        openSearch();
    }
    if (e.key === 'Escape' && document.getElementById('searchContainer').classList.contains('show')) {
        e.preventDefault();
        closeSearch();
    }
});

// Restore search state when navigating between chapters
async function restoreSearch() {
    const params = new URLSearchParams(window.location.search);
    const query = params.get('search');
    if (query) {
        document.getElementById('searchContainer').classList.add('show');
        document.getElementById('searchInput').value = query;
        // Small delay to let chapter content render
        await new Promise(resolve => setTimeout(resolve, 200));
        await performSearch(query, true);
        const si = parseInt(params.get('si'));
        if (!isNaN(si) && si < flatResults.length) {
            searchCurrentIndex = si;
            updateSearchUI();
            highlightActiveResult();
        }
        await editorClosed();
        if (!latestJump && flatResults[searchCurrentIndex]?.chapterIndex === chapterIndex) scrollToCurrentMatch(true);
    }
}

// ===== OPEN AT THE RIGHT POSITION =====
const linkJump = findLinkJump({ search: restoreSearch(), highlight: highlightJump, anchor: anchorJump });
// Record the opened chapter once its position is restored, so it is never saved as 0%.
restoreScrollPosition(linkJump).then(() => setTimeout(saveProgress, 200));
