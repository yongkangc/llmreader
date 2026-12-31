/** Library page: search and tag filter, book actions, uploads, offline downloads. */
(() => {
    const ROOT = document.body.dataset.root;
    const $ = (id) => document.getElementById(id);
    const books = [...document.querySelectorAll('.book')];
    let activeBook = null;   // element whose menu or dialog is open
    let menuOpener = null;
    let downloaded = new Set();

    // --- Toasts and API ---

    function toast(text, { type = '', sticky = false } = {}) {
        const el = document.createElement('div');
        el.className = `toast ${type}`;
        el.textContent = text;
        $('toasts').append(el);
        if (!sticky) setTimeout(() => el.remove(), type === 'error' ? 7000 : 3500);
        return el;
    }

    async function api(path, options = {}) {
        let response;
        try {
            response = await fetch(ROOT + path, options);
        } catch {
            throw new Error("Can't reach the server");
        }
        const body = await response.json().catch(() => null);
        if (!response.ok) throw new Error(body?.detail || `Request failed (${response.status})`);
        if (!body) throw new Error('Your session expired. Reload to log in.');
        return body;
    }
    const putJson = (path, data) => api(path, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
    });
    const bookPath = (id) => `/api/books/${encodeURIComponent(id)}`;

    // --- Search and filter ---

    const search = $('search');
    const chips = [...document.querySelectorAll('.chip')];
    const fold = (text) => text.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const haystacks = new Map(books.map((book) => {
        const { title, author, tags } = book.dataset;
        return [book, fold(`${title} ${author} ${tags}`)];
    }));

    function applyFilter() {
        const words = fold(search.value).split(/\s+/).filter(Boolean);
        const tag = chips.find((chip) => chip.getAttribute('aria-pressed') === 'true')?.dataset.filter || '';
        const seen = new Set();
        let shown = 0;
        document.body.classList.toggle('filtering', Boolean(words.length || tag));
        for (const book of books) {
            const matches = words.every((word) => haystacks.get(book).includes(word))
                && (!tag || book.closest('.shelf').dataset.tag === tag);
            // A book with several tags is on several shelves: show it once in the flat list.
            const duplicate = (words.length || tag) && seen.has(book.dataset.id);
            book.hidden = !matches || duplicate;
            if (!book.hidden) { shown += 1; seen.add(book.dataset.id); }
        }
        if ($('noResults')) {
            $('noResults').hidden = shown > 0;
            $('noResults').querySelector('span').textContent = search.value.trim();
        }
    }

    search.addEventListener('input', () => {
        // Search covers the whole library, whatever tag was selected.
        if (search.value) chips.forEach((chip) => chip.setAttribute('aria-pressed', String(!chip.dataset.filter)));
        applyFilter();
    });
    chips.forEach((chip) => chip.addEventListener('click', () => {
        search.value = '';
        const next = chip.getAttribute('aria-pressed') === 'true' ? chips[0] : chip;
        chips.forEach((other) => other.setAttribute('aria-pressed', String(other === next)));
        applyFilter();
    }));

    // --- Collapsible shelves ---

    const savedShelves = JSON.parse(localStorage.getItem('collapsedSections') || '{}');
    function setCollapsed(shelf, collapsed) {
        shelf.classList.toggle('collapsed', collapsed);
        shelf.querySelector('[data-action="collapse"]').setAttribute('aria-expanded', String(!collapsed));
    }
    document.querySelectorAll('.shelf').forEach((shelf) => {
        if (shelf.dataset.tag in savedShelves) setCollapsed(shelf, savedShelves[shelf.dataset.tag]);
    });

    // --- Menus ---

    function openMenu(menu, opener) {
        closeMenu();
        menuOpener = opener;
        opener.setAttribute('aria-expanded', 'true');
        menu.hidden = false;
        $('menuBackdrop').hidden = false;
        const anchor = opener.getBoundingClientRect();
        const { offsetWidth: width, offsetHeight: height } = menu;
        const below = anchor.bottom + 6;
        menu.style.left = `${Math.max(8, Math.min(anchor.right - width, innerWidth - width - 8))}px`;
        menu.style.top = `${below + height < innerHeight - 8 ? below : Math.max(8, anchor.top - height - 6)}px`;
        menu.querySelector('[role="menuitem"]').focus({ preventScroll: true });
    }

    function closeMenu() {
        if (!menuOpener) return;
        document.querySelectorAll('.menu').forEach((menu) => { menu.hidden = true; });
        $('menuBackdrop').hidden = true;
        menuOpener.setAttribute('aria-expanded', 'false');
        menuOpener.focus({ preventScroll: true });
        menuOpener = null;
    }

    function openBookMenu(opener) {
        activeBook = opener.closest('[data-id]');
        const menu = $('bookMenu');
        const label = (action, text) => { menu.querySelector(`[data-action="${action}"] span`).textContent = text; };
        menu.querySelector('.menu-title').textContent = activeBook.dataset.title;
        label('complete', activeBook.dataset.completed === 'true' ? 'Mark as not finished' : 'Mark as finished');
        label('offline', downloaded.has(activeBook.dataset.id) ? 'Remove offline copy' : 'Download for offline');
        openMenu(menu, opener);
    }

    // --- Dialogs ---

    function openDialog(dialog) {
        dialog.querySelector('.dialog-book').textContent = activeBook.dataset.title;
        dialog.querySelector('.dialog-error').textContent = '';
        dialog.showModal();
    }
    const splitTags = (value) => value.split(',').map((tag) => tag.trim().toLowerCase()).filter(Boolean);
    const allTags = [...new Set(books.flatMap((book) => splitTags(book.dataset.tags)))].sort();

    function renderTagSuggestions() {
        const current = splitTags($('tagInput').value);
        $('tagSuggestions').replaceChildren(...allTags.filter((tag) => !current.includes(tag)).map((tag) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = tag;
            button.onclick = () => {
                $('tagInput').value = [...splitTags($('tagInput').value), tag].join(', ');
                renderTagSuggestions();
                $('tagInput').focus();
            };
            return button;
        }));
    }
    $('tagInput').addEventListener('input', renderTagSuggestions);

    /** Run request when dialog is submitted; reload on success, keep it open on failure. */
    function onSubmit(dialog, request) {
        dialog.addEventListener('submit', async (event) => {
            event.preventDefault();
            const submit = dialog.querySelector('[type="submit"]');
            submit.disabled = true;
            try {
                await request(activeBook.dataset.id);
                location.reload();
            } catch (error) {
                dialog.querySelector('.dialog-error').textContent = error.message;
            } finally {
                submit.disabled = false;
            }
        });
        dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
    }
    onSubmit($('tagDialog'), (id) => putJson(`${bookPath(id)}/tags`, { tags: splitTags($('tagInput').value) }));
    onSubmit($('deleteDialog'), (id) => api(bookPath(id), { method: 'DELETE' }));

    // --- Uploads ---

    let pendingFiles = 0;   // across overlapping drops, so one can't reload the page under another
    let addedAny = false;
    let uploadFailed = false;

    async function upload(files) {
        const accepted = files.filter((file) => /\.(epub|pdf)$/i.test(file.name));
        if (accepted.length < files.length) toast('Only EPUB and PDF files can be added', { type: 'error' });
        if (accepted.length < files.length) uploadFailed = true;
        pendingFiles += accepted.length;
        for (const file of accepted) {
            const busy = toast(`Adding ${file.name}…`, { type: 'busy', sticky: true });
            const data = new FormData();
            data.append('file', file, file.name);
            try {
                const { title } = await api('/upload', { method: 'POST', body: data });
                toast(`Added “${title}”`);
                addedAny = true;
            } catch (error) {
                uploadFailed = true;
                toast(`${file.name}: ${error.message}`, { type: 'error' });
            } finally {
                pendingFiles -= 1;
                busy.remove();
            }
        }
        // Leave errors on screen long enough to read before reloading.
        if (addedAny && !pendingFiles) setTimeout(() => { if (!pendingFiles) location.reload(); }, uploadFailed ? 4000 : 600);
    }
    $('fileInput').addEventListener('change', (event) => {
        upload([...event.target.files]);
        event.target.value = '';
    });

    let dragDepth = 0;
    const draggingFiles = (event) => event.dataTransfer?.types.includes('Files');
    const showDrop = (show) => { $('dropOverlay').hidden = !show; };
    addEventListener('dragenter', (event) => { if (draggingFiles(event)) { dragDepth += 1; showDrop(true); } });
    addEventListener('dragleave', (event) => { if (draggingFiles(event)) { dragDepth -= 1; showDrop(dragDepth > 0); } });
    addEventListener('dragover', (event) => { if (draggingFiles(event)) event.preventDefault(); });
    addEventListener('drop', (event) => {
        if (!draggingFiles(event)) return;
        event.preventDefault();
        dragDepth = 0;
        showDrop(false);
        upload([...event.dataTransfer.files]);
    });

    // --- Offline copies ---

    async function refreshOffline() {
        if (!window.OfflineDB) return;
        try {
            await OfflineDB.runCleanup();
            downloaded = new Set((await OfflineDB.getDownloadedBooks()).map((book) => book.book_id));
            books.forEach((book) => { book.querySelector('.offline-mark').hidden = !downloaded.has(book.dataset.id); });
            const usage = await OfflineDB.getStorageUsage();
            $('storageUsage').textContent = `Offline: ${usage.bookCount} books, ${OfflineDB.formatBytes(usage.total)}`;
        } catch (error) {
            console.error('[Offline] Could not read offline storage:', error);
        }
    }

    async function toggleOffline({ id, title }) {
        if (!window.OfflineDB) { toast('Offline storage is not available', { type: 'error' }); return; }
        if (downloaded.has(id)) {
            await OfflineDB.removeDownloadedBook(id);
            toast('Offline copy removed');
        } else {
            const busy = toast(`Downloading “${title}”…`, { type: 'busy', sticky: true });
            try {
                await OfflineDB.downloadBook(id, (done, total) => {
                    busy.textContent = `Downloading “${title}” ${Math.round(done / total * 100)}%`;
                });
                toast(`“${title}” is available offline`);
            } catch (error) {
                toast(`Download failed: ${error.message}`, { type: 'error' });
            } finally {
                busy.remove();
            }
        }
        await refreshOffline();
    }

    // --- Actions ---

    const actions = {
        add: () => $('fileInput').click(),
        menu: (button) => openBookMenu(button),
        account: (button) => openMenu($('accountMenu'), button),
        collapse: (button) => {
            const shelf = button.closest('.shelf');
            const collapsed = !shelf.classList.contains('collapsed');
            setCollapsed(shelf, collapsed);
            savedShelves[shelf.dataset.tag] = collapsed;
            localStorage.setItem('collapsedSections', JSON.stringify(savedShelves));
        },
        complete: async () => {
            const { id, completed } = activeBook.dataset;
            try {
                await putJson(`${bookPath(id)}/completed`, { completed: completed !== 'true' });
                location.reload();
            } catch (error) {
                toast(error.message, { type: 'error' });
            }
        },
        tags: () => {
            $('tagInput').value = splitTags(activeBook.dataset.tags).join(', ');
            renderTagSuggestions();
            openDialog($('tagDialog'));
            $('tagInput').focus();
        },
        offline: () => toggleOffline(activeBook.dataset),
        delete: () => openDialog($('deleteDialog')),
        storage: () => {
            const days = Math.round(OfflineDB.TTL_MS / 86400000);
            toast(`Offline copies are kept for ${days} days, up to ${OfflineDB.MAX_BOOKS} books.`);
        },
        'close-dialog': (button) => button.closest('dialog').close(),
    };

    document.addEventListener('click', (event) => {
        const button = event.target.closest('[data-action]');
        if (!button) return;
        if (button.closest('.menu')) closeMenu();
        actions[button.dataset.action](button);
    });
    $('menuBackdrop').addEventListener('click', closeMenu);
    addEventListener('resize', closeMenu);
    addEventListener('scroll', closeMenu, { passive: true });

    document.addEventListener('keydown', (event) => {
        if (menuOpener) {
            const items = [...document.querySelectorAll('.menu:not([hidden]) [role="menuitem"]')];
            const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
            if (step) {
                event.preventDefault();
                items[(items.indexOf(document.activeElement) + step + items.length) % items.length].focus();
            } else if (event.key === 'Escape' || event.key === 'Tab') {
                event.preventDefault();
                closeMenu();
            }
            return;
        }
        if (event.key === 'Escape' && event.target === search) {
            search.value = '';
            applyFilter();
            search.blur();
        } else if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.target.closest('input, dialog')) {
            event.preventDefault();
            search.focus();
        }
    });

    // --- Startup ---

    const relative = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });
    document.querySelectorAll('.resume time').forEach((time) => {
        const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(time.dateTime).setHours(0, 0, 0, 0)) / 86400000);
        if (Number.isNaN(days)) return;
        const [amount, unit] = days < 14 ? [days, 'day'] : days < 60 ? [Math.round(days / 7), 'week'] : [Math.round(days / 30), 'month'];
        time.textContent = `Read ${relative.format(-amount, unit)}`;
    });

    const updateOnline = () => { $('offlinePill').hidden = navigator.onLine; };
    addEventListener('offline', updateOnline);
    addEventListener('online', () => { updateOnline(); window.OfflineDB?.flushOutbox(); });
    updateOnline();
    refreshOffline();

    // Have the books most likely to be opened ready
    const chapterUrlOf = (element) => element.closest('a[href*="/read/"]')?.getAttribute('href');
    prefetchOnIntent(chapterUrlOf, 'open');
    whenIdle(() => document.querySelectorAll('.resume > a').forEach((link, i) => {
        if (i < 3) prefetchChapter(chapterUrlOf(link), 'open');
    }));

    if ('serviceWorker' in navigator) {
        navigator.serviceWorker.register(`${ROOT}/sw.js`, { scope: `${ROOT}/` })
            .catch((error) => console.error('[Offline] SW registration failed:', error));
    }
})();
