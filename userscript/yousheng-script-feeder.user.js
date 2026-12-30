// ==UserScript==
// @name         有声画本 CV 剧本输送机
// @namespace    http://tampermonkey.net/
// @version      6.0
// @description  扫描全剧本并自动解析所有 CV，支持自由拖拽与折叠隐藏
// @author       Crous绘可
// @match        *://www.youshengmiao.com/reader/book/*
// @grant        none
// @run-at       document_idle
// ==/UserScript==

(function() {
    'use strict';
    let ws = null;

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
    function logMsg(msg) {
        const logBox = document.getElementById('cv-log');
        if (logBox) logBox.innerHTML = `<div><span style="color:#555;">[${new Date().toLocaleTimeString()}]</span> ${msg}</div>` + logBox.innerHTML;
    }

    function connectWS() {
        if (ws && ws.readyState === WebSocket.OPEN) return;
        ws = new WebSocket('ws://127.0.0.1:8766');
        const statusSpan = document.getElementById('ws-status');
        ws.onopen = () => { statusSpan.innerText = '🟢 已连接'; statusSpan.style.color = '#2b9b8b'; logMsg("✅ 成功连接桌面录音台"); ws.send(JSON.stringify({ action: 'ping' })); };
        ws.onclose = () => { statusSpan.innerText = '🔴 已断开'; statusSpan.style.color = '#d84a4a'; logMsg("❌ 连接断开"); ws = null; };
        ws.onerror = () => logMsg("❌ 无法连接到本地，请确认 Python 软件已启动！");
    }

    function bindEvents(workspace) {
        // 折叠隐藏逻辑
        const toggleBtn = document.getElementById('cv-toggle-btn');
        const contentBox = document.getElementById('cv-content-box');
        toggleBtn.addEventListener('click', () => {
            if (contentBox.style.display === 'none') {
                contentBox.style.display = 'block';
                toggleBtn.innerText = '➖';
                workspace.style.width = '320px';
            } else {
                contentBox.style.display = 'none';
                toggleBtn.innerText = '➕';
                workspace.style.width = '200px'; // 折叠后缩小宽度，更省空间
            }
        });

        document.getElementById('ws-connect-btn').addEventListener('click', connectWS);

        document.getElementById('cv-scan-btn').addEventListener('click', () => {
            const chapterEl = document.querySelector('.chapter-title') || document.querySelector('h1') || document.querySelector('.title');
            const chapterName = chapterEl ? chapterEl.innerText.trim() : "未知章节";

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

            if (scriptData.length === 0) return logMsg(`⚠️ 未找到任何文本，请检查页面结构。`);
            if (!ws || ws.readyState !== WebSocket.OPEN) return alert("请先连接本地录音台！");

            ws.send(JSON.stringify({
                action: "sync_full_script",
                chapter: chapterName,
                lines: scriptData
            }));

            logMsg(`🚀 成功推送全量剧本！共包含 ${scriptData.length} 句文本。`);
            document.getElementById('cv-scan-btn').style.background = "#2b9b8b";
            document.getElementById('cv-scan-btn').innerText = "✅ 推送剧本";

            // 发送成功后，贴心地自动折叠面板，方便CV看剧本
            contentBox.style.display = 'none';
            toggleBtn.innerText = '➕';
            workspace.style.width = '200px';
        });
    }

    if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', initUI); } else { initUI(); }
})();