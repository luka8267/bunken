// A single opt-in draft per account and browser origin. One read/write
// transaction protects the comparison and write against a competing tab.
function transact(owner, change) {
    return new Promise((resolve, reject) => {
        const request = indexedDB.open("bunken-research", 1);
        request.onupgradeneeded = () => request.result.createObjectStore("drafts");
        request.onerror = request.onblocked = () => reject(new Error("storage unavailable"));
        request.onsuccess = () => {
            const db = request.result;
            const tx = db.transaction("drafts", "readwrite");
            db.close();
            const store = tx.objectStore("drafts");
            const read = store.get(owner);
            let next;
            read.onsuccess = () => {
                const old = read.result;
                next = change(old);
                if (next === old) return;
                if (next) store.put(next, owner);
                else store.delete(owner);
            };
            tx.oncomplete = () => resolve(next);
            tx.onabort = () => reject(new Error("draft not saved"));
        };
    });
}

export default function ({data, parentElement, setTriggerValue}) {
    const root = parentElement.querySelector(".draft");
    const active = {};
    root.current = active;
    const valid = () => root.isConnected && root.current === active;
    const status = root.querySelector("[role=status]");
    const panel = root.querySelector("details");
    const controls = root.querySelector(".controls");
    const info = root.querySelector(".preview");
    const owns = old => old && old.writer === data.writer;
    const snapshot = () => ({
        writer: data.writer, revision: crypto.randomUUID(), sequence: data.sequence,
        saved: new Date().toISOString(), name: data.name, body: data.body,
        notes: data.notes, selected: data.selected, enabled: true
    });
    const button = (label, action) => {
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = label;
        b.onclick = action;
        controls.appendChild(b);
        return b;
    };
    const ask = (message, label, action, cancel) => {
        controls.replaceChildren();
        info.textContent = message;
        button(label, action);
        button("キャンセル", cancel).focus();
    };

    function display(record, message = "") {
        if (!valid()) return;
        const mine = owns(record) && record.enabled;
        const when = record && new Date(record.saved).toLocaleString("ja-JP");
        status.textContent = message || (!data.body ? "自動保存不可：研究ファイルの内容・サイズを確認してください" :
            !record ? "自動保存：オフ" :
            mine ? "この端末に保存済み " + when :
            record.enabled ? "この端末に別の下書きがあります" : "自動保存：停止中");
        controls.replaceChildren();
        info.textContent = record ?
            record.name + " ・ 比較 " + record.selected + "件 ・ ノート " + record.notes + "件 ・ " + when : "";
        const change = action => {
            panel.open = false;
            update(old => {
                if (old?.revision !== record?.revision) return old;
                return action(old);
            });
        };
        if (!record) {
            button("この端末で自動保存を開始", () => change(snapshot)).disabled = !data.body;
            return;
        }
        if (mine) {
            button("自動保存を停止", () => change(old => ({
                ...old, enabled: false, revision: crypto.randomUUID()
            })));
        } else {
            button("下書きを復元", () => ask(
                "作業中の内容をこの下書きに置き換えて、自動保存を再開しますか？",
                "復元して再開", async () => {
                    try {
                        const latest = await transact(data.owner, old => old);
                        if (!valid()) return;
                        if (latest?.revision !== record.revision) {
                            display(latest, "他のタブで下書きが変更されました。もう一度確認してください。");
                            return;
                        }
                        panel.open = false;
                        setTriggerValue("restore", {body: latest.body, revision: latest.revision});
                    } catch {
                        failure();
                    }
                }, () => display(record)
            ));
            button("今の内容で保存", () => ask(
                "この端末の下書きを上書きし、自動保存を開始しますか？",
                "上書きして開始", () => change(snapshot), () => display(record)
            )).disabled = !data.body;
        }
        button("端末の下書きを削除", () => ask(
            "自動保存を停止し、この端末の下書きだけを削除しますか？",
            "下書きを削除する", () => change(() => undefined), () => display(record)
        ));
    }

    function failure() {
        if (!valid()) return;
        status.textContent = "端末に保存できません。研究ファイルをJSONで保存してください。";
        info.textContent = "";
        controls.replaceChildren();
        button("再確認", check);
    }

    async function update(change) {
        controls.replaceChildren();
        status.textContent = "下書きを確認中…";
        try {
            const record = await transact(data.owner, old => data.silent || valid() ? change(old) : old);
            display(record);
        } catch {
            failure();
        }
    }
    function check() {
        update(old => {
            if (!old || !data.body) return old;
            if (data.resume && old.revision === data.resume && old.body === data.body) return snapshot();
            if (!owns(old) || !old.enabled || old.sequence > data.sequence || old.body === data.body) return old;
            return snapshot();
        });
    }
    check();
}
