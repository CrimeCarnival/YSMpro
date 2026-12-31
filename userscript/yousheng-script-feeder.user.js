// ==UserScript==
// @name         有声画本 CV 剧本输送机
// @namespace    http://tampermonkey.net/
// @version      6.2
// @description  识别书架书名、推送剧本，支持工作台跳章及按 CV 连录
// @author       Crous绘可
// @match        *://www.youshengmiao.com/*
// @grant        none
// @run-at       document_idle
// ==/UserScript==

(function() {
    'use strict';
    let ws = null;
    let watchChapter;

    function initUI() {
        if (document.getElementById('cv-feeder-workspace')) return;

        // 主容器
        const workspace = document.createElement('div');
        workspace.id = 'cv-feeder-workspace';
        workspace.style.cssText = `
            position: fixed; top: 20px; right: 20px; width: 320px;
            background: #1a1a1c; color: #d1d1d1;
            border-radius: 8px; z-index: 2147483647;
            box-shadow: 0 4px 15px rgba(0,0,0,0.6); font-family: "Microsoft YaHei", sans-serif;
            border: 1px solid #333; overflow: hidden;
            transition: height 0.3s ease;
        `;

        // 标题栏 (可拖拽区域)
        workspace.innerHTML = `
            <div id="cv-feeder-header" style="background: #232326; padding: 10px 15px; border-bottom: 1px solid #333; cursor: move; display: flex; justify-content: space-between; align-items: center; user-select: none;">
                <span style="font-size: 14px; font-weight: bold; color: #fff;">🚀 剧本输送机</span>
                <div>
                    <span id="ws-status" style="font-size: 12px; color: #d84a4a; margin-right: 10px;">🔴 未连接</span>
                    <button id="cv-toggle-btn" style="background: transparent; border: none; color: #888; cursor: pointer; font-size: 14px; padding: 0;">➖</button>
                </div>
            </div>

            <div id="cv-sync-status" role="status" style="color:#ffd785;font-size:13px;padding:8px 14px;overflow-wrap:anywhere">等待连接</div>
            <div id="cv-content-box" style="padding: 15px;">
                <button id="ws-connect-btn" style="width:100%; padding:8px; margin-bottom:10px; background:#2b9b8b; color:white; border:none; border-radius:4px; cursor:pointer; font-weight:bold;">🔗 1. 连接本地录音台</button>
                <button id="cv-scan-btn" style="width:100%; padding:8px; background:#0984e3; color:white; border:none; border-radius:4px; cursor:pointer; font-weight:bold; margin-bottom:10px;">🔍 2. 提取剧本并发送</button>
                <div id="cv-log" style="font-size:11px; color:#888; height:80px; overflow-y:auto; background:#121212; padding:8px; border-radius:4px; border:1px solid #222;"></div>
            </div>
        `;
        document.body.appendChild(workspace);

        bindEvents(workspace);
        makeDraggable(workspace, document.getElementById('cv-feeder-header'));
    }

    // ================= 拖拽核心逻辑 =================
    function makeDraggable(element, dragHandle) {
        let pos1 = 0, pos2 = 0, pos3 = 0, pos4 = 0;

        dragHandle.onmousedown = dragMouseDown;

        function dragMouseDown(e) {
            e = e || window.event;
            if (e.target.closest('button')) return;
            e.preventDefault();
            // 获取鼠标初始位置
            pos3 = e.clientX;
            pos4 = e.clientY;
            document.onmouseup = closeDragElement;
            document.onmousemove = elementDrag;
        }

        function elementDrag(e) {
            e = e || window.event;
            e.preventDefault();
            // 计算光标移动距离
            pos1 = pos3 - e.clientX;
            pos2 = pos4 - e.clientY;
            pos3 = e.clientX;
            pos4 = e.clientY;

            // 设置元素的新位置
            element.style.top = (element.offsetTop - pos2) + "px";
            element.style.left = (element.offsetLeft - pos1) + "px";
            // 清除 right 属性，防止它和 left 产生冲突导致拉伸
            element.style.right = 'auto';
        }

        function closeDragElement() {
            // 鼠标松开时停止拖拽
            document.onmouseup = null;
            document.onmousemove = null;
        }
    }

    // ================= 业务逻辑与折叠控制 =================
    const readerPath = /^\/reader\/book\/([^/]+)/;
    const titlePrefix = 'ysm:book:';
    const selectedBook = 'ysm:opening';
    function storage(store, key, value) {
        try {
            const area = window[store];
            if (value === null) area.removeItem(key);
            else if (value !== undefined) area.setItem(key, value);
            else return area.getItem(key) || '';
        } catch {
            // Private browsing can disable storage. Manual title entry still works.
        }
        return '';
    }

    function cleanTitle(text) {
        const name = (typeof text === 'string' ? text : '').trim().replace(/\s+/g, ' ');
        return name.length <= 150 && !/^(退出阅读|有声喵|我的书|返回|阅读|书架|书名|D\d+)$/i.test(name) ? name : '';
    }

    // The reader header may contain only “退出阅读”. Capture the clicked book, not the first card.
    function rememberBook(event) {
        if (readerPath.test(location.pathname) || event.target.closest('.actions, .el-dropdown-menu')) return;
        const target = event.target;
        const card = target.closest('.book-item-list .book-item, [data-book-name], a[href*="/reader/book/"]');
        if (!card) return;
        const heading = card.querySelector('h4.hidden-more, .book-name, .book-title');
        const name = cleanTitle(card.dataset.bookName || heading?.innerText);
        if (!name) return;
        const link = target.closest('a[href]') || card.querySelector('a[href*="/reader/book/"]');
        const book = link?.pathname?.match(readerPath)?.[1] || card.dataset.bookId;
        if (book) storage('localStorage', titlePrefix + book, name);
        storage('sessionStorage', selectedBook, JSON.stringify({name, book, time: Date.now()}));
    }

    function bookName(book) {
        const direct = document.querySelector('[data-book-name], .book-name, .book-title, .book-file-name');
        const title = cleanTitle(direct?.dataset?.bookName || direct?.innerText);
        let selected;
        try {
            selected = JSON.parse(storage('sessionStorage', selectedBook) || 'null');
        } catch { /* Ignore invalid entries from old pages. */ }
        if (selected) storage('sessionStorage', selectedBook, null);
        const recent = selected && (!selected.book || selected.book === book) && Date.now() - selected.time < 120000;
        const value = title || (recent && cleanTitle(selected.name));
        if (value) storage('localStorage', titlePrefix + book, value);
        return value || cleanTitle(storage('localStorage', titlePrefix + book));
    }

    function readPage() {
        const page = new URL(location.href);
        const pathBook = page.pathname.match(readerPath)?.[1];
        if (!pathBook) return {book: '', chapter: '', key: ''};
        const book = (page.searchParams.get('bookId') || page.searchParams.get('book_id')
            || document.querySelector('[data-book-id]')?.dataset.bookId || pathBook).trim();
        const heading = document.querySelector('.chapter-title') || document.querySelector('h1') || document.querySelector('.title');
        const chapter = heading?.innerText.trim() || '';
        return {book, chapter, key: JSON.stringify([book, chapter, page.href])};
    }

    function nextControl(mode, cv) {
        const pane = document.querySelector('#pane-chapters');
        const filter = pane?.querySelector('input[placeholder="请选择CV"]')?.value?.trim();
        if (mode === 'cv' && filter && filter !== cv && !/^全部(CV)?$/.test(filter)) {
            throw Error('阅读页目录正在筛选其他 CV，请清除筛选或选择 ' + cv + '。');
        }
        const active = pane?.querySelector('.chapter-item-list > li.active');
        const next = active?.nextElementSibling;
        if (mode === 'cv' && filter === cv && next) {
            return next.querySelector('.chapter-item') || next;
        }
        if (mode === 'cv' && filter === cv && active && !next && pane.querySelector('.btn-next:disabled')) {
            throw Error('目录中已经没有该 CV 的后续章节。');
        }
        const header = [...document.querySelectorAll('.reader-editor-header .action')]
            .find(node => node.innerText.trim() === '下一章');
        const control = header || next?.querySelector('.chapter-item') || next;
        if (!control || control.matches('[disabled], [aria-disabled="true"], .disabled, .is-disabled')) {
            throw Error('已到末章或找不到下一章，请检查阅读页目录。');
        }
        return control;
    }

    function extractLines() {
        const scriptData = [];
        const nodes = document.querySelectorAll('.tj-role-selection, p[data-pid]');

        nodes.forEach(node => {
            if (node.tagName.toLowerCase() === 'p' && node.closest('.tj-role-selection') && node !== node.closest('.tj-role-selection')) {
                return;
            }

            let text = node.innerText.trim();
            if (!text) return;

            let roleName = "旁白";
            let cvName = "";

            if (node.classList.contains('tj-role-selection')) {
                const mark = node.querySelector('.tj-role-name');
                if (mark) {
                    const markText = mark.innerText;

                    const match = markText.match(/【(.*?)(?:-(.*?))?】/);
                    if (match) {
                        roleName = match[1].trim();
                        cvName = match[2] ? match[2].trim() : "未分配CV";
                    }

                    text = text.replace(markText, '').trim();
                }
            }

            if (text) {
                scriptData.push({ role: roleName, cv: cvName, text: text, is_target: false });
            }
        });

        return scriptData;
    }

    function bindEvents(workspace) {
        const byId = id => document.getElementById(id);
        const toggle = byId('cv-toggle-btn');
        const content = byId('cv-content-box');
        const connect = byId('ws-connect-btn');
        const scan = byId('cv-scan-btn');
        const status = byId('cv-sync-status');
        const badge = byId('ws-status');
        let current = readPage().key;
        let pending = null;
        let search = null;
        let loadedKey = '';
        let ready = false;
        let timer;
        let sequence = 0;

        function fold(hidden) {
            content.style.display = hidden ? 'none' : 'block';
            toggle.textContent = hidden ? '+' : '−';
            toggle.setAttribute('aria-expanded', String(!hidden));
            workspace.style.width = hidden ? '258px' : '320px';
        }

        function show(message, success = false) {
            status.textContent = message;
            status.style.color = success ? '#86e3cf' : '#ffd785';
            const entry = document.createElement('div');
            entry.textContent = new Date().toLocaleTimeString() + ' ' + message;
            const log = byId('cv-log');
            log.prepend(entry);
            if (log.childElementCount > 20) log.lastChild.remove();
        }

        function finish(message, success = false) {
            clearTimeout(timer);
            pending = null;
            scan.disabled = !ready;
            scan.textContent = success ? '重新推送剧本' : '2. 提取剧本并发送';
            show(message, success);
            fold(success);
        }

        function disconnect(message) {
            stopSearch();
            loadedKey = '';
            const old = ws;
            ws = null;
            ready = false;
            old?.close();
            connect.disabled = false;
            connect.textContent = '1. 重新连接录音台';
            badge.textContent = '未连接';
            badge.style.color = '#ed9090';
            finish(message);
        }

        function checkChapter() {
            const page = readPage();
            if (search) return page;
            if (current !== page.key) {
                loadedKey = '';
                current = page.key;
                if (ready) {
                    clearTimeout(timer);
                    pending = null;
                    scan.disabled = false;
                    scan.textContent = '2. 提取剧本并发送';
                    show('新章节待同步 · ' + (page.chapter || '等待页面载入'));
                }
            }
            return page;
        }

        function receive(event) {
            let reply;
            try {
                reply = JSON.parse(event.data);
            } catch {
                return disconnect('回复无效，请检查工作台版本。');
            }
            if (!ready) {
                if (reply?.status !== 'ready' || reply.protocol !== 2) {
                    return disconnect('请升级 Windows 录音台至 v2.1.1 后重连。');
                }
                ready = true;
                badge.textContent = '已连接';
                badge.style.color = '#86e3cf';
                connect.textContent = '已连接本地录音台';
                finish('已连接 · 等待推送');
                return;
            }
            if (reply?.action === 'navigate_chapter') return navigate(reply);
            if (reply?.action === 'cancel_navigation') {
                if (search?.id === reply.navigation_id) stopSearch('查找已取消，请核对阅读页。');
                return;
            }
            if (!reply) return;
            checkChapter();
            if (!pending || reply?.request_id !== pending.request_id) return;
            if (reply.status !== 'loaded') return finish(reply.msg || '载入失败，请重试。');
            if (reply.chapter !== pending.chapter || reply.book_id !== pending.book_id
                || reply.line_count !== pending.lines.length || reply.cv_count !== pending.cvCount) {
                return finish('工作台章节或数量不一致，请重新推送。');
            }
            loadedKey = current;
            finish('已载入 ' + reply.chapter + ' · ' + reply.line_count + ' 句 · ' + reply.cv_count + ' 位 CV', true);
        }

        scan.disabled = true;
        toggle.addEventListener('click', () => fold(content.style.display !== 'none'));
        watchChapter = checkChapter;
        connect.addEventListener('click', () => {
            if (ws) return;
            connect.disabled = true;
            show('正在连接本地录音台…');
            try {
                const socket = new WebSocket('ws://127.0.0.1:8766');
                ws = socket;
                socket.onopen = () => {
                    if (ws === socket) socket.send(JSON.stringify({action: 'ping'}));
                };
                socket.onmessage = event => { if (ws === socket) receive(event); };
                socket.onerror = socket.onclose = () => {
                    if (ws === socket) disconnect('连接已断开，请启动工作台后重连。');
                };
                timer = setTimeout(() => disconnect('连接超时，请检查工作台。'), 6000);
            } catch {
                disconnect('浏览器无法访问本地录音台，请检查站点权限。');
            }
        });

        function sendChapter(page, scriptData, navigationId) {
            const request = {
                action: 'sync_full_script', request_id: Date.now() + '-' + (++sequence),
                chapter: page.chapter, book_id: page.book, book_name: bookName(page.book),
                can_navigate: true, navigation_id: navigationId, lines: scriptData
            };
            const cvCount = new Set(scriptData.filter(x => x.cv && x.role !== '旁白').map(x => x.cv)).size;
            pending = {...request, cvCount};
            scan.disabled = true;
            scan.textContent = '发送中…';
            show('等待工作台载入 ' + page.chapter);
            timer = setTimeout(() => finish('未收到回执，请核对工作台后重试。'), 15000);
            try {
                if (ws.readyState !== WebSocket.OPEN) return disconnect('请重新连接录音台。');
                ws.send(JSON.stringify(request));
            } catch {
                disconnect('发送失败，请重新连接录音台。');
            }
        }

        function report(command, action, msg) {
            if (ws?.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({action, navigation_id: command.navigation_id, msg}));
            }
            show(msg);
        }

        function stopSearch(msg) {
            if (!search) return;
            clearTimeout(search.poll);
            search = null;
            scan.disabled = !ready;
            if (msg) show(msg);
        }

        function navigate(command) {
            const start = readPage();
            const {mode, cv, navigation_id: id} = command;
            if (!id || !['next', 'cv'].includes(mode)) return;
            if (pending || search || start.book !== command.book_id || start.chapter !== command.chapter
                || start.key !== loadedKey) {
                return report(command, 'chapter_error', '阅读页与工作台不同步，请核对当前章节并重新推送。');
            }
            search = {id, seen: new Set([start.chapter])};
            scan.disabled = true;
            function fail(message) {
                stopSearch();
                report(command, 'chapter_error', message);
            }
            function step(before, previousLines) {
                if (search?.id !== id) return;
                let control;
                try { control = nextControl(mode, cv); }
                catch (error) { return fail(error.message); }
                const deadline = Date.now() + 15000;
                const oldText = JSON.stringify(previousLines);
                let last = '', stable = 0;
                report(command, 'chapter_progress', mode === 'cv'
                    ? '正在查找 ' + cv + ' 的台词，检查第 ' + search.seen.size + ' 章…' : '正在载入下一章…');
                control.click();
                function inspect() {
                    if (search?.id !== id) return;
                    const page = readPage();
                    if (page.book !== start.book) return fail('阅读页已切换作品，停止跳章。');
                    if (Date.now() >= deadline) return fail('下一章未载入或已到末章，请检查阅读页。');
                    if (page.chapter && page.chapter !== before.chapter) {
                        const lines = extractLines();
                        const content = JSON.stringify(lines);
                        const key = page.key + content;
                        // A new heading can appear before the old chapter body has been replaced.
                        const loading = document.querySelector('.reader-editor .el-loading-mask');
                        if (lines.length && content !== oldText && !loading?.getClientRects().length) {
                            stable = last === key ? stable + 1 : 1;
                            last = key;
                            if (stable >= 3) {
                                if (search.seen.has(page.chapter)) return fail('检测到重复章节，已停止查找。');
                                search.seen.add(page.chapter);
                                current = page.key;
                                if (mode === 'next' || lines.some(line => line.role !== '旁白' && line.cv === cv)) {
                                    stopSearch();
                                    return sendChapter(page, lines, id);
                                }
                                if (search.seen.size > 100) return fail('已查找 100 章，未找到该 CV，请检查目录筛选。');
                                return step(page, lines);
                            }
                        } else {
                            stable = 0;
                        }
                    }
                    search.poll = setTimeout(inspect, 350);
                }
                search.poll = setTimeout(inspect, 350);
            }
            step(start, extractLines());
        }

        scan.addEventListener('click', () => {
            const page = checkChapter();
            if (pending || search || !ready) return;
            if (!page.book || !page.chapter) return finish('未识别作品或章节，请等待阅读页加载。');
            const lines = extractLines();
            if (!lines.length) return finish('未找到台词，请等待页面加载后重试。');
            sendChapter(page, lines);
        });
    }

    function watchRoute() {
        const match = location.pathname.match(readerPath);
        if (match) {
            if (storage('sessionStorage', selectedBook)) bookName(match[1]);
            initUI();
        }
        const panel = document.getElementById('cv-feeder-workspace');
        if (watchChapter) watchChapter();
        if (panel) panel.style.display = match ? '' : 'none';
    }
    function start() {
        document.addEventListener('click', rememberBook, true);
        watchRoute();
        setInterval(watchRoute, 1000);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();
