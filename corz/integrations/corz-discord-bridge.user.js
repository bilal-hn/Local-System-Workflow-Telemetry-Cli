// ==UserScript==
// @name         CORZ Discord Conversation Bridge
// @namespace    https://github.com/bihhlal/corz
// @version      1.1.0
// @description  Zero-API, client-side conversation bridge for CORZ digital twin with rolling context.
// @author       Bilal & Antigravity
// @match        https://discord.com/*
// @match        https://*.discord.com/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @connect      localhost
// @connect      *
// @run-at       document-idle
// ==/UserScript==

(function () {
    'use strict';

    console.log('[CORZ] Discord Conversation Bridge initializing...');

    const BRIDGE_ENDPOINT = 'http://127.0.0.1:8989/api/chat';
    const STATUS_ENDPOINT = 'http://127.0.0.1:8989/api/status';

    let processedMessageIds = new Set();
    let permittedChannels = new Set();
    let bridgeActive = true; // Default to true

    function checkBridgeStatus() {
        sendRequest('GET', STATUS_ENDPOINT, null, function (text) {
            try {
                const data = JSON.parse(text);
                if (data && data.status === 'running') {
                    bridgeActive = true;
                    if (Array.isArray(data.permitted_channels) && data.permitted_channels.length > 0) {
                        permittedChannels = new Set(data.permitted_channels.map(s => String(s).toLowerCase().trim()));
                    }
                }
            } catch (e) {}
        });
    }

    function sendRequest(method, url, data, onSuccess) {
        const payload = data ? JSON.stringify(data) : null;
        if (typeof GM_xmlhttpRequest !== 'undefined') {
            GM_xmlhttpRequest({
                method: method,
                url: url,
                headers: { 'Content-Type': 'application/json' },
                data: payload,
                timeout: 3000,
                onload: function (res) {
                    if (onSuccess) onSuccess(res.responseText);
                },
                onerror: function () {
                    // Fallback to fetch
                    fallbackFetch(method, url, payload, onSuccess);
                }
            });
        } else {
            fallbackFetch(method, url, payload, onSuccess);
        }
    }

    function fallbackFetch(method, url, payload, onSuccess) {
        const opts = { method: method, mode: 'cors' };
        if (payload) {
            opts.headers = { 'Content-Type': 'application/json' };
            opts.body = payload;
        }
        fetch(url, opts)
            .then(r => r.text())
            .then(t => { if (onSuccess) onSuccess(t); })
            .catch(() => {});
    }

    setInterval(checkBridgeStatus, 20000);
    checkBridgeStatus();

    function getChannelInfo() {
        const path = window.location.pathname;
        const urlParts = path.split('/');
        // /channels/guild_id/channel_id
        const guildId = urlParts[2] || 'dm';
        const channelId = urlParts[3] || 'dm';

        let channelName = 'general';
        const headerEl = document.querySelector('h1[class*="title"], h2[class*="title"], span[class*="channelName"]');
        if (headerEl) {
            channelName = headerEl.innerText.replace(/^#\s*/, '').trim();
        } else {
            const titleMatch = document.title.match(/#([^\s|—]+)/);
            if (titleMatch) {
                channelName = titleMatch[1].trim();
            } else {
                const dmMatch = document.title.match(/@([^\s|—]+)/);
                if (dmMatch) channelName = dmMatch[1].trim();
            }
        }

        return { 
            guildId: guildId.replace(/[\n\r]+/g, ' ').trim(), 
            channelId: channelId.trim(), 
            channelName: channelName.replace(/[\n\r]+/g, ' ').replace(/\s+/g, ' ').trim() 
        };
    }

    let lastKnownSender = 'Unknown';

    function extractMessages() {
        const info = getChannelInfo();
        if (!info.channelId) return;

        // Message elements in Discord
        const messageElements = document.querySelectorAll('li[id^="chat-messages-"], [data-list-item-id^="chat-messages___"], div[class*="messageListItem"]');

        messageElements.forEach((el) => {
            // Sender name (update cluster author if header exists)
            const userEl = el.querySelector('span[class*="username"], span[id^="message-username-"], [class*="headerText"]');
            if (userEl) {
                const firstNode = userEl.childNodes[0];
                const rawName = (firstNode ? firstNode.textContent : userEl.innerText) || '';
                const cleanName = rawName.split('\n')[0].replace(/APP|BOT|VERIFIED/gi, '').trim();
                if (cleanName) lastKnownSender = cleanName;
            }
            const sender = lastKnownSender;

            // Content
            const contentEl = el.querySelector('div[id^="message-content-"], div[class*="messageContent"], [class*="markup"]');
            if (!contentEl) return;

            const text = contentEl.innerText.trim();
            if (!text) return;

            const msgId = el.getAttribute('data-list-item-id') || el.id || (sender + '_' + text.substring(0, 20));
            const dedupKey = msgId + '_' + text;
            if (processedMessageIds.has(dedupKey)) return;

            // Timestamp
            let timestamp = new Date().toISOString();
            const timeEl = el.querySelector('time');
            if (timeEl && timeEl.getAttribute('datetime')) {
                timestamp = timeEl.getAttribute('datetime');
            }

            // Self message detection
            let isSelf = false;
            const profileEl = document.querySelector('div[class*="nameTag"], div[class*="accountProfileCard"], div[class*="avatarWrapper"]');
            if (profileEl && profileEl.innerText.toLowerCase().includes(sender.toLowerCase())) {
                isSelf = true;
            }
            if (sender.toLowerCase() === 'corz' || sender.toLowerCase() === 'bihhlal') {
                isSelf = true;
            }
            if (el.className && el.className.includes('isSending')) {
                isSelf = true;
            }

            const payload = {
                channel_id: info.channelId,
                channel_name: info.channelName,
                guild_name: info.guildId === '@me' ? 'Direct Message' : 'Discord Server',
                sender: sender,
                text: text,
                timestamp: timestamp,
                is_self: isSelf,
                message_id: msgId
            };

            processedMessageIds.add(dedupKey);
            if (processedMessageIds.size > 1000) {
                const arr = Array.from(processedMessageIds);
                processedMessageIds = new Set(arr.slice(500));
            }

            sendRequest('POST', BRIDGE_ENDPOINT, payload, function () {
                console.log('[CORZ] Logged message from ' + sender + ': ' + text.substring(0, 30));
            });
        });
    }

    // Observe DOM mutations
    const observer = new MutationObserver(function () {
        extractMessages();
    });

    if (document.body) {
        observer.observe(document.body, { childList: true, subtree: true });
        extractMessages();
    } else {
        window.addEventListener('DOMContentLoaded', () => {
            observer.observe(document.body, { childList: true, subtree: true });
            extractMessages();
        });
    }

    console.log('[CORZ] Discord Conversation Bridge active and watching DOM.');
})();
