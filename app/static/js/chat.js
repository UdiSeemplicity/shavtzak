/* AI Chat Widget */
(function () {
    let chatOpen = false;

    const toggle = document.getElementById('chat-toggle');
    const panel = document.getElementById('chat-panel');
    const input = document.getElementById('chat-input');
    const sendBtn = document.getElementById('chat-send');
    const messages = document.getElementById('chat-messages');

    if (!toggle) return; // Widget not rendered (not authenticated)

    function toggleChat() {
        chatOpen = !chatOpen;
        panel.style.display = chatOpen ? 'flex' : 'none';
        if (chatOpen) input.focus();
    }

    toggle.addEventListener('click', toggleChat);

    document.getElementById('chat-close').addEventListener('click', toggleChat);

    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    });

    sendBtn.addEventListener('click', sendMessage);

    async function sendMessage() {
        const msg = input.value.trim();
        if (!msg) return;

        input.value = '';
        appendMessage('user', msg);
        setLoading(true);

        try {
            const resp = await fetch('/chat/message', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({message: msg}),
            });
            const data = await resp.json();
            if (data.error) {
                appendMessage('assistant', data.error);
            } else {
                appendMessage('assistant', data.reply);
            }
        } catch (err) {
            appendMessage('assistant', 'שגיאה בתקשורת. נסה שוב.');
        } finally {
            setLoading(false);
        }
    }

    function appendMessage(role, text) {
        const div = document.createElement('div');
        div.className = 'chat-msg chat-msg-' + role;
        div.textContent = text;
        messages.appendChild(div);
        messages.scrollTop = messages.scrollHeight;
    }

    function setLoading(loading) {
        input.disabled = loading;
        sendBtn.disabled = loading;
        if (loading) {
            const dots = document.createElement('div');
            dots.className = 'chat-msg chat-msg-assistant chat-loading';
            dots.textContent = '...';
            dots.id = 'chat-loading-dots';
            messages.appendChild(dots);
            messages.scrollTop = messages.scrollHeight;
        } else {
            const dots = document.getElementById('chat-loading-dots');
            if (dots) dots.remove();
            input.focus();
        }
    }

    // Clear history button
    const clearBtn = document.getElementById('chat-clear');
    if (clearBtn) {
        clearBtn.addEventListener('click', async function () {
            await fetch('/chat/clear', {method: 'POST'});
            messages.innerHTML = '';
            appendMessage('assistant', 'ההיסטוריה נמחקה. מלכישוע כאן לעזור! 🐒');
        });
    }
})();
