(function () {
    'use strict';

    var THEME_KEY = 'boardtiller-theme';
    var EXPANDED_KEY = 'boardtiller-expanded-cards';
    var TABLES_KEY = 'boardtiller-show-tables';
    var EXPANDED_LIMIT = 200;
    var CONNECTION_CHECK_SECONDS = 5;
    var REFRESH_TIMEOUT_MS = 15000;
    var darkQuery = window.matchMedia('(prefers-color-scheme: dark)');
    var loadedAt = new Date();
    var isOffline = false;
    var isDragging = false;
    var INSTALL_DISMISSED_KEY = 'boardtiller-install-dismissed';
    var installPrompt = null;
    var completedCards = {};
    var bootstrap = window.bootstrap || window.tabler;

    function text(name) {
        return document.getElementById('texts').dataset[name];
    }

    // Messages

    function hideToast(toast) {
        toast.remove();
    }

    function setupToasts() {
        document.querySelectorAll('.toast[data-autohide]').forEach(function (toast) {
            if (!toast.hideTimer) {
                toast.hideTimer = window.setTimeout(hideToast, parseInt(toast.dataset.autohide, 10), toast);
            }
        });
    }

    function showToast(message, isError, button) {
        var toast = document.createElement('div');
        toast.className = 'toast show';
        toast.setAttribute('role', isError ? 'alert' : 'status');
        if (!button) {
            toast.dataset.autohide = isError ? '10000' : '5000';
        }
        var body = document.createElement('div');
        body.className = 'toast-body d-flex align-items-center gap-2';
        var icon = document.createElement('i');
        icon.className = 'ti fs-2 ' + (isError ? 'ti-alert-circle text-danger' : 'ti-info-circle text-primary');
        icon.setAttribute('aria-hidden', 'true');
        var content = document.createElement('span');
        content.className = 'me-auto';
        content.textContent = message;
        var close = document.createElement('button');
        close.type = 'button';
        close.className = 'btn-close';
        close.setAttribute('data-toast-close', '');
        close.setAttribute('aria-label', text('close'));
        body.append(icon, content);
        if (button) {
            body.append(button);
        }
        body.append(close);
        toast.append(body);
        document.getElementById('toasts').append(toast);
        setupToasts();
    }

    // Theme

    function getThemeChoice() {
        var saved = document.documentElement.dataset.themeChoiceSaved;
        if (saved) {
            return saved;
        }
        try {
            return localStorage.getItem(THEME_KEY) || 'auto';
        } catch (error) {
            return 'auto';
        }
    }

    function applyTheme() {
        var choice = getThemeChoice();
        var theme = choice === 'auto' ? (darkQuery.matches ? 'dark' : 'light') : choice;
        document.documentElement.setAttribute('data-bs-theme', theme);
        var select = document.getElementById('theme-select');
        if (select) {
            select.value = choice;
        }
        document.querySelectorAll('[data-theme-option]').forEach(function (option) {
            option.setAttribute('aria-pressed', String(option.dataset.themeOption === choice));
        });
    }

    function saveTheme(choice) {
        try {
            if (choice === 'auto') {
                localStorage.removeItem(THEME_KEY);
            } else {
                localStorage.setItem(THEME_KEY, choice);
            }
        } catch (error) {
            // Storage blocked: the browser setting applies.
        }
        applyTheme();
    }

    // Connection

    function setOffline() {
        if (isOffline) {
            return;
        }
        isOffline = true;
        var block = document.querySelector('[data-refresh-since]');
        var date = block ? new Date(block.dataset.refreshSince) : loadedAt;
        document.getElementById('offline-time').textContent = date.toLocaleTimeString(
            document.documentElement.lang, {hour: '2-digit', minute: '2-digit'});
        document.getElementById('offline-notice').hidden = false;
        window.setTimeout(checkConnection, CONNECTION_CHECK_SECONDS * 1000);
    }

    function setOnline() {
        if (!isOffline) {
            return;
        }
        isOffline = false;
        document.getElementById('offline-notice').hidden = true;
        refreshAll();
    }

    function ping() {
        return fetch('/ping/', {cache: 'no-store', signal: AbortSignal.timeout(5000)}).then(function (response) {
            // A proxy that answers for a stopped server also means there is no connection.
            if (response.status !== 204) {
                throw new Error('Server not reachable');
            }
        });
    }

    function checkConnection() {
        ping().then(setOnline, function () {
            if (isOffline) {
                window.setTimeout(checkConnection, CONNECTION_CHECK_SECONDS * 1000);
            } else {
                setOffline();
            }
        });
    }

    // Automatic refresh. The view decides which pages have it, and at which pace.

    function isEdited(field) {
        if (field.type === 'checkbox' || field.type === 'radio') {
            return field.checked !== field.defaultChecked;
        }
        if (field.tagName === 'SELECT' || field.tagName === 'BUTTON') {
            return false;
        }
        return field.type !== 'hidden' && field.value !== field.defaultValue;
    }

    function mayRefresh(block) {
        var active = document.activeElement;
        var upload = document.querySelector('[data-upload-url]');
        if (upload && upload.isUploading && block.contains(upload)) {
            return false;
        }
        return document.visibilityState === 'visible' && !isOffline && !isDragging && !viewer && !block.isRefreshing
            && !(person && block.contains(person.button))
            && !block.querySelector('.dropdown-menu.show, .htmx-request')
            && !(active && block.contains(active) && active.matches('input, textarea, select'))
            && !Array.from(block.querySelectorAll('input, textarea, select')).some(isEdited);
    }

    function stopRefresh(block, message) {
        block.removeAttribute('data-refresh-every');
        showToast(message, true);
    }

    // Activity panel of a board. The state is on the body, so refreshing the board does not close the panel.

    function syncActivityPanel() {
        var button = document.getElementById('activity-button');
        if (button) {
            button.setAttribute('aria-expanded', document.body.classList.contains('activity-open') ? 'true' : 'false');
        } else {
            document.body.classList.remove('activity-open');
        }
    }

    function toggleActivityPanel(isOpen) {
        document.body.classList.toggle('activity-open', isOpen);
        syncActivityPanel();
        document.getElementById(isOpen ? 'activity-close' : 'activity-button').focus();
    }

    // Filters of a board. As with the panel, the state is on the body, and an active filter keeps them open.

    function syncFilters() {
        var button = document.getElementById('filter-button');
        if (button) {
            button.setAttribute('aria-expanded', document.getElementById('board-filters').offsetHeight ? 'true' : 'false');
        } else {
            document.body.classList.remove('filters-open');
        }
    }

    function toggleFilters() {
        document.body.classList.toggle('filters-open');
        syncFilters();
        var search = document.querySelector('#board-filters input');
        if (search.offsetHeight) {
            search.focus();
        }
    }

    // After a search, the first column with results is displayed. On phones, it may be outside the screen.

    var shownResults = '';

    function showColumn(id) {
        var column = document.getElementById(id);
        if (column) {
            column.scrollIntoView({block: 'nearest', inline: 'center', behavior: 'smooth'});
        }
    }

    function syncFilterResults() {
        var results = document.querySelector('[data-filter-results]');
        var key = results ? results.dataset.filterResults : '';
        if (key !== shownResults) {
            shownResults = key;
            var first = results && results.querySelector('[data-show-column]');
            if (first) {
                showColumn(first.dataset.showColumn);
            }
        }
    }

    // Texts edited in place.

    function setEditing(container, isEditing) {
        var field = container.querySelector('.inline-edit-form input[type="text"], .inline-edit-form textarea');
        container.classList.toggle('is-editing', isEditing);
        if (isEditing) {
            field.focus();
            if (field.tagName === 'INPUT') {
                field.select();
            }
        } else {
            field.value = field.defaultValue;
            var preview = container.querySelector('[data-preview][aria-pressed="true"]');
            if (preview) {
                togglePreview(preview);
            }
            container.querySelector('[data-edit]').focus();
        }
    }

    // Short forms that add several items in a row. Each text waits for its turn, and the field is free for the next one.

    var additions = [];
    var addition = null;

    function addItem(form) {
        var field = form.querySelector('input[type="text"]');
        if (field.value.trim()) {
            additions.push({form: form.id, url: form.getAttribute('action'), name: field.name, value: field.value});
        }
        field.value = '';
        sendAddition();
    }

    function sendAddition() {
        if (addition || !additions.length) {
            return;
        }
        addition = additions.shift();
        var form = document.getElementById(addition.form);
        var values = {};
        values[addition.name] = addition.value;
        // The form itself would be refused, because its field is already empty. It is gone when the dialog was closed,
        // but the item is still saved.
        window.htmx.ajax('POST', addition.url, form ? {source: form.parentElement, values: values}
            : {target: document.body, swap: 'none', values: values}).then(finishAddition, finishAddition);
    }

    function finishAddition() {
        var failed = addition.isSaved ? [] : [addition].concat(additions.splice(0));
        addition = null;
        if (failed.length) {
            var form = document.getElementById(failed[0].form);
            var field = form && form.querySelector('input[type="text"]');
            if (field && !field.value && failed.length === 1) {
                field.value = failed[0].value;
            } else {
                showToast(text('notAdded') + ' ' + failed.map(function (item) {
                    return item.value;
                }).join(', '), true);
            }
        }
        sendAddition();
    }

    // What the person is typing is kept when the response to another action replaces the page or the dialog.
    // Fields with data-draft are also kept while the dialog is closed and when the page changes, until they are sent.
    // They stay only in this tab, and signing out removes them.

    var TYPED = 'input[type="text"], input[type="number"], input[type="date"], input[type="url"], [data-live-filter], textarea';
    var DRAFTS_KEY = 'drafts';
    var drafts = readDrafts();
    var typed = [];

    function readDrafts() {
        try {
            return JSON.parse(sessionStorage.getItem(DRAFTS_KEY)) || {};
        } catch (error) {
            return {};
        }
    }

    function saveDraft(field, value) {
        if (value) {
            drafts[getFieldKey(field)] = value;
        } else {
            delete drafts[getFieldKey(field)];
        }
        try {
            sessionStorage.setItem(DRAFTS_KEY, JSON.stringify(drafts));
        } catch (error) {
            // Without storage, the drafts last until the page changes.
        }
    }

    function getFieldKey(field) {
        return field.form && field.name ? field.form.getAttribute('action') + ' ' + field.name : '';
    }

    function wasSent(field, event) {
        return event.detail.requestConfig.elt === field.form && field.form.sentValues && !event.detail.isError
            && field.form.sentValues[field.name] === field.value;
    }

    // The focus stays in a filter that is applied while the person types, even after its text was sent.
    function keepTyped(event) {
        typed = Array.from(event.detail.target.querySelectorAll(TYPED)).filter(function (field) {
            var isActive = field === document.activeElement;
            return getFieldKey(field) && (isActive || isEdited(field))
                && (!wasSent(field, event) || (isActive && field.matches('[data-live-filter]')));
        }).map(function (field) {
            var editor = field.closest('[data-inline-edit]');
            var hasSelection = field.type === 'text' || field.tagName === 'TEXTAREA';
            return {
                key: getFieldKey(field), value: field.value, isEdited: isEdited(field),
                request: field.name === 'answer' ? getRequest(field.form) : null,
                isActive: field === document.activeElement, isEditing: editor && editor.classList.contains('is-editing'),
                start: hasSelection ? field.selectionStart : null, end: hasSelection ? field.selectionEnd : null,
            };
        });
        event.detail.target.querySelectorAll('[data-draft]').forEach(function (field) {
            if (wasSent(field, event)) {
                saveDraft(field, '');
            }
        });
    }

    function getRequest(form) {
        return {question: form.elements.question.value, key: form.elements.decision_key.value};
    }

    function restoreTyped() {
        var fields = {};
        document.querySelectorAll(TYPED).forEach(function (field) {
            fields[getFieldKey(field)] = field;
        });
        typed.forEach(function (item) {
            var field = fields[item.key];
            if (!field) {
                return;
            }
            if (item.isEdited) {
                field.value = item.value;
                if (item.request) {
                    // The answer belongs to the request that was being read, even if a refresh displays a new one.
                    field.form.elements.question.value = item.request.question;
                    field.form.elements.decision_key.value = item.request.key;
                }
                if (field.matches('[data-live-filter]')) {
                    scheduleFilter(field);
                }
            }
            if (item.isEditing) {
                field.closest('[data-inline-edit]').classList.add('is-editing');
            }
            if (item.isActive) {
                field.focus({preventScroll: true});
                if (item.start !== null) {
                    field.setSelectionRange(item.start, item.end);
                }
            }
        });
        typed = [];
        restoreDrafts();
    }

    // Filters of tables are applied after a short pause. Until then, the former rows and sums are dimmed.

    var FILTER_PAUSE = 400;
    var filterTimer = null;

    function applyFilter() {
        clearTimeout(filterTimer);
        filterTimer = null;
        var field = document.querySelector('[data-live-filter]');
        if (field && isEdited(field)) {
            field.form.requestSubmit();
        }
    }

    function scheduleFilter(field) {
        clearTimeout(filterTimer);
        filterTimer = setTimeout(applyFilter, FILTER_PAUSE);
        field.closest('.data-table').classList.toggle('is-pending', isEdited(field));
    }

    function restoreDrafts() {
        if (!document.querySelector('[data-sign-out]')) {
            drafts = {};
            sessionStorage.removeItem(DRAFTS_KEY);
            return;
        }
        document.querySelectorAll('[data-draft]').forEach(function (field) {
            if (!field.value && drafts[getFieldKey(field)]) {
                field.value = drafts[getFieldKey(field)];
            }
        });
    }

    function hasUnsaved(container) {
        return Array.from(container.querySelectorAll('form[method="post"]')).some(function (form) {
            var editor = form.matches('.inline-edit-form') && form.closest('[data-inline-edit]');
            if (form.matches('[data-quick-add]') || (editor && !editor.classList.contains('is-editing'))) {
                return false;
            }
            return Array.from(form.elements).some(function (field) {
                return field.name && !field.matches('[data-draft]') && (isEdited(field) || field.matches('.is-invalid'));
            });
        });
    }

    function askToDiscard(dialog) {
        var notice = document.getElementById('unsaved-notice');
        if (!notice) {
            notice = document.createElement('div');
            notice.id = 'unsaved-notice';
            notice.className = 'unsaved-notice';
            notice.setAttribute('role', 'alertdialog');
            notice.setAttribute('aria-label', text('unsaved'));
            var question = document.createElement('strong');
            question.textContent = text('unsaved');
            var keep = document.createElement('button');
            keep.type = 'button';
            keep.className = 'btn btn-primary';
            keep.textContent = text('keepEditing');
            keep.addEventListener('click', function () {
                notice.remove();
            });
            var discard = document.createElement('button');
            discard.type = 'button';
            discard.className = 'btn';
            discard.textContent = text('discard');
            discard.addEventListener('click', function () {
                dialog.isDiscarding = true;
                bootstrap.Modal.getInstance(dialog).hide();
            });
            notice.append(question, keep, discard);
            document.getElementById('dialog-content').append(notice);
        }
        notice.querySelector('button').focus();
    }

    function togglePreview(button) {
        var isShown = button.getAttribute('aria-pressed') !== 'true';
        var field = button.form.querySelector('textarea');
        var preview = button.form.querySelector('.markdown');
        button.setAttribute('aria-pressed', String(isShown));
        button.classList.toggle('active', isShown);
        field.hidden = isShown;
        preview.hidden = !isShown;
        if (isShown) {
            preview.style.minHeight = field.offsetHeight + 'px';
            window.htmx.ajax('POST', button.dataset.preview, {
                source: preview, target: preview, swap: 'innerHTML', values: {text: field.value},
            });
        }
    }

    function applyRefresh(block, response, html) {
        var details = Array.from(block.querySelectorAll('details[open][id]')).map(function (element) {
            return element.id;
        });
        window.Idiomorph.morph(block, html, {morphStyle: 'innerHTML'});
        details.forEach(function (id) {
            var element = document.getElementById(id);
            if (element) {
                element.open = true;
            }
        });
        block.dataset.refreshVersion = response.headers.get('X-Refresh-Version');
        block.dataset.refreshSince = response.headers.get('X-Refresh-Since');
        window.htmx.process(block);
        setupSorting();
        var notice = decodeURIComponent(response.headers.get('X-Refresh-Notice') || '');
        // With a dialog open, both blocks may notice the same change.
        if (notice && (block.id === 'dialog-refresh' || !document.getElementById('dialog-refresh'))) {
            showToast(notice);
        }
        celebrateCompletedCards();
        syncActivityPanel();
        syncFilters();
        syncTables();
        syncTimeline();
    }

    function refresh(block) {
        var headers = {
            'X-Refresh-Version': block.dataset.refreshVersion, 'X-Refresh-Since': block.dataset.refreshSince,
        };
        if (block.closest('#dialog')) {
            headers['X-Dialog'] = 'true';
        }
        block.isRefreshing = true;
        block.checkedAt = Date.now();
        fetch(block.dataset.refreshUrl, {
            headers: headers, cache: 'no-store', signal: AbortSignal.timeout(REFRESH_TIMEOUT_MS),
        }).then(function (response) {
            block.failures = 0;
            var signIn = response.headers.get('HX-Redirect');
            if (signIn || response.redirected) {
                window.location.href = signIn || response.url;
            } else if (response.status === 404 || response.status === 403) {
                stopRefresh(block, text('gone'));
            } else if (response.status === 200) {
                return response.text().then(function (html) {
                    block.isRefreshing = false;
                    // The person may have started to type while the request was running.
                    if (block.isConnected && mayRefresh(block)) {
                        applyRefresh(block, response, html);
                    }
                });
            } else if (!response.ok) {
                block.failures = 3;
            }
        }).catch(function () {
            block.failures = (block.failures || 0) + 1;
            checkConnection();
        }).finally(function () {
            block.isRefreshing = false;
        });
    }

    function refreshAll() {
        document.querySelectorAll('[data-refresh-every]').forEach(function (block) {
            if (mayRefresh(block)) {
                refresh(block);
            }
        });
    }

    function refreshDue() {
        document.querySelectorAll('[data-refresh-every]').forEach(function (block) {
            block.checkedAt = block.checkedAt || Date.now();
            // After a failure, the next attempts are slower.
            var interval = parseInt(block.dataset.refreshEvery, 10) * 1000 * (1 + (block.failures || 0));
            if (Date.now() - block.checkedAt >= interval && mayRefresh(block)) {
                refresh(block);
            }
        });
    }

    // Dragging of cards and columns

    function sendMove(event, values) {
        var next = event.item.nextElementSibling;
        while (next && !next.dataset.uuid) {
            next = next.nextElementSibling;
        }
        if (next) {
            values.before = next.dataset.uuid;
        }
        var origin = {parent: event.from, next: event.originalNext};
        var columns = event.item.closest('.board-columns, .board-lanes, .backlog, .month-grid');
        columns.revertMove = function () {
            origin.parent.insertBefore(event.item, origin.next);
        };
        window.htmx.ajax('POST', event.item.dataset.moveUrl, {
            source: columns, target: '#auto-refresh', select: '#auto-refresh', swap: 'morph:outerHTML', values: values,
        });
    }

    function createSorting(element, options) {
        if (element.hasSorting) {
            return;
        }
        element.hasSorting = true;
        var originalNext = null;
        window.Sortable.create(element, Object.assign({
            animation: 150,
            // On touch screens, a short press starts dragging, so a swipe still scrolls.
            delay: 250,
            delayOnTouchOnly: true,
            touchStartThreshold: 5,
            // A column without cards has no height, so cards can be dropped around it.
            emptyInsertThreshold: 60,
            onStart: function (event) {
                isDragging = true;
                originalNext = event.item.nextElementSibling;
            },
            onEnd: function (event) {
                isDragging = false;
                if (event.from !== event.to || event.oldIndex !== event.newIndex) {
                    event.originalNext = originalNext;
                    sendMove(event, options.getValues(event));
                }
            },
        }, options.sortable));
    }

    function setupSorting() {
        document.querySelectorAll('[data-sort-backlog]').forEach(function (element) {
            createSorting(element, {
                sortable: {group: 'backlog', draggable: '.backlog-card', filter: '.dropdown', preventOnFilter: false},
                getValues: function (event) {
                    return {sprint: event.to.dataset.sortBacklog};
                },
            });
        });
        document.querySelectorAll('[data-sort-cards]').forEach(function (element) {
            createSorting(element, {
                // In a board with groups, a card stays in its group: dragging changes only the column.
                sortable: {group: 'cards' + (element.dataset.lane || ''), draggable: '.card-tile'},
                getValues: function (event) {
                    return {column: event.to.dataset.column};
                },
            });
        });
        document.querySelectorAll('[data-sort-days]').forEach(function (element) {
            createSorting(element, {
                sortable: {group: 'days', draggable: '.month-card', sort: false},
                getValues: function (event) {
                    return {due_date: event.to.dataset.sortDays};
                },
            });
        });
        document.querySelectorAll('[data-sort-columns]').forEach(function (element) {
            createSorting(element, {
                sortable: {draggable: '.board-column[data-uuid]', handle: '.drag-handle'},
                getValues: function () {
                    return {};
                },
            });
        });
    }

    // Dates in the timeline: the bar moves both, and each edge moves one. On phones, the card has the dates.

    var EDGE_WIDTH = 8;
    var dateDrag = null;
    var hasDraggedDates = false;

    function startDateDrag(event) {
        var item = event.target.closest('[data-drag-dates] .timeline-item');
        if (!item || event.pointerType !== 'mouse' || event.button !== 0) {
            return;
        }
        // The title may cover the bar or be beside it.
        var bar = item.querySelector('.timeline-bar');
        var box = bar.getBoundingClientRect();
        if (event.clientX < box.left || event.clientX > box.right) {
            return;
        }
        var timeline = bar.closest('[data-drag-dates]');
        // A short bar keeps most of its width to be moved.
        var edge = Math.min(EDGE_WIDTH, box.width / 4);
        dateDrag = {
            item: item, x: event.clientX, days: 0,
            part: event.clientX - box.left <= edge ? 'start' : box.right - event.clientX <= edge ? 'end' : 'all',
            dayWidth: bar.parentElement.getBoundingClientRect().width / Number(timeline.dataset.dragDates),
            daySize: 100 / Number(timeline.dataset.dragDates),
        };
        dateDrag.start = parseFloat(dateDrag.item.style.getPropertyValue('--bar-start'));
        dateDrag.width = parseFloat(dateDrag.item.style.getPropertyValue('--bar-width'));
        isDragging = true;
    }

    function showDateDrag(days) {
        var change = days * dateDrag.daySize;
        var start = dateDrag.part === 'end' ? 0 : change;
        var width = dateDrag.part === 'end' ? change : dateDrag.part === 'start' ? -change : 0;
        dateDrag.item.style.setProperty('--bar-start', dateDrag.start + start + '%');
        dateDrag.item.style.setProperty('--bar-width', dateDrag.width + width + '%');
    }

    function moveDateDrag(event) {
        if (!dateDrag) {
            return;
        }
        event.preventDefault();
        var days = Math.round((event.clientX - dateDrag.x) / dateDrag.dayWidth);
        var length = Math.round(dateDrag.width / dateDrag.daySize) - 1;
        // The start is never after the end.
        days = dateDrag.part === 'start' ? Math.min(days, length) : dateDrag.part === 'end' ? Math.max(days, -length) : days;
        if (days !== dateDrag.days) {
            dateDrag.days = days;
            dateDrag.hasMoved = true;
            showDateDrag(days);
        }
    }

    function endDateDrag(isCanceled) {
        if (!dateDrag) {
            return;
        }
        var drag = dateDrag;
        if (isCanceled || !drag.days) {
            showDateDrag(0);
        }
        dateDrag = null;
        isDragging = false;
        hasDraggedDates = Boolean(drag.hasMoved);
        if (drag.days && !isCanceled) {
            var timeline = drag.item.closest('.timeline');
            timeline.revertMove = function () {
                drag.item.style.setProperty('--bar-start', drag.start + '%');
                drag.item.style.setProperty('--bar-width', drag.width + '%');
            };
            window.htmx.ajax('POST', drag.item.dataset.moveUrl, {
                source: timeline, target: '#auto-refresh', select: '#auto-refresh', swap: 'morph:outerHTML',
                values: {part: drag.part, days: drag.days},
            });
        }
    }

    // The click at the end of a drag would open the card.
    window.addEventListener('click', function (event) {
        if (hasDraggedDates) {
            hasDraggedDates = false;
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);
    document.addEventListener('pointerdown', function (event) {
        hasDraggedDates = false;
        startDateDrag(event);
    });
    document.addEventListener('pointermove', moveDateDrag);
    document.addEventListener('pointerup', function () {
        endDateDrag(false);
    });
    document.addEventListener('pointercancel', function () {
        endDateDrag(true);
    });

    // Dialog

    function getExpandedCards() {
        try {
            return JSON.parse(localStorage.getItem(EXPANDED_KEY)) || [];
        } catch (error) {
            return [];
        }
    }

    function setExpanded(isExpanded) {
        document.querySelector('#dialog .modal-dialog').classList.toggle('modal-fullscreen', isExpanded);
        var button = document.querySelector('#dialog [data-expand]');
        if (button) {
            button.setAttribute('aria-pressed', String(isExpanded));
        }
    }

    function toggleExpanded(button) {
        var card = button.dataset.expand;
        var isExpanded = button.getAttribute('aria-pressed') !== 'true';
        var cards = getExpandedCards().filter(function (other) {
            return other !== card;
        });
        try {
            localStorage.setItem(EXPANDED_KEY, JSON.stringify(
                (isExpanded ? cards.concat(card) : cards).slice(-EXPANDED_LIMIT)));
        } catch (error) {
            // Without storage, the choice applies until the dialog is closed.
        }
        setExpanded(isExpanded);
    }

    function syncExpanded() {
        // The other pages opened from a card, such as its form, keep the size of the card.
        var button = document.querySelector('#dialog [data-expand]');
        if (button) {
            setExpanded(getExpandedCards().indexOf(button.dataset.expand) !== -1);
        }
    }

    function showsTables() {
        try {
            return localStorage.getItem(TABLES_KEY) === 'true';
        } catch (error) {
            return document.body.classList.contains('show-tables');
        }
    }

    function syncTables() {
        var isShown = showsTables();
        document.body.classList.toggle('show-tables', isShown);
        document.querySelectorAll('[data-table-layout]').forEach(function (button) {
            button.setAttribute('aria-pressed', String(isShown));
        });
    }

    function toggleTables() {
        var isShown = !document.body.classList.contains('show-tables');
        document.body.classList.toggle('show-tables', isShown);
        try {
            localStorage.setItem(TABLES_KEY, String(isShown));
        } catch (error) {
            // Without storage, the choice applies until the page is closed.
        }
        syncTables();
    }

    // The first row selects an action in all columns. Edit and Move out need Read in the same column.
    function syncPermissionGrid(changed) {
        var grid = changed.closest('[data-permission-grid]');
        var action = changed.dataset.gridAll || changed.dataset.gridAction;
        var rows = changed.dataset.gridAll ? grid.querySelectorAll('tbody tr:not(.permission-grid-all)') : [changed.closest('tr')];
        rows.forEach(function (row) {
            var find = function (name) {
                return row.querySelector('[data-grid-action="' + name + '"]');
            };
            find(action).checked = changed.checked;
            if (changed.checked && (action === 'edit' || action === 'move_out')) {
                find('read').checked = true;
            } else if (!changed.checked && action === 'read') {
                find('edit').checked = false;
                find('move_out').checked = false;
            }
        });
        updatePermissionGrid(grid);
    }

    function updatePermissionGrid(grid) {
        grid.querySelectorAll('[data-grid-all]').forEach(function (box) {
            var boxes = Array.from(grid.querySelectorAll('[data-grid-action="' + box.dataset.gridAll + '"]'));
            var total = boxes.filter(function (item) {
                return item.checked;
            }).length;
            box.checked = total === boxes.length;
            box.indeterminate = total > 0 && total < boxes.length;
        });
    }

    // Displays only the fields and the summaries of the selected type of column.
    function syncColumnType() {
        document.querySelectorAll('[data-type-select]').forEach(syncTypeFields);
    }

    function syncTypeFields(type) {
        (type.closest('[data-type-scope]') || type.form).querySelectorAll('[data-types]').forEach(function (element) {
            element.hidden = element.dataset.types.split(' ').indexOf(type.value) === -1;
        });
        var summary = type.form.elements.summary;
        if (!summary) {
            return;
        }
        var allowed = JSON.parse(summary.dataset.summaries)[type.value] || [];
        Array.from(summary.options).forEach(function (option) {
            option.hidden = option.disabled = option.value !== '' && allowed.indexOf(option.value) === -1;
        });
        if (summary.selectedOptions[0].disabled) {
            summary.value = '';
        }
    }

    function openDialog(url) {
        var dialog = document.getElementById('dialog');
        closePerson(false);
        setExpanded(false);
        window.htmx.ajax('GET', url, {target: '#dialog-content', swap: 'innerHTML'}).then(function () {
            if (document.getElementById('dialog-content').childElementCount) {
                bootstrap.Modal.getOrCreateInstance(dialog).show();
            }
        });
    }

    // Notifications. One request updates the number of the bell and, in a single tab, displays the new ones.

    var PERSON_CLOSE_TIME = 300;
    var NOTICES_KEY = 'boardtiller-browser-notifications';
    var NOTICES_SOUND_KEY = 'boardtiller-notification-sound';
    var PUSH_KEY = 'boardtiller-push';
    var NOTICES_CURSOR_KEY = 'boardtiller-notification-cursor';
    var person = null;
    var personRequest = 0;
    var closingPerson = null;
    var audio = null;
    var unread = 0;

    function readSetting(key) {
        try {
            return localStorage.getItem(key);
        } catch (error) {
            return null;
        }
    }

    function writeSetting(key, value) {
        try {
            localStorage.setItem(key, value);
        } catch (error) {
            // Storage blocked: browser notifications stay disabled.
        }
    }

    function hasBrowserNotices() {
        return 'Notification' in window && Notification.permission === 'granted'
            && readSetting(NOTICES_KEY) === 'true';
    }

    function syncBell() {
        document.querySelectorAll('[data-notification-count]').forEach(function (badge) {
            badge.hidden = !unread;
            badge.textContent = unread > 99 ? '99+' : unread;
            var bell = badge.closest('a');
            bell.setAttribute('aria-label', unread ? bell.title + ' (' + unread + ')' : bell.title);
        });
        if (navigator.setAppBadge && isInstalled()) {
            navigator.setAppBadge(unread).catch(function () {});
        }
    }

    function playSound() {
        if (!audio || audio.state !== 'running') {
            return;
        }
        [[880, 0], [1320, 0.12]].forEach(function (note) {
            var start = audio.currentTime + note[1];
            var oscillator = audio.createOscillator();
            var gain = audio.createGain();
            oscillator.frequency.value = note[0];
            gain.gain.setValueAtTime(0.0001, start);
            gain.gain.exponentialRampToValueAtTime(0.2, start + 0.02);
            gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.25);
            oscillator.connect(gain).connect(audio.destination);
            oscillator.start(start);
            oscillator.stop(start + 0.3);
        });
    }

    // Browsers only allow sound after the person interacts with the page.
    function unlockAudio() {
        var Context = window.AudioContext || window.webkitAudioContext;
        if (Context && readSetting(NOTICES_SOUND_KEY) === 'true') {
            audio = audio || new Context();
            audio.resume();
        }
    }

    // Web Push: where it exists, the server sends the notifications and the page does not display them again.

    function supportsPush() {
        return Boolean(document.body.dataset.pushKey) && 'serviceWorker' in navigator && 'PushManager' in window;
    }

    function usesPush() {
        return hasBrowserNotices() && readSetting(PUSH_KEY) === 'true';
    }

    function encodeKey(content) {
        return btoa(String.fromCharCode.apply(null, new Uint8Array(content)))
            .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    }

    function sendDevice(url, values) {
        var content = new FormData();
        Object.keys(values).forEach(function (name) {
            content.append(name, values[name]);
        });
        var token = JSON.parse(document.body.getAttribute('hx-headers'));
        return fetch(url, {method: 'POST', body: content, headers: token});
    }

    function getSubscription() {
        return navigator.serviceWorker.ready.then(function (registration) {
            return registration.pushManager.getSubscription().then(function (found) {
                var key = document.body.dataset.pushKey;
                if (found && encodeKey(found.options.applicationServerKey) !== key) {
                    // The keys of the server changed.
                    return found.unsubscribe().then(function () {
                        return null;
                    });
                }
                return found;
            }).then(function (found) {
                return found || registration.pushManager.subscribe({
                    userVisibleOnly: true, applicationServerKey: document.body.dataset.pushKey,
                });
            });
        });
    }

    function registerDevice(isNew) {
        if (!supportsPush() || !hasBrowserNotices()) {
            return Promise.resolve();
        }
        return getSubscription().then(function (subscription) {
            return sendDevice(document.body.dataset.pushUrl, {
                endpoint: subscription.endpoint, public_key: encodeKey(subscription.getKey('p256dh')),
                auth_secret: encodeKey(subscription.getKey('auth')), is_new: isNew ? '1' : '',
            });
        }).then(function (response) {
            if (!response.ok || response.redirected) {
                throw new Error('Device not registered');
            }
            return response.json();
        }).then(function (answer) {
            writeSetting(PUSH_KEY, String(answer.is_enabled));
            if (!answer.is_enabled) {
                // Removed from the list of devices.
                writeSetting(NOTICES_KEY, 'false');
            }
        }).catch(function () {
            // The open page continues to display the notifications.
            writeSetting(PUSH_KEY, 'false');
        }).then(syncBrowserBox);
    }

    function disableDevice(url) {
        writeSetting(PUSH_KEY, 'false');
        return sendDevice(url, {}).then(function () {
            return supportsPush() ? navigator.serviceWorker.ready : null;
        }).then(function (registration) {
            return registration && registration.pushManager.getSubscription();
        }).then(function (subscription) {
            return subscription && subscription.unsubscribe();
        }).catch(function () {
            // Without connection, the device continues in the list and can be removed there.
        });
    }

    function refreshDevices() {
        if (document.getElementById('notification-devices')) {
            window.htmx.ajax('GET', window.location.pathname, {
                target: '#notification-devices', select: '#notification-devices', swap: 'outerHTML',
            });
        }
    }

    function sendTestNotice(button) {
        unlockAudio();
        if (!usesPush()) {
            displayNotice({title: button.dataset.title, body: button.dataset.body, tag: 'test-' + Date.now()});
            playSound();
            return;
        }
        var box = button.closest('[data-browser-box]');
        button.disabled = true;
        sendDevice(box.dataset.testUrl, {}).then(function (response) {
            return response.json();
        }).then(function (answer) {
            if (!answer.is_sent) {
                throw new Error('Not sent');
            }
            playSound();
        }).catch(function () {
            showToast(box.dataset.failed, true);
        }).then(syncBrowserBox);
    }

    function displayNotice(notice) {
        var options = {body: notice.body, tag: notice.tag, icon: '/static/img/icon-192.png',
            badge: '/static/img/notification-badge.png'};
        try {
            var shown = new Notification(notice.title, options);
            shown.onclick = function () {
                window.focus();
                shown.close();
                if (notice.url) {
                    openDialog(notice.url);
                }
            };
        } catch (error) {
            // Android only accepts notifications created by the service worker, which opens the address.
            navigator.serviceWorker.ready.then(function (registration) {
                options.data = {url: notice.url};
                registration.showNotification(notice.title, options);
            });
        }
    }

    function requestStatus(after) {
        var url = document.body.dataset.notifications;
        if (!url || isOffline) {
            return Promise.resolve();
        }
        return fetch(url + (after === null ? '' : '?after=' + encodeURIComponent(after)), {
            cache: 'no-store', headers: {'HX-Request': 'true'}, signal: AbortSignal.timeout(REFRESH_TIMEOUT_MS),
        }).then(function (response) {
            return response.ok && !response.redirected && !response.headers.get('HX-Redirect') ? response.json() : null;
        }).then(function (answer) {
            if (!answer) {
                return;
            }
            unread = answer.unread;
            if (usesPush() && !answer.is_registered) {
                // The session changed, or the device was removed from the list.
                registerDevice(false);
            }
            syncBell();
            if (answer.cursor) {
                writeSetting(NOTICES_CURSOR_KEY, answer.cursor);
                if (!usesPush()) {
                    answer.notices.forEach(displayNotice);
                }
                if (answer.notices.length) {
                    playSound();
                }
            }
        }).catch(function () {
            // The next attempt is at the usual time.
        });
    }

    function checkNotifications() {
        if (hasBrowserNotices() && navigator.locks) {
            // Without a cursor, the answer brings only the starting point.
            navigator.locks.request('boardtiller-notifications', {ifAvailable: true}, function (lock) {
                return requestStatus(lock ? readSetting(NOTICES_CURSOR_KEY) || '' : null);
            });
        } else if (document.visibilityState === 'visible') {
            requestStatus(null);
        }
    }

    function setupNotifications() {
        var every = parseInt(document.body.dataset.notificationsEvery, 10);
        if (every) {
            // The address of a device can change.
            registerDevice(false).then(checkNotifications);
            window.setInterval(checkNotifications, every * 1000);
        }
    }

    function syncBrowserBox() {
        var box = document.querySelector('[data-browser-box]');
        if (!box) {
            return;
        }
        var isSupported = 'Notification' in window;
        var isDenied = isSupported && Notification.permission === 'denied';
        var isOn = hasBrowserNotices();
        box.querySelector('[data-browser-toggle]').checked = isOn;
        box.querySelector('[data-browser-toggle]').disabled = !isSupported;
        box.querySelector('[data-browser-sound]').checked = readSetting(NOTICES_SOUND_KEY) === 'true';
        box.querySelector('[data-browser-sound]').disabled = !isOn;
        box.querySelector('[data-browser-test]').disabled = !isOn;
        var needsInstall = !isSupported && isIos() && !isInstalled();
        box.querySelector('[data-browser-install]').hidden = !needsInstall;
        box.querySelector('[data-browser-test]').hidden = needsInstall;
        var note = box.querySelector('[data-browser-note]');
        note.textContent = isSupported ? box.dataset.denied
            : needsInstall ? box.dataset.installFirst : box.dataset.unsupported;
        note.classList.toggle('text-danger', !needsInstall);
        note.hidden = isSupported && !isDenied;
    }

    function toggleBrowserNotices(isOn) {
        if (!isOn) {
            writeSetting(NOTICES_KEY, 'false');
            syncBrowserBox();
            disableDevice(document.querySelector('[data-browser-box]').dataset.disableUrl).then(refreshDevices);
            return;
        }
        Notification.requestPermission().then(function (permission) {
            writeSetting(NOTICES_KEY, String(permission === 'granted'));
            // Only what happens from now on is displayed.
            writeSetting(NOTICES_CURSOR_KEY, '');
            syncBrowserBox();
            return registerDevice(true);
        }).then(function () {
            checkNotifications();
            refreshDevices();
        });
    }

    // Attachments. The files are sent one at a time, and then only their section of the card is updated.

    // Returns the message of a failure, or nothing if the file was saved.
    function sendFile(section, file) {
        var input = section.querySelector('[data-max-size]');
        if (file.size > parseInt(input.dataset.maxSize, 10)) {
            return Promise.resolve(input.dataset.tooLarge);
        }
        var content = new FormData();
        content.append('csrfmiddlewaretoken', section.querySelector('[name=csrfmiddlewaretoken]').value);
        content.append('file', file);
        return fetch(section.dataset.uploadUrl, {method: 'POST', body: content}).then(function (response) {
            if (response.status === 422) {
                return response.json().then(function (answer) {
                    return answer.message;
                });
            }
            return response.status === 201 ? '' : text(response.status === 403 ? 'forbidden' : 'error');
        }, function () {
            checkConnection();
            return text('offlineForm');
        });
    }

    function uploadFiles(section, files) {
        files = Array.from(files);
        if (!files.length || section.isUploading) {
            return;
        }
        section.isUploading = true;
        var status = section.querySelector('[data-upload-status]');
        var failures = [];
        var queue = Promise.resolve();
        files.forEach(function (file, index) {
            queue = queue.then(function () {
                status.hidden = false;
                status.textContent = status.dataset.text + ' ' + (index + 1) + '/' + files.length;
                return sendFile(section, file);
            }).then(function (message) {
                if (message) {
                    failures.push(file.name + ': ' + message);
                }
            });
        });
        queue.then(function () {
            section.isUploading = false;
            if (!section.isConnected) {
                return null;
            }
            var board = getBoardBlock();
            if (board && board.dataset.refreshEvery && !board.contains(section)) {
                refresh(board);
            }
            return window.htmx.ajax('GET', section.dataset.cardUrl, {
                target: '#card-attachments', select: '#card-attachments', swap: 'outerHTML',
            });
        }).finally(function () {
            // The update of the page replaces the messages, so the failures come after it.
            failures.forEach(function (message) {
                showToast(message, true);
            });
        });
    }

    function getDropTarget(event) {
        var section = document.querySelector('[data-upload-url]');
        return section && event.dataTransfer && Array.from(event.dataTransfer.types).indexOf('Files') !== -1
            ? section : null;
    }

    // Actions of an automation. The numbers of the fields follow the order of the page.

    function numberActions() {
        var actions = document.querySelectorAll('#automation-actions > [data-action]');
        actions.forEach(function (action, index) {
            action.querySelectorAll('[name], [for]').forEach(function (element) {
                ['name', 'id', 'for'].forEach(function (attribute) {
                    if (element.hasAttribute(attribute)) {
                        element.setAttribute(attribute, element.getAttribute(attribute).replace(
                            /actions-(\d+|__prefix__)-/, 'actions-' + index + '-'));
                    }
                });
            });
        });
        document.querySelector('[name="actions-TOTAL_FORMS"]').value = actions.length;
        document.querySelector('[data-action-add]').disabled =
            actions.length >= parseInt(document.querySelector('[name="actions-MAX_NUM_FORMS"]').value, 10);
    }

    function changeActions(target) {
        var list = document.getElementById('automation-actions');
        var action = target.closest('[data-action]');
        if (target.closest('[data-action-add]')) {
            list.append(document.getElementById('automation-action').content.cloneNode(true));
            syncColumnType();
            list.lastElementChild.querySelector('select').focus();
        } else if (target.closest('[data-action-remove]')) {
            action.remove();
        } else if (target.closest('[data-action-move="up"]') && action.previousElementSibling) {
            action.previousElementSibling.before(action);
        } else if (target.closest('[data-action-move="down"]') && action.nextElementSibling) {
            action.nextElementSibling.after(action);
        }
        numberActions();
    }

    // Names suggested after an @ in a comment.

    function getMention(field) {
        var before = field.value.slice(0, field.selectionStart);
        var match = /(^|[^\w@])@([^@\n]{0,40})$/.exec(before);
        return match && match[2];
    }

    function closeMentions() {
        var list = document.getElementById('mention-list');
        if (list) {
            list.remove();
        }
    }

    function suggestMentions(field) {
        closeMentions();
        var typed = getMention(field);
        var source = document.getElementById('mention-names');
        if (typed === null || !source) {
            return;
        }
        var names = JSON.parse(source.textContent).filter(function (name) {
            return name.toLowerCase().indexOf(typed.toLowerCase()) === 0;
        }).slice(0, 6);
        if (!names.length) {
            return;
        }
        var list = document.createElement('div');
        list.id = 'mention-list';
        list.className = 'list-group mention-list';
        names.forEach(function (name, index) {
            var option = document.createElement('button');
            option.type = 'button';
            option.className = 'list-group-item list-group-item-action' + (index ? '' : ' active');
            option.dataset.mention = name;
            option.textContent = name;
            list.append(option);
        });
        field.before(list);
    }

    function insertMention(name) {
        var field = document.querySelector('[data-mentions]');
        var end = field.selectionStart;
        var start = end - getMention(field).length;
        field.setRangeText(name + ' ', start, end, 'end');
        closeMentions();
        field.focus();
    }

    function getBoardBlock() {
        return document.getElementById('auto-refresh');
    }

    // Images of a card. The viewer is inside the dialog of the card, which would otherwise take the focus back.

    var viewer = null;

    function openViewer(link) {
        var images = Array.from(document.querySelectorAll('[data-image]'));
        viewer = document.getElementById('image-viewer-template').content.firstElementChild.cloneNode(true);
        viewer.images = images.map(function (image) {
            return {url: image.getAttribute('href'), name: image.dataset.image};
        });
        viewer.link = link;
        (link.closest('.modal') || document.body).append(viewer);
        viewer.querySelector('[data-viewer-full]').hidden = !document.fullscreenEnabled;
        viewer.addEventListener('close', function () {
            viewer.remove();
            if (viewer.link.isConnected) {
                viewer.link.focus();
            }
            viewer = null;
        });
        var start = null;
        viewer.addEventListener('pointerdown', function (event) {
            start = event.pointerType === 'mouse' ? null : event.clientX;
        });
        viewer.addEventListener('pointerup', function (event) {
            if (start !== null && Math.abs(event.clientX - start) > 50) {
                showImage(viewer.position + (event.clientX < start ? 1 : -1));
            }
            start = null;
        });
        viewer.showModal();
        showImage(images.indexOf(link));
    }

    function showImage(position) {
        var total = viewer.images.length;
        viewer.position = (position + total) % total;
        var image = viewer.images[viewer.position];
        var element = viewer.querySelector('img');
        element.src = image.url;
        element.alt = image.name;
        viewer.querySelector('.image-viewer-name').textContent = image.name;
        viewer.querySelector('.image-viewer-count').textContent = total > 1 ? viewer.position + 1 + ' / ' + total : '';
        viewer.querySelector('[data-viewer-open]').href = image.url;
        viewer.querySelector('[data-viewer-download]').href = image.url + '?download';
        viewer.querySelectorAll('[data-viewer-step]').forEach(function (button) {
            button.hidden = total < 2;
        });
    }

    function handleViewerClick(event) {
        var step = event.target.closest('[data-viewer-step]');
        if (step) {
            showImage(viewer.position + Number(step.dataset.viewerStep));
        } else if (event.target.closest('[data-viewer-full]')) {
            if (document.fullscreenElement) {
                document.exitFullscreen();
            } else {
                viewer.requestFullscreen();
            }
        } else if (event.target.closest('[data-viewer-close]') || event.target.matches('figure')) {
            viewer.close();
        }
    }

    // Installation

    function isInstalled() {
        return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
    }

    function isIos() {
        return /iPad|iPhone|iPod/.test(navigator.userAgent)
            || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    }

    function setupInstallButton() {
        var isAvailable = !isInstalled() && Boolean(installPrompt || isIos());
        var button = document.getElementById('install-button');
        var offer = document.getElementById('install-offer');
        if (button) {
            button.hidden = !isAvailable;
        }
        // Only on phones and tablets, until the person dismisses it. The menu always has the option.
        if (offer) {
            offer.hidden = !isAvailable || readSetting(INSTALL_DISMISSED_KEY) === 'true'
                || !window.matchMedia('(pointer: coarse)').matches;
        }
    }

    function install() {
        if (installPrompt) {
            installPrompt.prompt();
            installPrompt = null;
            setupInstallButton();
        } else {
            bootstrap.Modal.getOrCreateInstance(document.getElementById('install-dialog')).show();
        }
    }

    function offerUpdate(worker) {
        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-primary btn-sm';
        button.textContent = text('updateButton');
        button.addEventListener('click', function () {
            navigator.serviceWorker.addEventListener('controllerchange', function () {
                window.location.reload();
            });
            worker.postMessage('activate');
        });
        showToast(text('update'), false, button);
    }

    function setupServiceWorker() {
        if (!('serviceWorker' in navigator)) {
            return;
        }
        navigator.serviceWorker.register('/sw.js').then(function (registration) {
            if (registration.waiting && navigator.serviceWorker.controller) {
                offerUpdate(registration.waiting);
            }
            registration.addEventListener('updatefound', function () {
                var worker = registration.installing;
                worker.addEventListener('statechange', function () {
                    if (worker.state === 'installed' && navigator.serviceWorker.controller) {
                        offerUpdate(worker);
                    }
                });
            });
        }).catch(function () {
            // The application works as a regular site without it.
        });
    }

    function retry() {
        if (window.location.pathname === '/offline/') {
            window.location.href = '/';
        } else {
            window.location.reload();
        }
    }

    // Marks the cards that changed to completed while the board is open.
    function celebrateCompletedCards() {
        document.querySelectorAll('.card-tile').forEach(function (tile) {
            var isCompleted = tile.classList.contains('card-tile-completed');
            if (isCompleted && completedCards[tile.id] === false) {
                tile.classList.add('card-tile-celebrate');
            }
            completedCards[tile.id] = isCompleted;
        });
    }

    // Runs after every page or block change.
    /* Each title of the timeline is inside its bar when it fits, and otherwise beside it. */
    function placeTimelineTitles() {
        var titles = Array.from(document.querySelectorAll('.timeline-title'));
        titles.forEach(function (title) {
            title.classList.remove('is-after', 'is-before');
        });
        var outside = titles.filter(function (title) {
            var track = title.parentElement;
            return title.scrollWidth > title.clientWidth && title.clientWidth < track.clientWidth / 2;
        });
        outside.forEach(function (title) {
            title.classList.add('is-' + title.dataset.side);
        });
    }

    /* On narrow screens the timeline is scrolled, so the selected date is placed where the person chose. */
    function positionTimeline() {
        var area = document.querySelector('.timeline-scroll');
        if (area && area.position !== area.dataset.position) {
            area.position = area.dataset.position;
            area.scrollLeft = (area.scrollWidth - area.clientWidth) * area.dataset.before / 100;
        }
    }

    function syncTimeline() {
        placeTimelineTitles();
        positionTimeline();
    }

    /* The values were already saved, so they no longer prevent the automatic refresh. */
    function keepTimelinePosition(form) {
        Array.from(form.querySelectorAll('[name=date], [name=timeline_before]')).forEach(function (field) {
            field.setAttribute('value', field.value);
        });
    }

    // Words of a search, highlighted without changing the page. Browsers without this function only skip the color.

    var MATCH_SKIPPED = 'script, style, textarea, select, .visually-hidden, .dropdown-menu, .inline-edit-form, .data-table tfoot';
    var scrolledMatch = null;

    function simplifyText(value) {
        return value.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    }

    function findMatches(container) {
        var words = simplifyText(container.dataset.match).split(/\s+/).filter(Boolean);
        var walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
        var ranges = [];
        while (walker.nextNode()) {
            var node = walker.currentNode;
            if (!node.data.trim() || node.parentElement.closest(MATCH_SKIPPED)) {
                continue;
            }
            // An accent or a ligature changes the length, so each character keeps its original position.
            var plain = '';
            var positions = [];
            for (var index = 0; index < node.data.length; index++) {
                var character = simplifyText(node.data[index]);
                plain += character;
                for (var part = 0; part < character.length; part++) {
                    positions.push(index);
                }
            }
            words.forEach(function (word) {
                for (var start = plain.indexOf(word); start >= 0; start = plain.indexOf(word, start + word.length)) {
                    var range = new Range();
                    range.setStart(node, positions[start]);
                    range.setEnd(node, positions[start + word.length - 1] + 1);
                    ranges.push(range);
                }
            });
        }
        return ranges;
    }

    function highlightMatches() {
        var ranges = [];
        document.querySelectorAll('[data-match]').forEach(function (container) {
            ranges = ranges.concat(findMatches(container));
        });
        if (window.CSS && CSS.highlights) {
            CSS.highlights.set('search-match', new Highlight(...ranges));
        }
        var card = document.querySelector('[data-scroll-to-match]');
        var row = card && card.querySelector('[data-selected-row]');
        var key = card && card.dataset.cardTitle + ' ' + card.dataset.match + (row ? row.id : '');
        // The dialog opens after its content is ready. Until then there is nothing to scroll.
        if (card && !card.getClientRects().length) {
            return;
        }
        if (card && key !== scrolledMatch) {
            var title = card.querySelector('.card-view-title');
            var inTitle = ranges.some(function (range) {
                return title.contains(range.startContainer);
            });
            if (row) {
                row.scrollIntoView({block: 'center'});
            }
            var first = !row && ranges.find(function (range) {
                return card.contains(range.startContainer);
            });
            if (first && !inTitle) {
                first.startContainer.parentElement.scrollIntoView({block: 'center'});
            }
        }
        scrolledMatch = key;
    }

    function setupContent() {
        restoreDrafts();
        highlightMatches();
        setupToasts();
        setupSorting();
        setupInstallButton();
        syncActivityPanel();
        syncFilters();
        syncFilterResults();
        syncTables();
        syncColumnType();
        document.querySelectorAll('[data-permission-grid]').forEach(updatePermissionGrid);
        syncBell();
        syncBrowserBox();
        celebrateCompletedCards();
        syncTimeline();
        loadReleaseNotes();
        applyTheme();
    }

    // Release notes of the versions after the installed one. They come from another server, so they are only text.

    function createRelease(block, release, index) {
        var entry = block.querySelector('template').content.firstElementChild.cloneNode(true);
        entry.open = index === 0;
        entry.querySelector('[data-version]').textContent = release.version;
        entry.querySelector('[data-security]').hidden = !release.security_update;
        var time = entry.querySelector('time');
        time.dateTime = release.release_date;
        time.textContent = new Intl.DateTimeFormat(document.documentElement.lang, {dateStyle: 'medium'})
            .format(new Date(release.release_date));
        var notes = entry.querySelector('.release-text');
        release.release_notes.split(/\r?\n/).forEach(function (line) {
            if (!line.trim()) {
                return;
            }
            var isItem = line.startsWith('- ');
            var parent = notes;
            if (isItem) {
                if (!notes.lastElementChild || notes.lastElementChild.tagName !== 'UL') {
                    notes.append(document.createElement('ul'));
                }
                parent = notes.lastElementChild;
            }
            var element = document.createElement(isItem ? 'li' : 'p');
            element.textContent = isItem ? line.slice(2) : line;
            parent.append(element);
        });
        return entry;
    }

    function loadReleaseNotes(isRetry) {
        var block = document.querySelector('[data-release-notes]');
        if (!block || (block.dataset.requested && isRetry !== true)) {
            return;
        }
        block.dataset.requested = 'true';
        var loading = block.querySelector('[data-loading]');
        var error = block.querySelector('[data-error]');
        loading.hidden = false;
        error.hidden = true;
        fetch(block.dataset.releaseNotes, {signal: AbortSignal.timeout(12000)}).then(function (response) {
            if (!response.ok) {
                throw new Error('The update server answered with status ' + response.status);
            }
            return response.json();
        }).then(function (answer) {
            var releases = answer.updates.sort(function (first, second) {
                return new Date(second.release_date) - new Date(first.release_date);
            });
            if (!releases.length) {
                throw new Error('The update server sent no release notes.');
            }
            block.querySelector('[data-releases]').replaceChildren(...releases.map(function (release, index) {
                return createRelease(block, release, index);
            }));
        }).catch(function () {
            error.hidden = false;
        }).finally(function () {
            loading.hidden = true;
        });
    }

    // Events. They are attached to the document once, so they keep working when the content is replaced.

    document.addEventListener('click', function (event) {
        if (event.target.closest('[data-release-notes] [data-retry]')) {
            loadReleaseNotes(true);
            return;
        }
        if (viewer) {
            handleViewerClick(event);
            return;
        }
        var image = event.target.closest('[data-image]');
        if (image && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
            event.preventDefault();
            openViewer(image);
            return;
        }
        var link = event.target.closest('a[data-dialog]');
        if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.button === 0) {
            event.preventDefault();
            event.stopImmediatePropagation();
            var menu = link.closest('.dropdown');
            var toggle = menu && menu.querySelector('[data-bs-toggle="dropdown"]');
            if (toggle) {
                bootstrap.Dropdown.getOrCreateInstance(toggle).hide();
            }
            var newColumn = document.getElementById('new-column');
            if (link.matches('[data-add-column]') && newColumn) {
                newColumn.focus({preventScroll: true});
                newColumn.closest('form').scrollIntoView({block: 'nearest', inline: 'end', behavior: 'smooth'});
                return;
            }
            openDialog(link.href);
            return;
        }
        var today = event.target.closest('[data-timeline-today]');
        if (today) {
            var dateField = document.getElementById('timeline-date-field');
            dateField.value = today.dataset.timelineToday;
            dateField.dispatchEvent(new Event('input', {bubbles: true}));
        }
        var close = event.target.closest('[data-toast-close]');
        if (close) {
            hideToast(close.closest('.toast'));
        }
        var copy = event.target.closest('[data-copy]');
        if (copy) {
            var source = document.querySelector(copy.dataset.copy);
            source.select();
            navigator.clipboard.writeText(source.value).then(function () {
                showToast(text('copied'));
            });
        }
        if (event.target.closest('#activity-button')) {
            toggleActivityPanel(!document.body.classList.contains('activity-open'));
        } else if (event.target.closest('#activity-close')) {
            toggleActivityPanel(false);
        }
        var found = event.target.closest('[data-show-column]');
        if (found) {
            showColumn(found.dataset.showColumn);
        }
        if (event.target.closest('#filter-button')) {
            toggleFilters();
        }
        var edit = event.target.closest('[data-edit], [data-edit-cancel]');
        if (edit) {
            setEditing(edit.closest('[data-inline-edit]'), edit.matches('[data-edit]'));
        }
        var preview = event.target.closest('[data-preview]');
        if (preview) {
            togglePreview(preview);
        }
        var themeOption = event.target.closest('[data-theme-option]');
        if (themeOption) {
            document.documentElement.dataset.themeChoiceSaved = themeOption.dataset.themeOption;
            applyTheme();
        }
        var expand = event.target.closest('[data-expand]');
        if (expand) {
            toggleExpanded(expand);
        }
        if (event.target.closest('[data-table-layout]')) {
            toggleTables();
        }
        if (event.target.closest('[data-action-add], [data-action-remove], [data-action-move]')) {
            changeActions(event.target);
        }
        var mention = event.target.closest('[data-mention]');
        if (mention) {
            insertMention(mention.dataset.mention);
        } else if (!event.target.closest('[data-mentions]')) {
            closeMentions();
        }
        var test = event.target.closest('[data-browser-test]');
        if (test) {
            sendTestNotice(test);
        }
        var row = event.target.closest('[data-row]');
        if (row && !event.target.closest('a') && !String(window.getSelection())) {
            row.querySelector('a').click();
        }
        if (event.target.closest('#install-button, [data-install]')) {
            install();
        }
        if (event.target.closest('[data-install-dismiss]')) {
            writeSetting(INSTALL_DISMISSED_KEY, 'true');
            document.getElementById('install-offer').hidden = true;
        }
        if (event.target.closest('#retry-button')) {
            retry();
        }
    }, true);

    document.addEventListener('pointerdown', unlockAudio);

    document.addEventListener('input', function (event) {
        if (event.target.matches('[data-mentions]')) {
            suggestMentions(event.target);
        }
        // Amounts of money have cents, unless the person chose another number of decimal places.
        var places = event.target.name === 'symbol' && event.target.form.elements.decimal_places;
        if (places && places.value === places.defaultValue && places.value === '0'
                && /^([^\w\s]?[$\u20ac\u00a3\u00a5]|[a-z]{0,2}\$|[a-z]{3})$/i.test(event.target.value.trim())) {
            places.value = '2';
        }
        if (event.target.matches('[data-live-filter]')) {
            scheduleFilter(event.target);
        }
        if (event.target.matches('[data-glass]')) {
            // The board behind the dialog changes while the control moves.
            var surface = document.querySelector('.board-columns, .board-lanes');
            if (surface) {
                surface.classList.toggle('board-glass', event.target.value !== '0');
                surface.style.setProperty('--glass', event.target.value);
            }
        }
        if (event.target.matches('[data-draft]')) {
            saveDraft(event.target, event.target.value);
        }
    });

    document.addEventListener('keydown', function (event) {
        if (viewer) {
            if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
                showImage(viewer.position + (event.key === 'ArrowLeft' ? -1 : 1));
            }
            // Escape closes the viewer, and not the dialog of the card.
            event.stopPropagation();
            return;
        }
        var search = document.getElementById('search-link');
        if (event.key === '/' && search && !event.target.closest('input, textarea, select, .modal')) {
            event.preventDefault();
            search.click();
            return;
        }
        var mentions = document.getElementById('mention-list');
        if (mentions && (event.key === 'Escape' || event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
            event.preventDefault();
            event.stopImmediatePropagation();
            if (event.key === 'Escape') {
                document.querySelector('[data-mentions]').focus();
                closeMentions();
                return;
            }
            var options = Array.from(mentions.children);
            var step = event.key === 'ArrowDown' ? 1 : -1;
            var current = options.indexOf(document.activeElement);
            options[(current + step + options.length + (current < 0 && step < 0 ? 1 : 0)) % options.length].focus();
            return;
        }
        if (mentions && (event.key === 'Enter' || event.key === 'Tab') && event.target.matches('[data-mentions]')
                && !event.ctrlKey && !event.metaKey && !event.isComposing) {
            event.preventDefault();
            insertMention(mentions.firstElementChild.dataset.mention);
            return;
        }
        // Ctrl+Enter, or Command+Enter, sends the form of the field.
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && event.target.form
                && event.target.form.method === 'post') {
            event.preventDefault();
            event.target.form.requestSubmit();
            return;
        }
        // Escape cancels an edited text without closing the dialog.
        if (event.key === 'Escape' && event.target.closest('.inline-edit-form')) {
            event.preventDefault();
            event.stopImmediatePropagation();
            setEditing(event.target.closest('[data-inline-edit]'), false);
            return;
        }
        if (event.key === 'Escape' && event.target.id === 'new-column') {
            event.target.value = '';
            event.target.blur();
            return;
        }
        // Escape closes an open dialog or menu first.
        if (event.key === 'Escape' && document.body.classList.contains('activity-open')
                && !document.querySelector('.modal.show, .dropdown-menu.show')) {
            toggleActivityPanel(false);
        }
    }, true);

    document.addEventListener('dragover', function (event) {
        var section = getDropTarget(event);
        if (section) {
            event.preventDefault();
            section.classList.add('attachment-drop');
        }
    });

    document.addEventListener('dragleave', function (event) {
        // Only when the files leave the window.
        if (!event.relatedTarget && document.querySelector('.attachment-drop')) {
            document.querySelector('.attachment-drop').classList.remove('attachment-drop');
        }
    });

    document.addEventListener('drop', function (event) {
        var section = getDropTarget(event);
        if (section) {
            event.preventDefault();
            section.classList.remove('attachment-drop');
            uploadFiles(section, event.dataTransfer.files);
        }
    });

    document.addEventListener('change', function (event) {
        if (event.target.matches('[data-upload]')) {
            uploadFiles(event.target.closest('[data-upload-url]'), event.target.files);
            // Without this, the same file could not be selected again. It also lets the page refresh.
            event.target.value = '';
        } else if (event.target.id === 'theme-select') {
            saveTheme(event.target.value);
        } else if (event.target.matches('[data-suggested-colors]')) {
            // A color selected by the person is kept.
            if (!event.target.form.dataset.colorSelected) {
                event.target.form.elements.color.value = JSON.parse(event.target.dataset.suggestedColors)[event.target.value];
            }
        } else if (event.target.matches('[data-browser-toggle]')) {
            toggleBrowserNotices(event.target.checked);
        } else if (event.target.matches('[data-browser-sound]')) {
            writeSetting(NOTICES_SOUND_KEY, String(event.target.checked));
            unlockAudio();
        } else if (event.target.matches('[data-type-select]')) {
            syncColumnType();
        } else if (event.target.matches('[name=color]')) {
            event.target.form.dataset.colorSelected = 'true';
        } else if (event.target.closest('[data-permission-grid]')) {
            syncPermissionGrid(event.target);
        } else if (event.target.matches('[data-live-filter]')) {
            applyFilter();
        } else if (event.target.matches('[data-submit-on-change]')) {
            event.target.form.requestSubmit();
        }
    });

    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (form.matches('[data-quick-add]')) {
            event.preventDefault();
            event.stopImmediatePropagation();
            addItem(form);
            return;
        }
        var isBoosted = form.closest('[hx-boost]') && form.closest('[hx-boost]').getAttribute('hx-boost') === 'true';
        if (form.classList.contains('htmx-request')) {
            event.preventDefault();
            event.stopImmediatePropagation();
        } else if (!isBoosted && !form.isVerified) {
            // A regular submission without connection would replace the page and lose what was typed.
            event.preventDefault();
            var submitter = event.submitter;
            ping().then(function () {
                form.isVerified = true;
                form.requestSubmit(submitter);
                form.isVerified = false;
            }, function () {
                setOffline();
                showToast(text('offlineForm'), true);
            });
        }
    }, true);

    document.addEventListener('htmx:configRequest', function (event) {
        if (event.detail.target && event.detail.target.closest('#dialog')) {
            event.detail.headers['X-Dialog'] = 'true';
        }
    });

    document.addEventListener('htmx:beforeRequest', function (event) {
        if (event.detail.elt.tagName === 'FORM') {
            event.detail.elt.sentValues = Object.fromEntries(new FormData(event.detail.elt));
        }
        document.getElementById('loading-bar').classList.add('active');
    });

    document.addEventListener('htmx:afterRequest', function (event) {
        if (event.detail.elt.id === 'timeline-position' && event.detail.successful) {
            keepTimelinePosition(event.detail.elt);
        }
        if (addition && event.detail.pathInfo.requestPath === addition.url) {
            addition.isSaved = event.detail.successful;
        }
        var bar = document.getElementById('loading-bar');
        if (bar) {
            bar.classList.remove('active');
        }
        var target = event.detail.target;
        if (event.detail.successful && event.detail.requestConfig.verb !== 'get' && target.closest('#dialog')) {
            var block = getBoardBlock();
            if (block && block.dataset.refreshEvery) {
                refresh(block);
            }
        }
    });

    document.addEventListener('htmx:beforeSwap', function (event) {
        keepTyped(event);
        if (event.detail.target === document.body) {
            // An open dialog leaves these on the body, which is kept when its content is replaced.
            document.body.classList.remove('modal-open');
            document.body.style.removeProperty('overflow');
            document.body.style.removeProperty('padding-right');
            loadedAt = new Date();
        }
    });

    document.addEventListener('htmx:afterSwap', function (event) {
        restoreTyped();
        if (event.detail.target.id === 'dialog-content') {
            var body = document.querySelector('#dialog-content .modal-body');
            // Opening a card or the list changes what is unread.
            checkNotifications();
            syncExpanded();
            if (document.querySelector('#dialog-content [data-focus-first]')) {
                document.activeElement.blur();
                focusFirst();
            }
            if (document.activeElement === document.body) {
                // The focused element was replaced. Without the focus in the dialog, Escape would not close it.
                document.getElementById('dialog').focus({preventScroll: true});
            }
            if (event.detail.requestConfig.verb === 'get' && body && !event.detail.requestConfig.elt.closest('#card-table')) {
                body.scrollTop = 0;
            }
        }
    });

    // A form to add something starts in its first field.
    function focusFirst() {
        var field = document.querySelector('#dialog-content [data-focus-first] :is(input:not([type="hidden"]), textarea, select)')
            || document.querySelector('[data-focus-first] :is(input:not([type="hidden"]), textarea, select)');
        if (field && !field.form.contains(document.activeElement)) {
            field.focus();
        }
    }

    document.addEventListener('shown.bs.modal', focusFirst);
    document.addEventListener('shown.bs.modal', highlightMatches);
    document.addEventListener('hidden.bs.modal', function () {
        scrolledMatch = null;
    });
    document.addEventListener('htmx:afterSettle', setupContent);

    function handleConnectionError(event) {
        revertMove(event);
        setOffline();
        var isForm = event.detail.requestConfig && event.detail.requestConfig.verb !== 'get';
        showToast(text(isForm ? 'offlineForm' : 'offlineLink'), true);
    }

    function revertMove(event) {
        var columns = event.detail.elt;
        if (columns && columns.revertMove) {
            columns.revertMove();
            columns.revertMove = null;
        }
    }

    document.addEventListener('htmx:sendError', handleConnectionError);
    document.addEventListener('htmx:timeout', handleConnectionError);
    document.addEventListener('htmx:responseError', function (event) {
        revertMove(event);
        var status = event.detail.xhr.status;
        showToast(text(status === 403 ? 'forbidden' : status === 404 ? 'gone' : 'error'), true);
    });

    // The menus with several options of a card are saved when they close.
    document.addEventListener('hidden.bs.dropdown', function (event) {
        var form = event.target.parentElement.querySelector('form[data-submit-on-close]');
        if (form && Array.from(form.elements).some(isEdited)) {
            form.requestSubmit();
        }
    });

    document.addEventListener('hide.bs.modal', function (event) {
        if (event.target.id === 'dialog' && !event.target.isDiscarding && hasUnsaved(event.target)) {
            event.preventDefault();
            askToDiscard(event.target);
        }
    });

    document.addEventListener('hidden.bs.modal', function (event) {
        if (event.target.id === 'dialog') {
            event.target.isDiscarding = false;
            document.getElementById('dialog-content').replaceChildren();
        }
    });

    document.addEventListener('visibilitychange', refreshAll);
    window.addEventListener('offline', checkConnection);
    window.addEventListener('online', checkConnection);
    window.addEventListener('beforeinstallprompt', function (event) {
        event.preventDefault();
        installPrompt = event;
        setupInstallButton();
    });
    window.addEventListener('resize', placeTimelineTitles);
    window.addEventListener('storage', syncBrowserBox);
    window.addEventListener('appinstalled', setupInstallButton);
    darkQuery.addEventListener('change', applyTheme);

    /* Attached to the body once. It opens with the mouse, the keyboard and touch. */
    function setupHelp() {
        new bootstrap.Tooltip(document.body, {
            selector: '[data-help]', trigger: 'hover focus', placement: 'top',
            title: function () {
                return this.dataset.help;
            },
        });
        // On touch screens, the focus does not always leave the button.
        document.addEventListener('pointerdown', function (event) {
            document.querySelectorAll('[data-help][aria-describedby]').forEach(function (button) {
                var tooltip = bootstrap.Tooltip.getInstance(button);
                if (tooltip && !button.contains(event.target)) {
                    tooltip.hide();
                }
            });
        });
    }

    // Card of a person, next to the name or avatar that opened it. On phones, the styles place it at the bottom.

    /* How far the name of an avatar pushes the ones before it. The styles do the rest. */
    function measureAvatar(event) {
        var avatar = event.target.closest('.avatar-expands');
        if (avatar) {
            var push = avatar.querySelector('.avatar-name').offsetWidth - avatar.offsetWidth;
            document.documentElement.style.setProperty('--avatar-push', push + 'px');
        }
    }

    document.addEventListener('pointerover', measureAvatar);
    document.addEventListener('focusin', measureAvatar);

    function finishPersonClosing() {
        if (closingPerson) {
            window.clearTimeout(closingPerson.timer);
            closingPerson.popover.dispose();
            closingPerson = null;
        }
    }

    function closePerson(returnsFocus) {
        if (!person) {
            return;
        }
        var button = person.button;
        var popover = person.popover;
        person = null;
        finishPersonClosing();
        // It is removed after the transition, or as soon as another one opens.
        popover.tip.classList.remove('show');
        popover.tip.style.pointerEvents = 'none';
        closingPerson = {popover: popover, timer: window.setTimeout(finishPersonClosing, PERSON_CLOSE_TIME)};
        if (returnsFocus && button.isConnected) {
            button.focus();
        }
    }

    function openPerson(button) {
        var isOpen = person && person.button === button;
        closePerson(false);
        if (isOpen) {
            return;
        }
        personRequest += 1;
        var request = personRequest;
        fetch(button.dataset.person, {headers: {'HX-Request': 'true'}}).then(function (response) {
            if (response.status === 404) {
                throw new Error('gone');
            }
            if (!response.ok || response.status === 204) {
                throw new Error('error');
            }
            return response.text();
        }, function () {
            throw new Error('error');
        }).then(function (html) {
            if (request !== personRequest || !button.isConnected) {
                return;
            }
            var content = document.createElement('div');
            content.innerHTML = html;
            finishPersonClosing();
            // Inside a dialog, which keeps the focus to itself, the card belongs to the dialog.
            var popover = new bootstrap.Popover(button, {
                container: button.closest('.modal') || document.body, content: content, customClass: 'person-popover',
                html: true, placement: 'bottom', trigger: 'manual',
            });
            person = {button: button, popover: popover, content: content};
            popover.show();
            window.htmx.process(content);
            content.querySelector('[data-person-close]').focus({preventScroll: true});
        }).catch(function (error) {
            showToast(text(error.message) || text('error'), true);
        });
    }

    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-person]');
        if (button) {
            event.preventDefault();
            event.stopPropagation();
            openPerson(button);
        } else if (person && event.target.closest('[data-person-close]')) {
            closePerson(true);
        } else if (person && (!person.content.contains(event.target) || event.target.closest('a'))) {
            // The link still works, because the card closes after the click.
            window.setTimeout(closePerson, 0, false);
        }
    }, true);

    document.addEventListener('keydown', function (event) {
        if (person && event.key === 'Escape') {
            event.preventDefault();
            event.stopImmediatePropagation();
            closePerson(true);
        }
    }, true);

    function start() {
        setupContent();
        setupHelp();
        document.fonts.ready.then(placeTimelineTitles);
        setupServiceWorker();
        setupNotifications();
        window.setInterval(refreshDue, 1000);
        if (document.getElementById('offline-page')) {
            // This page is shown in place of another one, so reloading opens the original address.
            window.setInterval(function () {
                ping().then(retry, function () {});
            }, CONNECTION_CHECK_SECONDS * 1000);
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', start);
    } else {
        start();
    }
})();
