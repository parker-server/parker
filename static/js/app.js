/**
 * 1. GLOBAL FETCH WRAPPER (For Alpine.js & Custom JS)
 * Automatically injects JWT token and handles 401 Redirects.
 */
(function() {

    const storage = window.parker.storage;
    const originalFetch = window.fetch;
    let isRefreshing = false;
    let refreshPromise = null;
    let refreshTimer = null;
    let failedQueue = [];
    const REFRESH_SKEW_SECONDS = 90;
    const IDLE_TIMEOUT_SECONDS = 2 * 60 * 60;
    const LAST_ACTIVITY_KEY = 'lastActivityAt';
    const REFRESH_REQUEST_TIMEOUT_MS = 15 * 1000;
    const NAVIGATION_REFRESH_TIMEOUT_MS = 2 * 1000;

    const processQueue = (error, token = null) => {
        failedQueue.forEach(prom => {
            if (error) {
                prom.reject(error);
            } else {
                prom.resolve(token);
            }
        });
        failedQueue = [];
    };

    const appUrl = (path) => {
        if (window.parker && typeof window.parker.url === 'function') {
            return window.parker.url(path);
        }
        return path;
    };

    const appRelativePath = (path) => {
        const base = window.parker?.config?.baseUrl || '';
        if (base && path.startsWith(`${base}/`)) {
            return path.slice(base.length) || '/';
        }
        return path;
    };

    const getJwtPayload = (token) => {
        if (!token || token.split('.').length < 2) return null;

        try {
            const payload = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
            const paddedPayload = payload.padEnd(payload.length + ((4 - payload.length % 4) % 4), '=');
            return JSON.parse(atob(paddedPayload));
        } catch (error) {
            return null;
        }
    };

    const getTokenSecondsRemaining = (token) => {
        const payload = getJwtPayload(token);
        if (!payload || !payload.exp) return 0;
        return payload.exp - Math.floor(Date.now() / 1000);
    };

    const nowSeconds = () => Math.floor(Date.now() / 1000);

    const getLastActivityAt = () => {
        const stored = parseInt(storage.getString(LAST_ACTIVITY_KEY), 10);
        return Number.isFinite(stored) && stored > 0 ? stored : nowSeconds();
    };

    const setLastActivityAt = (timestamp = nowSeconds()) => {
        storage.setString(LAST_ACTIVITY_KEY, String(timestamp));
    };

    const isIdleExpired = () => {
        const refreshToken = storage.getString('refresh_token');
        return !!refreshToken && (nowSeconds() - getLastActivityAt()) > IDLE_TIMEOUT_SECONDS;
    };

    const setAccessCookie = (token, lifetimeInSeconds) => {
        document.cookie = `access_token=${token}; path=/; max-age=${lifetimeInSeconds}; SameSite=Lax`;
    };

    const configuredTimeout = (key, fallback) => {
        const value = Number(window.parker?.auth?.[key]);
        return Number.isFinite(value) && value > 0 ? value : fallback;
    };

    const withTimeout = (promise, timeoutMs, message) => {
        let timeoutId = null;

        const timeoutPromise = new Promise((_, reject) => {
            timeoutId = window.setTimeout(() => {
                reject(new Error(message));
            }, timeoutMs);
        });

        return Promise.race([promise, timeoutPromise]).finally(() => {
            if (timeoutId) {
                window.clearTimeout(timeoutId);
            }
        });
    };

    const refreshFetch = async (refreshToken) => {
        const timeoutMs = configuredTimeout('refreshRequestTimeoutMs', REFRESH_REQUEST_TIMEOUT_MS);
        const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
        const timeoutId = controller
            ? window.setTimeout(() => controller.abort(), timeoutMs)
            : null;

        try {
            return await originalFetch(appUrl('/api/auth/refresh'), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ refresh_token: refreshToken }),
                ...(controller ? { signal: controller.signal } : {})
            });
        } finally {
            if (timeoutId) {
                window.clearTimeout(timeoutId);
            }
        }
    };

    const clearSession = () => {
        storage.remove('token');
        storage.remove('refresh_token');
        storage.remove(LAST_ACTIVITY_KEY);
        document.cookie = 'access_token=; path=/; max-age=0; SameSite=Lax';
    };

    const markActivity = () => {
        if (!storage.getString('refresh_token') || isIdleExpired()) return;
        const now = nowSeconds();
        if ((now - getLastActivityAt()) < 15) return;
        setLastActivityAt(now);
    };

    const scheduleRefresh = () => {
        if (refreshTimer) {
            clearTimeout(refreshTimer);
            refreshTimer = null;
        }

        const token = storage.getString('token');
        const refreshToken = storage.getString('refresh_token');
        if (!token || !refreshToken) return;

        if (isIdleExpired()) {
            clearSession();
            return;
        }

        const secondsRemaining = getTokenSecondsRemaining(token);
        const refreshInMs = Math.max((secondsRemaining - REFRESH_SKEW_SECONDS) * 1000, 10 * 1000);
        refreshTimer = window.setTimeout(() => {
            refreshSession({ force: true }).catch(() => {});
        }, refreshInMs);
    };

    const refreshSession = async ({ force = false } = {}) => {
        if (isIdleExpired()) {
            clearSession();
            throw new Error('Session idle timeout');
        }

        const token = storage.getString('token');
        const secondsRemaining = getTokenSecondsRemaining(token);

        if (!force && token && secondsRemaining > REFRESH_SKEW_SECONDS) {
            scheduleRefresh();
            return token;
        }

        const refreshToken = storage.getString('refresh_token');
        if (!refreshToken) {
            return null;
        }

        if (refreshPromise) {
            return refreshPromise;
        }

        refreshPromise = (async () => {
            const refreshRes = await refreshFetch(refreshToken);

            if (!refreshRes.ok) {
                clearSession();
                throw new Error('Refresh failed');
            }

            const data = await refreshRes.json();
            storage.setString('token', data.access_token);
            storage.setString('refresh_token', data.refresh_token);
            setAccessCookie(data.access_token, data.lifetime_in_seconds);
            scheduleRefresh();

            return data.access_token;
        })().finally(() => {
            refreshPromise = null;
        });

        return refreshPromise;
    };

    const shouldPrepareNavigation = (anchor) => {
        if (!anchor || !anchor.href || anchor.target || anchor.hasAttribute('download')) {
            return false;
        }

        const url = new URL(anchor.href, window.location.href);
        if (url.origin !== window.location.origin) return false;
        if (url.pathname.includes('/login')) return false;
        if (url.pathname.startsWith(appUrl('/api/'))) return false;
        return true;
    };

    // Comic card clicks that select the comic instead of opening it (see comic_card.html).
    const isSelectionClick = (target) => {
        if (!target.closest('[data-selection-card]')) return false;
        return Boolean(target.closest('[data-selection-toggle]')) || Boolean(window.Alpine?.store('batch')?.active);
    };

    const prepareNavigation = async (event) => {
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
            return;
        }

        const anchor = event.target instanceof Element ? event.target.closest('a') : null;
        if (!shouldPrepareNavigation(anchor)) return;
        if (isSelectionClick(event.target)) return;

        const token = storage.getString('token');
        const refreshToken = storage.getString('refresh_token');
        if (!refreshToken || getTokenSecondsRemaining(token) > REFRESH_SKEW_SECONDS) {
            return;
        }

        event.preventDefault();

        try {
            await withTimeout(
                refreshSession({ force: true }),
                configuredTimeout('navigationRefreshTimeoutMs', NAVIGATION_REFRESH_TIMEOUT_MS),
                'Navigation refresh timed out'
            );
        } catch (error) {
            // Preserve the click even if proactive refresh is slow or fails.
            // The target page will redirect to login if the cookie is no longer valid.
        }
        window.location.href = anchor.href;
    };

    const redirectForRequiredPasswordChange = async (response) => {
        if (!response || response.status !== 403 || window.location.pathname.includes('/user/change-password')) {
            return false;
        }

        try {
            const payload = await response.clone().json();
            if (payload?.detail !== 'Password change required') {
                return false;
            }
        } catch (error) {
            return false;
        }

        const currentPath = `${appRelativePath(window.location.pathname)}${window.location.search}`;
        const nextParam = currentPath && currentPath !== '/login'
            ? `?next=${encodeURIComponent(currentPath)}`
            : '';
        window.location.href = appUrl(`/user/change-password${nextParam}`);
        return true;
    };

    window.parker = {
        ...(window.parker || {}),
        auth: {
            refreshSession,
            scheduleRefresh,
            clearSession,
            setAccessCookie,
            markActivity,
            isIdleExpired,
            username: () => getJwtPayload(storage.getString('token'))?.sub || '',
            idleTimeoutSeconds: IDLE_TIMEOUT_SECONDS,
            refreshRequestTimeoutMs: REFRESH_REQUEST_TIMEOUT_MS,
            navigationRefreshTimeoutMs: NAVIGATION_REFRESH_TIMEOUT_MS
        }
    };

    window.fetch = async function(url, options = {}) {

        options.headers = options.headers || {};

        // Helper to inject token
        const injectToken = (token) => {
            if (options.headers instanceof Headers) {
                options.headers.set('Authorization', `Bearer ${token}`);
            } else {
                options.headers['Authorization'] = `Bearer ${token}`;
            }
        };

        // Initial Token Attempt
        const token = storage.getString('token');
        if (token) { injectToken(token); }

        try {
            const response = await originalFetch(url, options);

            if (await redirectForRequiredPasswordChange(response)) {
                return response;
            }

            // Handle Unauthorized (401)
            if (response.status === 401) {

                // If we are already refreshing, queue this request
                if (isRefreshing) {
                    return new Promise((resolve, reject) => {
                        failedQueue.push({ resolve, reject });
                    }).then(newToken => {
                        injectToken(newToken);
                        return originalFetch(url, options);
                    }).catch(err => {
                        return response; // Return original 401 if refresh fails
                    });
                }

                // Start Refresh Logic
                const refreshToken = storage.getString('refresh_token');

                // If no refresh token, or if we are calling the login/refresh endpoints themselves, abort
                const requestUrl = typeof url === 'string' ? url : (url && url.url) || String(url);
                if (!refreshToken || requestUrl.includes('/token') || requestUrl.includes('/refresh')) {

                    // Actual logout logic
                    console.warn('Session expired. Redirecting to login.');
                    clearSession();

                    // Avoid infinite reload loops if already on login
                    if (!window.location.pathname.includes('/login')) {
                        window.location.href = appUrl('/login');
                    }
                    return response;
                }

                isRefreshing = true;

                try {
                    const newToken = await refreshSession({ force: true });
                    processQueue(null, newToken);
                    injectToken(newToken);
                    return originalFetch(url, options);
                } catch (refreshErr) {
                    // Refresh failed completely - Force Logout
                    processQueue(refreshErr, null);
                    clearSession();
                    window.location.href = appUrl('/login');

                    return response;
                } finally {
                    isRefreshing = false;
                }
            }

            return response;
        } catch (error) {
            console.error('Network Error:', error);
            throw error;
        }
    };

    document.addEventListener('click', prepareNavigation, true);
    document.addEventListener('click', markActivity, true);
    document.addEventListener('keydown', markActivity, true);
    document.addEventListener('touchstart', markActivity, true);
    document.addEventListener('scroll', markActivity, true);
    window.addEventListener('focus', () => refreshSession().catch(() => {}));
    window.addEventListener('pageshow', () => refreshSession().catch(() => {}));
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') {
            refreshSession().catch(() => {});
        }
    });
    if (storage.getString('refresh_token') && !storage.getString(LAST_ACTIVITY_KEY)) {
        setLastActivityAt();
    }
    scheduleRefresh();
})();

document.addEventListener('alpine:init', () => {

    Alpine.data('smartRail', (list) => ({
        items: [],
        loading: true,
        listId: list.id,
        title: list.name,
        icon: list.icon || '',
        usesDefaultIcon: !list.icon || list.icon === '\u26A1',

        async init() {
            // Intersection Observer (Optional Performance Boost):
            // Only fetch when the user actually scrolls down to this rail.
            // For now, we'll just fetch immediately on load.
            this.fetchItems();
        },

        async fetchItems() {
            try {
                // Call the "Auto-Fire" endpoint we made earlier
                const res = await fetch(window.parker.url(`/api/smart-lists/${this.listId}/items?limit=15`));
                if (res.ok) {
                    const data = await res.json();
                    this.items = data.items;
                }
            } catch (e) {
                console.error(`Failed to load smart list ${this.listId}`, e);
            } finally {
                this.loading = false;
            }
        }
    }));


    // Omnibox: the search panel opened from the navbar or with Ctrl+K
    Alpine.data('omnibox', () => ({
        filters: [
            { key: 'all', label: 'All', groups: [] },
            { key: 'series', label: 'Series', groups: ['series'] },
            { key: 'issues', label: 'Issues', groups: ['issues'] },
            { key: 'people', label: 'People', groups: ['people'] },
            { key: 'characters', label: 'Characters', groups: ['characters'] },
            { key: 'teams', label: 'Teams', groups: ['teams'] },
            { key: 'locations', label: 'Locations', groups: ['locations'] },
            { key: 'lists', label: 'Lists', groups: ['collections', 'reading_lists', 'pull_lists'] },
        ],
        // Result groups in the order they are listed. `kind` labels a single item under Recently opened.
        groups: [
            { key: 'series', label: 'Series', kind: 'Series' },
            { key: 'issues', label: 'Issues', kind: 'Issue' },
            { key: 'collections', label: 'Collections', kind: 'Collection' },
            { key: 'reading_lists', label: 'Reading Lists', kind: 'Reading List' },
            { key: 'pull_lists', label: 'Stacks', kind: 'Stack' },
            { key: 'people', label: 'People', kind: 'Creator' },
            { key: 'characters', label: 'Characters', kind: 'Character' },
            { key: 'teams', label: 'Teams', kind: 'Team' },
            { key: 'locations', label: 'Locations', kind: 'Location' },
        ],
        query: '',
        filter: 'all',
        results: {},
        resultsFor: null, // The search the current results answer
        requestId: 0,
        loading: false,
        failed: false,
        activeIndex: 0,
        recent: { items: [], searches: [] },

        open() {
            if (!this.$root.open) {
                this.recent = window.parker.storage.get(this.recentKey, { items: [], searches: [] });
                this.$root.showModal();
            }
            // Focused here rather than in $nextTick, which is too late for iOS to show its keyboard.
            this.$refs.input.focus();
            this.$refs.input.select();
        },

        close() {
            this.$root.close();
        },

        get isSearching() {
            return this.query.trim().length > 1;
        },

        get searchKey() {
            return `${this.filter}|${this.query.trim()}`;
        },

        get hasRecent() {
            return this.recent.items.length > 0 || this.recent.searches.length > 0;
        },

        get noResults() {
            return this.isSearching && !this.loading && !this.failed
                && this.resultsFor === this.searchKey && this.rows.length === 0;
        },

        // The listed groups, each with its rows. Rows are numbered across groups for the arrow keys.
        get sections() {
            const sections = this.isSearching ? this.resultSections() : this.recentSections();
            let index = 0;
            sections.forEach(section => section.rows.forEach(row => { row.index = index++; }));
            return sections;
        },

        get rows() {
            return this.sections.flatMap(section => section.rows);
        },

        resultSections() {
            return this.groups
                .filter(group => this.results[group.key]?.length > 0)
                .map(group => {
                    const rows = this.results[group.key].map(item => this.toRow(group.key, item));
                    if (group.key === 'series') {
                        rows.push({ group: 'all_series', id: 0, name: 'See all matching series' });
                    }
                    return { key: group.key, label: group.label, rows };
                });
        },

        recentSections() {
            const kinds = Object.fromEntries(this.groups.map(group => [group.key, group.kind]));
            const items = this.recent.items.map(item => ({
                ...item,
                detail: [kinds[item.group], item.detail].filter(Boolean).join(' · '),
            }));
            const searches = this.recent.searches.map((name, id) => ({ group: 'recent_search', id, name }));
            return [
                { key: 'recent-items', label: 'Recently opened', rows: items },
                { key: 'recent-searches', label: 'Recent searches', rows: searches },
            ].filter(section => section.rows.length > 0);
        },

        toRow(group, item) {
            const row = { group, id: item.id, name: item.name, detail: '', thumbnail_path: item.thumbnail_path || null };
            if (group === 'series') {
                const issues = item.issue_count === 1 ? '1 issue' : `${item.issue_count} issues`;
                row.detail = [item.year, issues].filter(Boolean).join(' · ');
            } else if (group === 'issues') {
                row.name = item.number ? `${item.series_name} #${item.number}` : item.series_name;
                row.detail = [item.name, item.year].filter(Boolean).join(' · ');
            }
            return row;
        },

        rowHref(row) {
            const route = window.parker.route;
            switch (row.group) {
                case 'series': return route('pages.series_detail', { series_id: row.id });
                case 'all_series': return this.allSeriesHref;
                case 'issues': return route('pages.comic_detail', { comic_id: row.id });
                case 'collections': return route('pages.collection_detail', { collection_id: row.id });
                case 'reading_lists': return route('pages.reading_list_detail', { reading_list_id: row.id });
                case 'pull_lists': return route('pages.stack_detail', { list_id: row.id });
                case 'people': return route('pages.person_detail', { person_id: row.id });
                case 'characters': return route('pages.timelines', { type: 'character', name: row.name });
                case 'teams': return route('pages.timelines', { type: 'team', name: row.name });
                case 'locations': return route('pages.search', { field: 'location', value: row.name, operator: 'contains' });
                default: return '#';
            }
        },

        rowIcon(row) {
            return document.querySelector(`template[data-omnibox-icon="${row.group}"]`)?.innerHTML || '';
        },

        // One "series contains" rule per typed word, so Advanced Search matches
        // words in any order and ignores punctuation, like the Omnibox does.
        get seriesWordFilters() {
            const words = this.query.match(/[\p{L}\p{N}]+/gu) || [];
            return JSON.stringify(words.map(word => ({ field: 'series', operator: 'contains', value: [word] })));
        },

        get advancedSearchHref() {
            return window.parker.route('pages.search', this.isSearching ? { filters: this.seriesWordFilters } : {});
        },

        get allSeriesHref() {
            return window.parker.route('pages.search', {
                result_mode: 'series',
                sort_by: 'series',
                sort_order: 'asc',
                filters: this.seriesWordFilters,
            });
        },

        setFilter(key) {
            this.filter = key;
            this.$refs.input.focus();
            this.fetchResults();
        },

        setQuery(query) {
            this.query = query;
            this.$refs.input.focus();
            this.fetchResults();
        },

        async fetchResults() {
            const requestId = ++this.requestId;
            const searchKey = this.searchKey;
            this.failed = false;

            if (!this.isSearching) {
                this.results = {};
                this.resultsFor = null;
                this.loading = false;
                this.activeIndex = 0;
                return;
            }

            this.loading = true;
            try {
                const params = new URLSearchParams({ q: this.query.trim(), limit: this.filter === 'all' ? 5 : 25 });
                this.filters.find(filter => filter.key === this.filter).groups
                    .forEach(group => params.append('group', group));

                const res = await fetch(window.parker.route('search.quick_search', {}, params.toString()));
                if (!res.ok) throw new Error(`Search failed (${res.status})`);
                const results = await res.json();

                // A newer search has started since, so these results are out of date
                if (requestId !== this.requestId) return;
                this.results = results;
                this.resultsFor = searchKey;
                this.activeIndex = 0;
                this.$refs.list.scrollTop = 0;
            } catch (e) {
                if (requestId !== this.requestId) return;
                console.error(e);
                this.results = {};
                this.failed = true;
            } finally {
                if (requestId === this.requestId) this.loading = false;
            }
        },

        move(step) {
            const count = this.rows.length;
            if (count === 0) return;
            this.activeIndex = (this.activeIndex + step + count) % count;
            this.$nextTick(() => this.activeRow()?.scrollIntoView({ block: 'nearest' }));
        },

        activeRow() {
            return document.getElementById(`omnibox-row-${this.activeIndex}`);
        },

        openActive() {
            // Don't open a result for what was typed a moment ago
            if (this.isSearching && this.resultsFor !== this.searchKey) {
                this.fetchResults();
                return;
            }
            this.activeRow()?.click();
        },

        choose(row, event) {
            if (row.group === 'recent_search') {
                event.preventDefault();
                this.setQuery(row.name);
                return;
            }
            this.remember(row);
        },

        // Recents stay in this browser, under the username so people sharing it don't see each other's.
        get recentKey() {
            return `omnibox.recent.${window.parker.auth.username()}`;
        },

        remember(row = null) {
            if (!this.isSearching) return;

            const query = this.query.trim();
            const searches = [
                query,
                ...this.recent.searches.filter(item => item.toLowerCase() !== query.toLowerCase()),
            ].slice(0, 5);

            let items = this.recent.items;
            if (row && row.group !== 'all_series') {
                const { group, id, name, detail, thumbnail_path } = row;
                items = [
                    { group, id, name, detail, thumbnail_path },
                    ...items.filter(item => item.group !== group || item.id !== id),
                ].slice(0, 6);
            }

            this.recent = { items, searches };
            window.parker.storage.set(this.recentKey, this.recent);
        },

        clearRecent() {
            this.recent = { items: [], searches: [] };
            window.parker.storage.remove(this.recentKey);
            this.$refs.input.focus();
        }
    }));

    Alpine.data('versionCheck', () => ({
        loading: false,
        checked: false,
        result: null,

        async load() {
            if (this.loading || this.checked) return;

            this.loading = true;
            try {
                const res = await fetch(window.parker.route('stats.version_check'));
                if (!res.ok) {
                    throw new Error('Version check failed');
                }
                this.result = await res.json();
            } catch (error) {
                this.result = {
                    status: 'unavailable',
                    update_available: false,
                    error: 'Unable to check latest tag'
                };
            } finally {
                this.loading = false;
                this.checked = true;
            }
        },

        get updateAvailable() {
            return this.result?.update_available === true;
        },

        get unavailable() {
            return this.checked && this.result?.status === 'unavailable';
        },

        get latestTag() {
            return this.result?.latest_tag || '';
        },

        get latestUrl() {
            return this.result?.latest_url || 'https://github.com/parker-server/parker/tags';
        }
    }));

    Alpine.store('batch', {

        items: new Set(), // Stores "comic:1", "series:2", etc.
        readCount: 0, // Tracks how many selected items are already read
        anchorId: null, // Last comic card clicked, where a shift-click range starts

        // Helpers
        get count() { return this.items.size; },
        get active() { return this.items.size > 0; },

        // Smart Getter: Are ALL selected items currently read?
        get allRead() { return this.count > 0 && this.readCount === this.count; },

        // Helper: Check if specific item is selected
        has(id, type = 'comic') {
            return this.items.has(`${type}:${id}`);
        },

        add(id, type = 'comic', isRead = false) {
            const key = `${type}:${id}`;
            if (this.items.has(key)) return;
            this.items.add(key);
            if (isRead) this.readCount++;
        },

        remove(id, type = 'comic', isRead = false) {
            const key = `${type}:${id}`;
            if (!this.items.has(key)) return;
            this.items.delete(key);
            if (isRead) this.readCount--;
        },

        // Helper: Toggle selection
        toggle(id, type = 'comic', isRead = false) {
            if (this.has(id, type)) this.remove(id, type, isRead);
            else this.add(id, type, isRead);
        },

        // Selects or deselects a comic card. With extendRange (shift-click), every card between the
        // last card clicked and this one, in the same grid or rail, takes this card's new state.
        selectCard(cardEl, id, isRead = false, extendRange = false) {
            const group = cardEl.closest('[data-selection-group]');
            const cards = group ? Array.from(group.querySelectorAll('[data-selection-card]')) : [];
            const from = cards.findIndex(card => Number(card.dataset.comicId) === this.anchorId);
            const to = cards.indexOf(cardEl);

            if (extendRange && from !== -1 && to !== -1) {
                const select = !this.has(id);
                cards.slice(Math.min(from, to), Math.max(from, to) + 1).forEach(card => {
                    const cardId = Number(card.dataset.comicId);
                    const cardRead = card.dataset.read === 'true';
                    if (select) this.add(cardId, 'comic', cardRead);
                    else this.remove(cardId, 'comic', cardRead);
                });
            } else {
                this.toggle(id, 'comic', isRead);
            }
            this.anchorId = id;
        },

        // Helper: Sorts selection into API-ready arrays
        get payload() {

            const result = { comic_ids: [], series_ids: [], volume_ids: [] };

            this.items.forEach(key => {
                const [type, id] = key.split(':');
                const numericId = parseInt(id);

                if (type === 'comic') result.comic_ids.push(numericId);
                else if (type === 'series') result.series_ids.push(numericId);
                else if (type === 'volume') result.volume_ids.push(numericId);
                // Possible future type handling
            });
            return result;
        },

        clear() { this.items.clear(); this.readCount = 0; this.anchorId = null; }
    });


    // ... (ScannerStatus component should also be here ideally) ...
});


// Keyboard shortcuts
document.addEventListener('keydown', function(e) {
    // Global shortcuts (Ctrl/Cmd + key)
    if (e.ctrlKey || e.metaKey) {
        switch(e.key) {
            case 'k':
                e.preventDefault();
                window.dispatchEvent(new CustomEvent('open-omnibox'));
                break;
            case '/':
                e.preventDefault();
                window.location.href = '/search';
                break;
        }
    }
    
    // Escape key
    if (e.key === 'Escape') {
        // Close modals
        document.querySelectorAll('.modal').forEach(modal => {
            modal.classList.add('hidden');
        });
    }
});

// Image lazy loading error handler
document.addEventListener('error', function(e) {
    if (e.target.tagName === 'IMG') {
        // console.error('Image failed to load:', e.target.src);
        // Simple gray placeholder
        e.target.src = 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" width="100" height="150"%3E%3Crect width="100" height="150" fill="%23374151"/%3E%3Ctext x="50" y="75" text-anchor="middle" fill="%239ca3af" font-family="sans-serif"%3ENo Image%3C/text%3E%3C/svg%3E';
    }
}, true);


(() => {

    // Toast notifications
    const showToast = (message, type = 'info') => {

        const container = document.getElementById('toast-container');
        if (!container) return; // Guard against missing container on login page

        const toast = document.createElement('div');

        const colors = {
            info: 'bg-gray-800 text-white',
            success: 'bg-green-600 text-white-fixed',
            error: 'bg-red-600 text-white-fixed',
            warning: 'bg-yellow-600 text-white-fixed'
        };

        toast.className = `${colors[type]} px-6 py-3 rounded-lg shadow-lg transition-opacity`;
        toast.textContent = message;
        container.appendChild(toast);

        setTimeout(() => {
            toast.style.opacity = '0';
            setTimeout(() => toast.remove(), 300);
        }, 3000);
    }

    // Debounce utility
    const debounce = (func, wait) => {

        let timeout;
        return function executedFunction(...args) {
            const later = () => {
                clearTimeout(timeout);
                func(...args);
            };
            clearTimeout(timeout);
            timeout = setTimeout(later, wait);
        };
    }

    // Format file size
    const formatFileSize = (bytes) => {

        if (bytes === 0) return '0 Bytes';
        const k = 1024;
        const sizes = ['Bytes', 'KB', 'MB', 'GB'];
        const i = Math.floor(Math.log(bytes) / Math.log(k));
        return Math.round(bytes / Math.pow(k, i) * 100) / 100 + ' ' + sizes[i];
    }

    const formatBytes = (bytes, decimals = 2) => {

        if (!bytes) return '0 Bytes';
        const k = 1024;
        const dm = decimals < 0 ? 0 : decimals;
        const sizes = ['Bytes', 'KB', 'MB', 'GB', 'TB'];
        const i = Math.floor(Math.log(bytes) / Math.log(k));
        return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + ' ' + sizes[i];
    }

    const UTC_OFFSET_PATTERN = /(?:[zZ]|[+-]\d{2}:?\d{2})$/;
    const DATE_ONLY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
    const API_DATETIME_PATTERN = /^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;

    const parseUtcDate = (value) => {

        if (!value) return null;
        if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;

        if (typeof value === 'number') {
            const date = new Date(value);
            return Number.isNaN(date.getTime()) ? null : date;
        }

        if (typeof value !== 'string') {
            const date = new Date(value);
            return Number.isNaN(date.getTime()) ? null : date;
        }

        const trimmed = value.trim();
        if (!trimmed) return null;

        let normalized = trimmed;
        if (DATE_ONLY_PATTERN.test(trimmed)) {
            normalized = `${trimmed}T00:00:00Z`;
        } else if (API_DATETIME_PATTERN.test(trimmed) && !UTC_OFFSET_PATTERN.test(trimmed)) {
            normalized = `${trimmed.replace(' ', 'T')}Z`;
        }

        const date = new Date(normalized);
        return Number.isNaN(date.getTime()) ? null : date;
    };

    const formatLocalDateTime = (dateString, options = {}) => {

        const date = parseUtcDate(dateString);
        return date ? date.toLocaleString(undefined, options) : '';
    };

    const formatLocalDate = (dateString, options = {}) => {

        const date = parseUtcDate(dateString);
        return date ? date.toLocaleDateString(undefined, options) : '';
    };

    // Format date
    const formatDate = (dateString) => {

        const date = parseUtcDate(dateString);
        if (!date) return '';
        const now = new Date();
        const diff = now - date;
        const days = Math.floor(diff / (1000 * 60 * 60 * 24));

        if (days === 0) return 'Today';
        if (days === 1) return 'Yesterday';
        if (days < 7) return `${days} days ago`;
        if (days < 30) return `${Math.floor(days / 7)} weeks ago`;
        if (days < 365) return `${Math.floor(days / 30)} months ago`;
        return date.toLocaleDateString();
    }

    const METADATA_LOGO_FOLDERS = {
        publishers: 'publishers',
        imprints: 'imprints'
    };
    const WINDOWS_UNSAFE_FILENAME_CHARS = /[<>:"/\\|?*]+/g;
    const COMMON_SYMBOL_CHARS = /[^A-Za-z0-9._ -]+/g;
    const NON_ALPHANUMERIC_CHARS = /[^A-Za-z0-9]+/g;

    const normalizeMetadataLogoName = (value) => String(value || '').replace(/\s+/g, ' ').trim();

    const uniqueValues = (values) => {
        const seen = new Set();
        return values.filter((value) => {
            if (!value || seen.has(value)) return false;
            seen.add(value);
            return true;
        });
    };

    const metadataLogoFileCandidates = (label) => {
        const normalized = normalizeMetadataLogoName(label);
        if (!normalized) return [];

        return uniqueValues([
            normalized,
            normalizeMetadataLogoName(normalized.replace(WINDOWS_UNSAFE_FILENAME_CHARS, ' ')),
            normalizeMetadataLogoName(normalized.replace(WINDOWS_UNSAFE_FILENAME_CHARS, '')),
            normalizeMetadataLogoName(normalized.replace(COMMON_SYMBOL_CHARS, ' ')),
            normalizeMetadataLogoName(normalized.replace(COMMON_SYMBOL_CHARS, '')),
            normalized.replace(NON_ALPHANUMERIC_CHARS, '')
        ]);
    };

    const metadataLogoFolder = (kind) => METADATA_LOGO_FOLDERS[String(kind || '').toLowerCase()] || null;

    const metadataLogoCandidates = (kind, label) => {
        const folder = metadataLogoFolder(kind);
        if (!folder) return [];

        return metadataLogoFileCandidates(label).map((fileName) => (
            window.parker.url(`/static/img/${folder}/${encodeURIComponent(fileName)}.png`)
        ));
    };

    const metadataLogoUrl = (kind, label) => metadataLogoCandidates(kind, label)[0] || '';

    const metadataLogoFallback = (image, kind, label) => {
        if (!image) return;

        const candidates = metadataLogoCandidates(kind, label);
        const sourceKey = `${metadataLogoFolder(kind) || ''}:${normalizeMetadataLogoName(label)}`;
        if (image.dataset.metadataLogoSource !== sourceKey) {
            image.dataset.metadataLogoSource = sourceKey;
            image.dataset.metadataLogoIndex = '0';
        }

        const currentIndex = Number.parseInt(image.dataset.metadataLogoIndex || '0', 10);
        const nextIndex = currentIndex + 1;

        if (candidates[nextIndex]) {
            image.dataset.metadataLogoIndex = String(nextIndex);
            image.src = candidates[nextIndex];
            return;
        }

        if (image.parentElement) {
            image.parentElement.style.display = 'none';
        }
    };

    // Storage & Prefs
    const storage = window.parker.storage;

    /**
     * Generic Pagination Logic
     * @param {string} routeName - The Parker route name (e.g., 'libraries.series')
     * @param {Function} getRouteParams - Callback to get path params (e.g. () => ({ library_id: 1 }))
     * @param {object} config - Optional overrides { pageSize, mode }
     */
    const paginationMixin = (routeName, getRouteParams, config = {}) => {

        return {
            // State
            items: [],
            loading: true,
            page: 1,
            size: config.pageSize || 20,
            total: 0,
            mode: config.mode || 'infinite',

            // Actions
            async loadItems(append = false) {
                this.loading = true;
                try {
                    // 1. Resolve Params
                    const params = getRouteParams ? getRouteParams.call(this) : {};

                    // 2. Build URL
                    let qs = `page=${this.page}&size=${this.size}`;

                    // 3. Extra Query Params (Filters, Sorts)
                    if (config.getQueryParams) {
                        const extra = config.getQueryParams.call(this);
                        // Convert object to query string (e.g. {type: 'annual'} -> "&type=annual")
                        const usp = new URLSearchParams(extra);
                        qs += `&${usp.toString()}`;
                    }

                    const url = window.parker.route(routeName, params, qs);

                    // 4. Fetch
                    const res = await fetch(url);
                    const data = await res.json();

                    // 5. Update State
                    if (append) {
                        this.items = [...this.items, ...data.items];
                    } else {
                        this.items = data.items;
                        if (this.items.length > 0 && !append) {
                            // Only scroll up on full page loads, not infinite appends
                            // (Logic handled by 'append' flag usually implies infinite)
                            if(this.mode === 'classic') window.scrollTo({ top: 0, behavior: 'smooth' });
                        }
                    }
                    this.total = data.total;
                    if (config.onLoaded) {
                        config.onLoaded.call(this, data, append);
                    }

                } catch (e) {
                    console.error("Pagination Error:", e);
                    if(window.parker) window.parker.showToast("Failed to load items", "error");
                } finally {
                    this.loading = false;

                    // Re-arm Infinite Scroll
                    if (this.mode === 'infinite') {
                        this.$nextTick(() => this.setupObserver());
                    }
                }
            },

            // --- Controls ---

            changePage(newPage) {
                if (newPage < 1) return;
                const maxPage = this.maxPage ? this.maxPage() : 1;
                if (newPage > maxPage) return;

                this.page = newPage;
                this.loadItems(false); // Replace
            },

            setupObserver() {
                // Requires an element with x-ref="loadSentinel"
                if (this.$refs.loadSentinel) {
                    // Disconnect old observer if saved? (Alpine usually handles cleanup,
                    // but for strict safety we rely on the closure)
                    const observer = new IntersectionObserver((entries) => {
                        if (entries[0].isIntersecting && !this.loading) {
                            this.loadMore();
                        }
                    }, { rootMargin: '200px' });

                    observer.observe(this.$refs.loadSentinel);
                }
            },

            loadMore() {
                const maxPage = this.maxPage();
                if (this.page < maxPage) {
                    this.page++;
                    this.loadItems(true); // Append
                }
            },

            maxPage() {
                return Math.ceil(this.total / this.size) || 1;
            }
        };
    }




    const prefs = {
        getViewMode() { return storage.get('viewMode', 'grid'); },
        setViewMode(mode) { storage.set('viewMode', mode); },
        getFitMode() { return storage.get('fitMode', 'contain'); },
        setFitMode(mode) { storage.set('fitMode', mode); }
    };

    const SEARCH_HANDOFF_PREFIX = 'parker.searchHandoff.';
    const SEARCH_HANDOFF_MAX_QUERY_LENGTH = 1800;
    const SEARCH_HANDOFF_TTL_MS = 1000 * 60 * 60 * 6;

    const safeSessionStorage = {
        get(key) {
            try {
                return window.sessionStorage.getItem(key);
            } catch (e) {
                console.error('Error reading from sessionStorage:', e);
                return null;
            }
        },
        set(key, value) {
            try {
                window.sessionStorage.setItem(key, value);
                return true;
            } catch (e) {
                console.error('Error writing to sessionStorage:', e);
                return false;
            }
        },
        remove(key) {
            try {
                window.sessionStorage.removeItem(key);
            } catch (e) {
                console.error('Error removing from sessionStorage:', e);
            }
        },
        keys() {
            try {
                return Object.keys(window.sessionStorage);
            } catch (e) {
                console.error('Error listing sessionStorage keys:', e);
                return [];
            }
        }
    };

    const searchHandoff = {
        maxQueryLength: SEARCH_HANDOFF_MAX_QUERY_LENGTH,

        cleanup() {
            const now = Date.now();
            safeSessionStorage.keys()
                .filter(key => key.startsWith(SEARCH_HANDOFF_PREFIX))
                .forEach((key) => {
                    try {
                        const raw = safeSessionStorage.get(key);
                        if (!raw) {
                            safeSessionStorage.remove(key);
                            return;
                        }

                        const payload = JSON.parse(raw);
                        if (!payload.createdAt || (now - payload.createdAt) > SEARCH_HANDOFF_TTL_MS) {
                            safeSessionStorage.remove(key);
                        }
                    } catch (e) {
                        safeSessionStorage.remove(key);
                    }
                });
        },

        buildUrl(payload = {}) {
            const query = new URLSearchParams();

            if (payload.match) query.set('match', payload.match);
            if (payload.sortBy) query.set('sort_by', payload.sortBy);
            if (payload.sortOrder) query.set('sort_order', payload.sortOrder);
            if (payload.limit) query.set('limit', String(payload.limit));
            if (payload.libraryId) query.set('library_id', String(payload.libraryId));
            if (payload.resultMode === 'series') query.set('result_mode', 'series');
            if (payload.smartListId) query.set('smart_list_id', String(payload.smartListId));
            if (payload.filters && payload.filters.length > 0) {
                query.set('filters', JSON.stringify(payload.filters));
            }

            const rawQuery = query.toString();
            if (rawQuery.length <= this.maxQueryLength) {
                return window.parker.route('pages.search', {}, rawQuery);
            }

            this.cleanup();

            const key = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
            const stored = safeSessionStorage.set(
                `${SEARCH_HANDOFF_PREFIX}${key}`,
                JSON.stringify({
                    createdAt: Date.now(),
                    payload
                })
            );

            if (!stored) {
                return window.parker.route('pages.search', {}, rawQuery);
            }

            const keyQuery = new URLSearchParams({ state_key: key });
            // The search page reads this from the address, not the stored payload
            if (payload.smartListId) keyQuery.set('smart_list_id', String(payload.smartListId));
            return window.parker.route('pages.search', {}, keyQuery.toString());
        },

        load(key) {
            if (!key) return null;

            this.cleanup();

            const raw = safeSessionStorage.get(`${SEARCH_HANDOFF_PREFIX}${key}`);
            if (!raw) return null;

            try {
                const parsed = JSON.parse(raw);
                return parsed.payload || null;
            } catch (e) {
                safeSessionStorage.remove(`${SEARCH_HANDOFF_PREFIX}${key}`);
                return null;
            }
        }
    };

    const storyArcReaderUrl = (arc, contextScope, contextScopeId) => {
        if (!arc || !arc.first_issue_id) {
            return '#';
        }

        const params = new URLSearchParams({
            context_type: 'story_arc',
            story_arc: arc.name || '',
            context_scope: contextScope,
            context_scope_id: contextScopeId
        });

        return window.parker.readerRoute(arc.first_issue_id, params.toString());
    };


    // Export utilities
    window.parker = { ...(window.parker || {}),
        showToast,
        debounce,
        formatFileSize,
        formatBytes,
        parseUtcDate,
        formatLocalDateTime,
        formatLocalDate,
        formatDate,
        metadataLogoCandidates,
        metadataLogoUrl,
        metadataLogoFallback,
        paginationMixin,
        storage,
        prefs,
        searchHandoff,
        storyArcReaderUrl
    };

})();
