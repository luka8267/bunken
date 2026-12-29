"""Bounded public metadata requests. Call only for the exact lookup the reader confirmed."""

import json
from urllib.parse import quote

import requests

from research_project import reference_doi


def crossref_works(*, doi="", params=None):
    url = "https://api.crossref.org/works"
    if doi:
        if reference_doi(doi) != doi:
            raise ValueError("DOIの形式を確認してください。")
        url += "/" + quote(doi, safe="/")
    elif not params:
        raise ValueError("検索条件がありません。")
    try:
        with requests.get(
            url, params=params, timeout=(5, 15), allow_redirects=False, stream=True,
            headers={"User-Agent": "bunken/1.0 (research)", "Accept": "application/json"},
        ) as response:
            if response.status_code == 429:
                raise ValueError("Crossrefが混み合っています。時間をおいてお試しください。")
            if response.status_code != 200:
                raise ValueError("Crossrefから情報を取得できませんでした。条件を確認してください。")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > 5 * 1024 * 1024:
                    raise ValueError("取得内容が大きすぎます。条件を絞ってください。")
        payload = json.loads(data)
    except (requests.RequestException, json.JSONDecodeError, UnicodeError, RecursionError):
        raise ValueError("Crossrefとの通信に失敗しました。時間をおいて再度お試しください。") from None
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, dict):
        raise ValueError("Crossrefの応答を確認できませんでした。")
    if doi:
        if reference_doi(message.get("DOI")) != doi:
            raise ValueError("指定したDOIと一致しません。")
        return [message]
    works = message.get("items")
    if not isinstance(works, list) or not all(isinstance(item, dict) for item in works):
        raise ValueError("検索結果の形式を確認できませんでした。")
    return works


def reference_candidates(doi):
    work = crossref_works(doi=doi)[0]
    references = work.get("reference") or []
    if not isinstance(references, list):
        raise ValueError("参考文献の形式を確認できませんでした。")
    return sorted({
        target for ref in references if isinstance(ref, dict)
        and (target := reference_doi(ref.get("DOI"))) and target != doi
    })
