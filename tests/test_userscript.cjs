// Node 22. Default is offline. --live requires a disposable local workstation.
const assert = require('node:assert/strict');
const live = process.argv.includes('--live');
const integration = process.argv.includes('--jump');
const elements = new Map();
const element = () => ({
    style: {}, prepend() {}, setAttribute() {}, addEventListener(event, fn) { this[event] = fn; },
});
function el(id) {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
}
const heading = {innerText: 'Chapter 1'};
const role = {
    tagName: 'DIV', classList: {contains: () => true}, innerText: '【Role-TestCV】Line one',
    querySelector: () => ({innerText: '【Role-TestCV】'})
};
global.location = new URL('https://www.youshengmiao.com/home/book-list');
function storage() {
    const map = new Map();
    return {getItem:k=>map.get(k), setItem:(k,v)=>map.set(k,v), removeItem:k=>map.delete(k)};
}
global.window = {sessionStorage:storage(), localStorage:storage()};
const nextButton = {innerText:'下一章', matches:()=>false};
let pane;
global.document = {
    addEventListener(type, fn) {this[type] = fn;},
    body: {appendChild: node => elements.set(node.id, node)},
    createElement: element,
    getElementById: id => id === 'cv-feeder-workspace' ? elements.get(id) : el(id),
    querySelector: selector => selector === '.chapter-title' ? heading : selector === '#pane-chapters' ? pane : null,
    querySelectorAll: selector => selector === '.reader-editor-header .action' ? [nextButton] :
        [role, {tagName:'P', classList:{contains:()=>false},
        closest:()=>null, innerText:'Line two'}]
};
let tick, socket, request, timeout;
global.setInterval = fn => {tick = fn;};
if (integration && live) {
    const port = Number(process.env.YSM_TEST_PORT);
    if (!Number.isInteger(port) || port < 1024 || port > 65535) throw Error('Missing test port');
    global.WebSocket = class extends WebSocket {
        constructor() { super('ws://127.0.0.1:' + port); }
    };
} else if (!live) {
    global.setTimeout = fn => {timeout = fn;};
    global.WebSocket = class {
        static OPEN = 1;
        constructor() {socket = this; this.readyState = 1;}
        send(data) {request = JSON.parse(data);}
        close() {}
        reply(data) {this.onmessage({data:JSON.stringify(data)});}
    };
}
require('../userscript/yousheng-script-feeder.user.js');
assert.equal(elements.has('cv-feeder-workspace'),false);
const card = {dataset:{}, querySelector:selector => selector.includes('h4.hidden-more') ? {innerText:'雾港来信'} : null};
document.click({target:{closest:selector => selector.includes('.book-item-list .book-item') ? card : null}});
location.pathname = '/reader/book/test-book/1';
tick();
assert.equal(localStorageValue(), '雾港来信');
function localStorageValue() { return window.localStorage.getItem('ysm:book:test-book'); }
const connect = el('ws-connect-btn'), scan = el('cv-scan-btn');
const content = el('cv-content-box'), status = el('cv-sync-status');
connect.click();
if (!live) {
    socket.onopen();
    socket.reply({status:'ready'});
    assert.match(status.textContent, /升级/);
    connect.click();
    socket.onopen();
    socket.reply({status:'ready', protocol:2});
    scan.click();
    assert.equal(request.book_id,'test-book');
    assert.equal(request.book_name,'雾港来信');
    assert.equal(request.lines[0].cv, 'TestCV');
    assert.equal(request.lines.length,2);
    const ok = () => ({...request, status:'loaded', line_count:2, cv_count:1});
    socket.reply({...ok(), request_id:'old'});
    assert.equal(scan.disabled, true);
    timeout();
    assert.equal(scan.disabled, false);
    assert.equal(content.style.display,'block');
    scan.click();
    socket.reply({...ok(), line_count:3});
    assert.match(status.textContent,/不一致/);
    scan.click();
    socket.reply(ok());
    assert.equal(content.style.display,'none');
    const jump = (mode, id) => socket.reply({action:'navigate_chapter', mode, navigation_id:id,
        chapter:heading.innerText, book_id:'test-book', cv:'TestCV'});
    let pageNumber = 1;
    function loadChapter(cv) {
        heading.innerText = 'Chapter ' + (++pageNumber);
        location.pathname = '/reader/book/test-book/' + pageNumber;
        const mark = '【Role-' + cv + '】';
        role.querySelector = () => ({innerText: mark});
        role.innerText = mark + 'Line ' + pageNumber;
    }
    const pollPage = () => { for (let i=0; i<3; i++) timeout(); };
    nextButton.click = () => loadChapter(pageNumber === 1 ? 'Other' : 'TestCV');
    jump('cv', 'find');
    pollPage();
    assert.equal(request.action,'chapter_progress');
    pollPage();
    assert.equal(request.navigation_id,'find');
    assert.equal(request.chapter,'Chapter 3');
    assert.equal(request.book_name,'雾港来信');
    socket.reply(ok());
    nextButton.click = () => loadChapter('Other');
    jump('next','manual');
    pollPage();
    assert.equal(request.chapter,'Chapter 4');
    assert.equal(request.lines[0].cv,'Other');
    socket.reply(ok());
    const row = {querySelector:()=>({click:()=>loadChapter('TestCV')})};
    pane = {querySelector:sel=>sel.startsWith('input') ? {value:'TestCV'} :
        sel.includes('li.active') ? {nextElementSibling:row} : null};
    jump('cv','filtered');
    pollPage();
    assert.equal(request.navigation_id,'filtered');
    assert.equal(request.lines[0].cv,'TestCV');
    socket.reply(ok());
    pane = {querySelector:sel=>sel.startsWith('input') ? {value:'TestCV'} :
        sel.includes('li.active') ? {nextElementSibling:null} : {disabled:true}};
    jump('cv','last');
    assert.equal(request.action,'chapter_error');
    assert.match(request.msg,/没有该 CV/);
    pane = null;
    nextButton.click = () => {heading.innerText = 'New heading only';};
    jump('next','stop');
    pollPage();
    assert.equal(request.action,'chapter_progress');
    socket.reply({action:'cancel_navigation', navigation_id:'stop'});
    timeout();
    assert.equal(scan.disabled,false);
    assert.equal(request.action,'chapter_progress');
    heading.innerText = 'Chapter 2';
    tick();
    assert.match(status.textContent,/新章节待同步/);
    jump('next','mismatch');
    assert.equal(request.action,'chapter_error');
    location.pathname = '/reader/book/other/2';
    tick();
    scan.click();
    assert.equal(request.book_name,'');
    socket.onclose();
    assert.equal(content.style.display,'block');
    assert.equal(connect.disabled,false);
    console.log('PASS: shelf title, next, CV skip, filtered, end, stale content, cancel, disconnect, legacy');
} else {
    async function waitFor(fn) {
        for (let i=0; i<100; i++) {
            if (fn()) return;
            await new Promise(resolve => setTimeout(resolve,100));
        }
        throw Error(status.textContent);
    }
    (async () => {
        await waitFor(() => !scan.disabled);
        if (integration) {
            let number = 1;
            nextButton.click = () => {
                number++;
                heading.innerText = 'Chapter ' + number;
                location.pathname = '/reader/book/test-book/' + number;
                const mark = number === 2 ? '【Role-Other】' : '【Role-TestCV】';
                role.querySelector = () => ({innerText:mark});
                role.innerText = mark + 'Line ' + number;
            };
            scan.click();
            await waitFor(() => status.textContent === '已载入 Chapter 3 · 2 句 · 1 位 CV');
            assert.equal(number,3);
            console.log('PASS: desktop requested navigation, skipped Chapter 2, loaded Chapter 3');
            return;
        }
        for (const chapter of ['Chapter 1','Chapter 2']) {
            heading.innerText = chapter;
            tick();
            scan.click();
            await waitFor(() => !scan.disabled);
            assert.equal(content.style.display,'none');
            assert.equal(status.textContent, '已载入 ' + chapter + ' · 2 句 · 1 位 CV');
            console.log(status.textContent);
        }
    })().then(() => process.exit(0), e => {console.error(e);process.exit(1);});
}
