"""Runs sw.js in Node against minimal stand-ins for the browser's caches and network."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "static" / "sw.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

BROWSER = """
const listeners = {}, stores = new Map(), requests = [];
globalThis.self = { location: new URL('https://x/s/reader/sw.js'), addEventListener: (type, f) => { listeners[type] = f; } };
Object.defineProperty(globalThis, 'navigator', { value: { onLine: true } });
globalThis.caches = {
    open: async name => {
        if (!stores.has(name)) stores.set(name, new Map());
        const store = stores.get(name);
        return {
            match: async key => store.get(key)?.clone(), keys: async () => [...store.keys()], delete: async key => store.delete(key),
            put: async (key, response) => { store.delete(key); store.set(key, response); },
        };
    },
    match: async () => undefined, keys: async () => [...stores.keys()], delete: async name => stores.delete(name),
};
let answer = url => new Response('page ' + url, { headers: { 'Referrer-Policy': 'same-origin', 'Content-Encoding': 'gzip' } });
globalThis.fetch = async request => {
    requests.push(request.url.replace('https://x/s/reader', ''));
    return answer(request.url);
};
const settled = [];
function send(path, { mode = 'navigate', method = 'GET', headers = {}, cache = 'default', preloadResponse } = {}) {
    let response;
    const request = { url: 'https://x/s/reader' + path, mode, method, cache, headers: new Headers(headers) };
    listeners.fetch({ request, preloadResponse, waitUntil: p => settled.push(p), respondWith: r => { response = r; } });
    return response;
}
const prefetch = (path, mode = 'turn') => send(path, { mode: 'cors', headers: { 'X-Reader-Prefetch': mode } });
globalThis.getChapterFromIDB = null;
"""


def run_js(steps: str):
    source = SCRIPT.read_text(encoding="utf-8").replace("async function getChapterFromIDB", "async function unusedIDB")
    program = f"""{BROWSER}
{source}
let downloaded = null;
getChapterFromIDB = async () => downloaded;
(async () => {{ {steps} }})().then(r => {{ console.log(JSON.stringify(r)); process.exit(); }});"""
    result = subprocess.run(["node", "-e", program], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_a_prefetched_chapter_opens_without_the_network_once():
    assert run_js("""
        await prefetch('/read/b/2');
        const first = await send('/read/b/2'), again = await send('/read/b/2');
        return [first.headers.get('Referrer-Policy'), first.headers.get('Content-Encoding'), await first.text(), requests, again.status]
    """) == ["same-origin", None, "page https://x/s/reader/read/b/2", ["/read/b/2", "/read/b/2"], 200]


def test_opening_waits_for_a_prefetch_under_way():
    assert run_js("""
        let arrive; answer = () => new Promise(resolve => { arrive = () => resolve(new Response('late')); });
        prefetch('/read/b/2');
        await new Promise(r => setTimeout(r, 5));
        const page = send('/read/b/2'); arrive();
        return [await (await page).text(), requests.length]
    """) == ["late", 1]


@pytest.mark.parametrize("options, expected", [
    ("{}", "fetched"), ("{ preloadResponse: Promise.resolve(new Response('preloaded')) }", "preloaded"),
])
def test_a_stalled_prefetch_does_not_hold_up_the_page(options, expected):
    assert run_js(f"""
        let aborted = false;
        fetch = async (request, {{ signal }} = {{}}) => signal
            ? new Promise((_, reject) => signal.addEventListener('abort', () => {{ aborted = true; reject(new Error()); }}))
            : new Response('fetched');
        const timer = setTimeout; globalThis.setTimeout = (f, ms) => timer(f, ms / 100);
        prefetch('/read/b/2'); await new Promise(r => timer(r, 5));
        return [await (await send('/read/b/2', {options})).text(), aborted]
    """) == [expected, True]


@pytest.mark.parametrize("before, options", [
    ("", "{ cache: 'no-cache' }"), ("", "{ cache: 'reload' }"), ("navigator.onLine = false", "{}"),
    ("Date.now = () => real() + 31 * 60000", "{}"),
])
def test_reloads_going_offline_and_old_copies_skip_the_prefetched_chapter(before, options):
    assert run_js(f"""
        const real = Date.now; await prefetch('/read/b/2'); {before};
        await send('/read/b/2', {options}); return requests.length
    """) == 2


@pytest.mark.parametrize("minutes, mode, count", [(1, "turn", 1), (11, "turn", 2), (1, "open", 2)])
def test_prefetching_again_only_when_needed(minutes, mode, count):
    assert run_js(f"""
        const real = Date.now; await prefetch('/read/b/2');
        Date.now = () => real() + {minutes} * 60000;
        await prefetch('/read/b/2', '{mode}'); return requests.length
    """) == count


def test_opening_replaces_a_prefetch_for_turning():
    assert run_js("""
        const headers = [];
        fetch = (request, { signal }) => new Promise((resolve, reject) => {
            headers.push(request.headers.get('X-Reader-Prefetch'));
            signal.addEventListener('abort', () => reject(new Error()));
            setTimeout(() => resolve(new Response(request.headers.get('X-Reader-Prefetch'))), 10);
        });
        prefetch('/read/b/2', 'turn'); await new Promise(r => setTimeout(r, 5)); await prefetch('/read/b/2', 'open');
        return [headers, await (await send('/read/b/2')).text(), prefetching.size]
    """) == [["turn", "open"], "open", 0]


@pytest.mark.parametrize("response", [
    "new Response('', { status: 404 })", "Object.defineProperty(new Response('login'), 'redirected', { value: true })",
    "Promise.reject(new Error('offline'))",
])
def test_failed_prefetches_are_not_kept(response):
    assert run_js(f"""
        answer = () => {response}; const status = (await prefetch('/read/b/2')).status;
        answer = () => new Response('good'); return [status, await (await send('/read/b/2')).text()]
    """) == [204, "good"]


def test_few_chapters_are_kept_and_none_after_signing_out():
    assert run_js("""
        for (let i = 0; i < 15; i++) await prefetch('/read/b/' + i);
        const kept = [...stores.get(PREFETCH_CACHE).keys()];
        await send('/logout'); await Promise.all(settled);
        return [kept.length, kept[0], stores.has(PREFETCH_CACHE)]
    """) == [12, "/s/reader/read/b/3", False]


def test_an_expired_session_reaches_the_login_page():
    assert run_js("""
        const redirect = { ok: false, status: 0, type: 'opaqueredirect' };
        return (await send('/read/b/2', { preloadResponse: Promise.resolve(redirect) })) === redirect && requests.length === 0
    """) is True


@pytest.mark.parametrize("answer, status", [
    ("new Response('gone', { status: 404 })", 404), ("new Response('', { status: 503 })", 503), ("Promise.reject(new Error())", 404),
])
def test_without_a_download_the_servers_answer_is_shown(answer, status):
    assert run_js(f"answer = () => {answer}; return (await send('/read/b/2')).status") == status


def test_a_downloaded_chapter_opens_offline():
    assert run_js("""
        answer = () => Promise.reject(new Error()); downloaded = {};
        caches.match = async () => new Response('shell'); return (await send('/read/b/2')).text()
    """) == "shell"


def test_saves_are_passed_on():
    """Otherwise Chrome drops the reading position sent while leaving the page."""
    assert run_js("await send('/api/books/b/progress', { mode: 'no-cors', method: 'POST' }); return requests") == ["/api/books/b/progress"]


@pytest.mark.parametrize("path, options", [
    ("/api/books/b/progress", "{ mode: 'cors' }"), ("/static/a.js?v=1", "{ mode: 'no-cors' }"),
    ("/read/b/2", "{ mode: 'cors' }"),
])
def test_other_requests_are_left_to_the_browser(path, options):
    assert run_js(f"return send('{path}', {options}) === undefined") is True
