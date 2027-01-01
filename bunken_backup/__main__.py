"""Run with python -m bunken_backup from the bunken repository."""

import argparse
from contextlib import contextmanager
from datetime import datetime
from getpass import getpass
import json
import os
from pathlib import Path
import secrets
import sys
from urllib.parse import urlsplit

from . import JST, encode, private_write, timestamp
from .backup import Backup, restore
from .repository import Repository, drive_repository
from .source import Supabase

ERRORS = {
    "setup": "設定フォルダ、復元鍵、rclone の接続名を確認してください。",
    "auth": "bunken の認証を確認し、必要なら login で再認証してください。",
    "source": "バックアップ用SQLの適用と、対象アカウントを確認してください。",
    "structure": "DB構造の取得に失敗しました。pg_dump を使う場合は接続設定も確認してください。",
    "storage": "添付ファイルの変更または取得エラーです。再実行してください。",
    "repository": "Google ドライブの接続、空き容量、復元鍵を確認してください。",
    "verify": "保存内容の検証に失敗しました。check で整合性を確認してください。",
    "missing": "一部のPDF・補足資料がありません。取得できた分のみ保存しました。",
    "retention": "バックアップの世代管理に失敗しました。check で整合性を確認してください。",
    "status": "保存後に bunken の状況表示を更新できませんでした。",
    "restore": "対象日時、未使用の出力先、復元鍵と保存内容を確認してください。",
}


@contextmanager
def exclusive(home):
    # Refresh-token rotation and retention must not race on a single backup machine.
    with (home / ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def alert(phase):
    url = os.environ.get("BUNKEN_BACKUP_WEBHOOK")
    if not url:
        return
    try:
        import requests
        if urlsplit(url).scheme != "https":
            raise ValueError("https")
        response = requests.post(url, json={"text": "bunken バックアップ警告　" + ERRORS[phase]},
                                 allow_redirects=False, timeout=10)
        if not 200 <= response.status_code < 300:
            raise ValueError("webhook")
    except Exception:
        print("失敗通知を送信できませんでした。", file=sys.stderr)


def run_backup(home, args):
    source = job = None
    phase = "setup"
    try:
        vault = json.loads((home / "recovery.json").read_bytes())
        phase = "auth"
        source = Supabase.refresh(home, vault)
        phase = "repository"
        repo = Repository(home, vault)
        job = Backup(home, source, repo, vault.get("pg_service"))
        result = job.run(before_change=args.before_change, force=args.force)
    except Exception:
        if job:
            phase = job.phase
        if source and phase != "status":
            try:
                source.status(attempted_at=datetime.now(JST).isoformat(), error_code=phase)
            except Exception:
                print("bunken に失敗を記録できませんでした。", file=sys.stderr)
        print(ERRORS[phase], file=sys.stderr)
        alert(phase)
        return 1
    if result is None:
        print("本日分は保存済みです。")
        return 0
    print(f"保存 {result['file_count']} 件　再利用 {result['reused']} 件　"
          f"欠落 {result['missing_count']} 件　整理 {result['expired']} 世代")
    if result["missing_count"]:
        print(ERRORS["missing"], file=sys.stderr)
        alert("missing")
        return 2
    return 0


def login(home, project, owner=None, key=None):
    print(f"接続先　{project}")
    if not key and (home / "session.json").is_file():
        key = json.loads((home / "session.json").read_bytes())["key"]
    key = key or os.environ.get("SUPABASE_KEY") or getpass("Supabase 公開キー（anon / publishable）　")
    source = Supabase(home, project, key.strip(), owner)
    source.login(email=input("bunken メールアドレス　").strip(), password=getpass("パスワード　"))
    return source.owner


def execute(args, home):
    key_file = home / "recovery.json"
    if args.command == "run":
        return run_backup(home, args)
    if args.command == "setup":
        if key_file.exists():
            print("復元鍵は作成済みです。再認証には login を使ってください。", file=sys.stderr)
            return 1
        profile = json.loads(args.profile.read_bytes()) if args.profile else {}
        folder = args.folder or profile.get("folder")
        if not folder:
            print("保存先を --folder または --profile で指定してください。", file=sys.stderr)
            return 1
        drive_repository(args.remote, folder, args.connect)
        project = (profile.get("project") or os.environ.get("SUPABASE_URL")
                   or input("Supabase URL　")).strip().rstrip("/")
        owner = login(home, project, key=profile.get("public_key"))
        vault = {"project": project, "owner": owner, "remote": args.remote, "folder": folder,
                 "pg_service": args.pg_service, "password": secrets.token_urlsafe(32)}
        private_write(key_file, encode(vault))
        print("復元鍵 recovery.json を作成しました。端末と別の安全な場所に保管してください。")
    else:
        vault = json.loads(key_file.read_bytes())
    if args.command == "login":
        profile = json.loads(args.profile.read_bytes()) if args.profile else {}
        login(home, vault["project"], vault["owner"], profile.get("public_key"))
        print("再認証しました。")
        return 0
    if args.command == "connect":
        drive_repository(vault["remote"], vault["folder"], connect=True)
        print("Google ドライブの接続設定を確認しました。")
        return 0
    repo = Repository(home, vault)
    if args.command in {"setup", "init"}:
        repo.run("init", "--repository-version", "2")
        print("保存先を初期化しました。run で初回バックアップを実行できます。")
    elif args.command == "list":
        for snap in repo.snapshots():
            result = "一部欠落" if snap["partial"] else "正常"
            print(snap["at"].isoformat(), snap["kind"], result)
    elif args.command == "check":
        repo.run("check", "--read-data")
        print("保存先の全データを検証しました。")
    elif args.command == "restore":
        result = restore(repo, vault["owner"], timestamp(args.at), args.output.resolve(), args.allow_partial)
        print(f"復元日時 {result['at']}　ファイル {len(result['files'])} 件　欠落 {len(result['missing'])} 件")
        if result["missing"]:
            return 2
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m bunken_backup", description="bunken の暗号化バックアップ（日本時間）")
    parser.add_argument("--home", type=Path, default=Path.home() / ".bunken-backup")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="初期設定と復元鍵の作成")
    setup.add_argument("--remote", default="bunken", help="rclone の Google Drive 接続名（既定は bunken）")
    setup.add_argument("--connect", action="store_true", help="接続がない場合にブラウザで Google 認証")
    setup.add_argument("--folder", help="専用フォルダの ID")
    setup.add_argument("--profile", type=Path, help="接続先、公開キー、保存先 ID を記載した JSON")
    setup.add_argument("--pg-service", help="管理者用 pg_dump の接続サービス名")
    commands.add_parser("init", help="初期化の再試行。既存の保存先は上書きしません")
    commands.add_parser("connect", help="復元用の端末で新しく Google 認証")
    signin = commands.add_parser("login", help="同じ利用者として再認証")
    signin.add_argument("--profile", type=Path, help="公開キーを記載した JSON")
    run = commands.add_parser("run", help="本日分を保存")
    group = run.add_mutually_exclusive_group()
    group.add_argument("--force", action="store_true", help="本日分を再取得")
    group.add_argument("--before-change", action="store_true", help="変更前の保護世代を作成")
    commands.add_parser("list", help="利用可能な復元日時の一覧")
    commands.add_parser("check", help="全データを読み出して整合性を検査")
    get = commands.add_parser("restore", help="指定時刻以前の直近世代を新規フォルダに復元")
    get.add_argument("--at", required=True, help="ISO 8601。時差省略時は日本時間")
    get.add_argument("--output", required=True, type=Path)
    get.add_argument("--allow-partial", action="store_true", help="一部欠落した世代も対象に含める")
    args = parser.parse_args(argv)
    os.umask(0o077)
    home = args.home.expanduser().resolve()
    phase = {"restore": "restore", "login": "auth", "check": "verify",
             "list": "repository", "init": "repository"}.get(args.command, "setup")
    try:
        if home.is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError("keep credentials outside the checkout")
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt" and home.stat().st_mode & 0o077:
            raise PermissionError("home permissions")
        with exclusive(home):
            return execute(args, home)
    except Exception:
        # Vendor exceptions can contain URLs, tokens, SQL or document names.
        print(ERRORS[phase], file=sys.stderr)
        if args.command == "run":
            alert(phase)
        return 1


if __name__ == "__main__":
    sys.exit(main())
