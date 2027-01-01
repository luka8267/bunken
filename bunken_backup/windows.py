"""Interactive launcher for the portable Windows package. No scheduled task registration."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from io import StringIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID

from . import JST, private_write
from .__main__ import exclusive, main as cli
from .backup import restore
from .repository import Repository, drive_repository

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "app" / "drive-profile.json"
HOME = Path.home() / ".bunken-backup"
KEY = HOME / "recovery.json"
LAST = HOME / "last-run.txt"
DAILY_ARGS = "-X utf8 -B -m bunken_backup.windows --daily"


def prepare():
    # Keep credentials in the user's profile even if the portable folder is moved.
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    tools = ROOT / "tools"
    if not all((tools / name).is_file() for name in ("rclone.exe", "restic.exe")):
        raise FileNotFoundError("tools")
    os.chdir(tools)
    os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")
    os.environ["RCLONE_CONFIG"] = str(HOME / "rclone.conf")


def run(*args):
    return cli(["--home", str(HOME), *args])


def check():
    result = run("check")
    status = "検証に失敗" if result else "検証済み"
    report = f"{datetime.now(JST):%Y/%m/%d %H:%M}（日本時間）　{status}"
    private_write(HOME / "last-check.txt", report.encode("utf-8-sig"))
    return result


def save(*args, silent=False, verify=False):
    output = StringIO()
    with redirect_stdout(output), redirect_stderr(output):
        result = run("run", *args)
    summary = {0: "完了", 1: "失敗", 2: "一部欠落"}.get(result, "要確認")
    if verify and result in (0, 2):
        print("保存データを読み戻しています。")
        with redirect_stdout(output), redirect_stderr(output):
            if check():
                result = 1
                summary = "保存後の検証に失敗"
                print("接続を確認後、メニューの 4 で再検証してください。")
    report = f"{datetime.now(JST):%Y/%m/%d %H:%M}（日本時間）　{summary}\n{output.getvalue()}"
    private_write(LAST, report.encode("utf-8-sig"))
    if not silent:
        print(report)
    return result


def task_guide(root):
    return f"""Windows タスク スケジューラの入力例

1. Windows キーと R を押し、taskschd.msc を実行します。
2. 右側の「タスクの作成」を開き、名前を「bunken 日次保存」にします。
   初回設定と同じユーザーで「ユーザーがログオンしているときのみ実行する」を選びます。
   「最上位の特権で実行する」はオフにします。
3. 「トリガー」→「新規」で、毎日、普段パソコンを使う時刻（例 21時）を選びます。
4. 「操作」→「新規」→「プログラムの開始」に次の3つを入力します。

プログラム／スクリプト（引用符も含めてコピー）
"{root / 'runtime' / 'python.exe'}"

引数の追加
{DAILY_ARGS}

開始（引用符なし）
{root}

5. 「設定」で、開始できなかった場合はすぐに実行する項目をオンにします。
   既に実行中なら新しいインスタンスを開始しない設定にします。
   ノートPCでバッテリー駆動中にも保存する場合は「条件」の電源制限を外します。
6. OKで保存したら、タスクを右クリックして「実行」し、終了後に「前回の実行結果」を確認します。
   0x0 は完了または本日分保存済み、0x1 は失敗、0x2 は一部欠落です。
   Windows 自体の起動エラーもあるため、メニューの最終記録の日時と照合してください。

PCの電源が切れている間は保存されません。次回起動してログインし、ネットにつながってから
遅れて実行されることがあります。取り戻せるのは実行した時点のデータです。
このフォルダの場所を変えた場合は、タスクの「操作」のパスも変更してください。
"""


def show_guide():
    path = HOME / "毎日の設定.txt"
    private_write(path, task_guide(ROOT).encode("utf-8-sig"))
    print("このPC用の入力例を開きます。登録はタスク スケジューラで行ってください。")
    os.startfile(path)


def list_destination(remote, folder):
    return subprocess.run(
        ["rclone", "lsf", remote + ":", "--dirs-only", "--max-depth", "1",
         "--drive-root-folder-id", folder],
        capture_output=True, stdin=subprocess.DEVNULL, timeout=90)


def setup():
    if KEY.exists():
        print("既に復元鍵があります。鍵を残したまま再接続してください。")
        return
    print("新しいバックアップを始めます。以前の保存を使う場合は「復元」を選んでください。")
    print("Googleの認証では、rclone にドライブ全体の読み書き権限を求めます。")
    print("保存先の所有者であるGoogleアカウントを選び、続いてbunkenにログインしてください。")
    if input("初めての設定を進めるには 1 を入力　").strip() != "1":
        return
    # Check the dedicated folder before generating any new recovery material.
    folder = json.loads(PROFILE.read_bytes())["folder"]
    drive_repository("bunken", folder, connect=True)
    listing = list_destination("bunken", folder)
    if listing.returncode:
        print("保存先を開けません。メニューの 5 で Google アカウントを確認してください。")
        return
    if b"bunken-restic-v1/" in listing.stdout.splitlines():
        print("この保存先は既に使用中です。メニューの 2 で以前の復元鍵を使ってください。")
        return
    if run("setup", "--profile", str(PROFILE)):
        if KEY.exists():
            print("鍵は作成済みです。接続を確認後、初期化の再試行を選べます。")
        else:
            print("bunken のメールアドレスとパスワード、ネット接続を確認してください。")
        return
    print(f"復元鍵の場所　{KEY}")
    print("このファイルだけを、Drive以外の安全な場所にも保管してください。")
    print("最初の保存中です。この画面を閉じないでください。")
    save(verify=True)


def recovery_vault():
    """A replacement PC must verify the imported key before installing it."""
    if KEY.exists():
        return json.loads(KEY.read_bytes())
    value = input("復元鍵 recovery.json のパスを入力（空欄で戻る）　").strip().strip('"')
    if not value:
        return None
    path = Path(value)
    if path.suffix.lower() != ".json" or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("invalid key file")
    raw = path.read_bytes()
    key = json.loads(raw)
    profile = json.loads(PROFILE.read_bytes())
    if (key["project"] != profile["project"] or key["folder"] != profile["folder"]
            or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", key["password"])
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{1,40}", key["remote"])
            or str(UUID(key["owner"])) != key["owner"]):
        raise ValueError("wrong key")
    return key


def recover():
    with exclusive(HOME):
        vault = recovery_vault()
        if vault is None:
            return
        drive_repository(vault["remote"], vault["folder"], connect=True)
        repo = Repository(HOME, vault)
        snapshots = repo.snapshots()
        if not snapshots:
            print("復元できる世代がありません。")
            return
        if not KEY.exists():
            private_write(KEY, json.dumps(vault).encode())
            print("復元鍵を確認し、このPCのユーザーフォルダに保存しました。")
        print("保存日時（日本時間）")
        for number, snap in enumerate(snapshots, 1):
            label = "変更前" if snap["kind"] == "before-change" else "日次"
            print(f"{number:>3}　{snap['at']:%Y/%m/%d %H:%M:%S}　{label}" +
                  ("　一部欠落" if snap["partial"] else ""))
        answer = input("取り出す番号（空欄で戻る）　").strip()
        if not answer or not answer.isdecimal() or not 1 <= int(answer) <= len(snapshots):
            return
        choice = snapshots[int(answer) - 1]
        if choice["partial"] and input("欠落を含む世代を復元するには 1 を入力　").strip() != "1":
            return
        base = Path.home() / "bunken-restores"
        base.mkdir(mode=0o700, exist_ok=True)
        out = base / datetime.now(JST).strftime("%Y%m%d-%H%M%S")
        print("新しいフォルダに復元して検証しています。")
        manifest = restore(repo, vault["owner"], choice["at"], out, choice["partial"])
    print(f"復元しました。欠落 {len(manifest['missing'])} 件。取り出したデータは平文です。\n{out}")
    os.startfile(out)


def reconnect():
    print("1  bunken に再ログイン\n2  Google に再接続\n3  初回の保存先初期化だけを再試行")
    action = input("番号（空欄で戻る）　").strip()
    if action != "2" and not KEY.exists():
        print("初回設定または復元を先に行ってください。")
        return
    if action == "1":
        run("login", "--profile", str(PROFILE))
    if action == "2":
        settings = json.loads((KEY if KEY.exists() else PROFILE).read_bytes())
        remote, folder = settings.get("remote", "bunken"), settings["folder"]
        print("rclone がドライブ全体の読み書き権限を求めます。ブラウザで保存先のアカウントを選んでください。")
        try:
            drive_repository(remote, folder)
        except ValueError:
            drive_repository(remote, folder, connect=True)
        else:
            # 'config reconnect' can wait for answers to hidden console prompts.
            # 'config update' opens the consent screen and keeps tokens out of the console.
            updated = subprocess.run(
                ["rclone", "config", "update", remote, "root_folder_id", folder,
                 "config_is_local", "true", "config_refresh_token", "true"],
                capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
            if updated.returncode:
                print("Google に再接続できませんでした。")
                return
        if list_destination(remote, folder).returncode:
            print("Google に再接続できませんでした。")
        else:
            print("再接続しました。")
    if action == "3":
        run("init")


def menu():
    while True:
        print("\n  bunken   |   Google ドライブ バックアップ\n")
        if LAST.is_file():
            print("直近の保存処理　" + LAST.read_text(encoding="utf-8-sig").strip())
        verified = HOME / "last-check.txt"
        if verified.is_file():
            print("直近の全件検証　" + verified.read_text(encoding="utf-8-sig").strip())
        print("\n1  " + ("今すぐ保存（本日分を更新）" if KEY.exists() else "初回設定と最初の保存"))
        print("2  保存履歴から復元\n3  毎日の実行設定を表示\n4  保存データを検証")
        print("5  再ログイン・接続の修復\n6  復元鍵の場所を表示\n0  終了")
        choice = input("\n番号を入力　").strip()
        if choice in ("0", ""):
            return 0
        try:
            if choice == "1":
                if KEY.exists():
                    print("保存中です。この画面を閉じないでください。")
                    save("--force")
                else:
                    setup()
            elif choice == "2":
                recover()
            elif choice == "3":
                show_guide()
            elif choice == "4":
                check()
            elif choice == "5":
                reconnect()
            elif choice == "6":
                if KEY.exists():
                    print("recovery.json だけを別の安全な場所へコピーしてください。")
                    print(KEY)
                    subprocess.Popen(["explorer.exe", "/select,", str(KEY)])
                else:
                    print("鍵の作成には初回設定が必要です。")
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
            print("処理を完了できません。通信、復元鍵、フォルダの場所を確認してください。")
        input("\nEnter でメニューに戻ります　")


def main():
    try:
        prepare()
        if sys.argv[1:] == ["--daily"]:
            print("bunken　バックアップ中です。完了すると自動で閉じます。", flush=True)
            return save(silent=True)
        if sys.argv[1:]:
            return 1
        return menu()
    except (KeyboardInterrupt, EOFError):
        return 1
    except Exception:
        print("起動できません。ZIPをすべて展開し、フォルダの書き込み権限を確認してください。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
