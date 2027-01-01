// All targets are ordinary Streamlit controls. Never read or forward library data.
export default function ({parentElement}) {
    const marker = parentElement.querySelector(".keys");
    const doc = marker.ownerDocument;
    const cards = '.st-key-pane_records [class*="st-key-list_pane_open_card_"] button';
    const handleKey = event => {
        if (!marker.isConnected || event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
            event.metaKey || event.ctrlKey || event.altKey || event.shiftKey ||
            doc.querySelector('[role="dialog"], [role="listbox"], [data-baseweb="popover"]')) return;
        const search = doc.querySelector(".st-key-list_keyword input");
        if (!search || search.disabled) return;
        const target = event.target;
        if (!(target instanceof Element)) return;
        if (target === search) {
            if (event.key === "Escape" && search.value) {
                event.preventDefault();
                event.stopPropagation();
                // The visible draft may not have reached Python yet. Notify
                // React of an ordinary edit, then commit it through blur.
                const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
                setter.call(search, "");
                search.dispatchEvent(new Event("input", {bubbles: true}));
                search.blur();
                search.focus();
            } else if (event.key === "ArrowDown") {
                const first = doc.querySelector(cards);
                if (first) {
                    event.preventDefault();
                    first.focus();
                }
            }
            return;
        }
        if (event.composedPath().some(el => el.isContentEditable) || target.closest('input, textarea, select, [role="combobox"], [role="textbox"]')) return;
        if (event.key === "/") {
            event.preventDefault();
            search.focus();
            search.select();
        } else if (target.matches(cards)) {
            const buttons = Array.from(doc.querySelectorAll(cards));
            const index = buttons.indexOf(target);
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                const next = index + (event.key === "ArrowDown" ? 1 : -1);
                if (next < 0) search.focus();
                else buttons[next]?.focus();
            }
        }
    };
    doc.addEventListener("keydown", handleKey, true);
    return () => doc.removeEventListener("keydown", handleKey, true);
}
